# Fase 4 — Curadoria determinística (gates + Deal Score + confiança) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Todo snapshot novo da descoberta/watchlist vira um `Deal` com status `approved`/`review`/`rejected`, motivos estáveis, score 0–100 inteiro e confiança 0–1 reprodutíveis, a partir de `config/scoring.yaml` versionado; decisões consultáveis por SQL e por um CLI de relatório.

**Architecture:** Núcleo puro e sem banco em `app/curation/` (`config.py` → `facts.py` → `gates.py`/`score.py`/`confidence.py`/`decision.py`), alimentado por um coletor de fatos (`service.load_facts`) que lê snapshot, listing, categoria, vendedor, histórico (`price_stats(..., until=observed_at)`) e preços de outros listings do mesmo produto. `evaluate_snapshot` faz upsert idempotente de `deal` (UNIQUE `snapshot_id`, linha travada com `FOR UPDATE`) e `deal_score`. A integração é **inline**: `persist_items` avalia cada snapshot logo após o commit da normalização, numa transação própria — falha de curadoria nunca desfaz o snapshot nem derruba o run.

**Tech Stack:** Python 3.12, Pydantic 2 (validação do YAML), SQLAlchemy 2.0 sync, Alembic (migration 0006: `deal.evaluated_at` + views de métricas), pytest, ruff.

**Spec:** `docs/superpowers/specs/2026-11-27-zapofertas-design.md` (§8 Curadoria e Deal Score; §7 `deal`/`deal_score`; §9 fica para a fase 5; §13). Interfaces existentes: `docs/superpowers/plans/2026-11-28-fase-3-discovery-persistencia.md` (desvios + "Correções pós-revisão", achado 4 — frete desconhecido) e `docs/ARCHITECTURE.md`.

## Global Constraints

- Decisão (design §8): `approved` se `score ≥ 80 e confidence ≥ 0.7`; `review` se `score ≥ 60` ou confiança baixa (`< 0.7`); senão `rejected`. Qualquer hard gate → `rejected`. No MVP `review` não publica (só registro para calibração).
- Sem histórico → confiança baixa → **nunca** `approved` (garantido pela fórmula da confiança **e** por `auto_min_history_snapshots`).
- "De/Por" (`list_price`) do marketplace nunca é o desconto principal: no máximo `list_price_cap` (0.25) do componente de desconto.
- Pesos iniciais (design §8): desconto vs mediana 30, mínimo histórico 20, outros listings 15, vendedor 10, avaliação 10, relevância 10, frete 5 — soma validada = 100.
- Aritmética com `Decimal` (nada de float, inclusive no YAML: número decimal sem aspas é recusado); componentes 0..1 quantizados a 4 casas; score = `floor(Σ peso × componente)` em 0..100; confiança = `floor` a 2 casas (arredondar para baixo nunca empurra um deal para dentro do limiar).
- Determinismo: tudo é relativo a `snapshot.observed_at` (medianas, mínimo, pares), exceto frescor e `stale_price`, relativos ao `now` injetado.
- `scoring_version` (do YAML, ≤ 32 chars) gravado em `deal` e o breakdown completo (componentes, pesos, entradas) em `deal_score`.
- Config inválida falha na subida: worker (`app/worker.py` no import) e CLIs (exit 2).
- Fora do escopo: dedup, outbox, mensagens, links de afiliado, publicação (fase 5).
- `ruff check` e `ruff format --check` limpos em todo commit; testes de banco em banco `*_test`; um commit por task com `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

1. **Preço errado absurdamente baixo com histórico bom** (R$ 5 num item que custava R$ 1.000 há 20 dias) → score altíssimo, mas `below_sane_price` → `rejected`; nunca `approved`. Teste na Task 5 (`test_absurd_price_is_rejected_even_with_great_score`).
2. **Item internacional com frete desconhecido** (achado 4 da fase 3: imposto calculado sem o frete) → gate `shipping_unknown_international`; doméstico com frete desconhecido só reduz confiança e o componente de frete. Testes nas Tasks 2 e 4.
3. **Reavaliar o mesmo snapshot** (retry da task, CLI 2×) → um único `deal` e um único `deal_score`, mesmo resultado; deal `published`/`expired` nunca é reaberto. Teste na Task 5.
4. **Termo de acessório como substring de palavra legítima** ("capa" em "capacidade", "case" em "showcase") → não é acessório; "Capa para Galaxy" é. Teste na Task 2.
5. **Falha de curadoria no meio do lote** (bug/erro de banco ao avaliar) → snapshot continua gravado, run continua `succeeded`, `curation_errors` contado e o CLI sai com 1. Teste na Task 6.

---

### Task 1: Configuração `config/scoring.yaml` validada

**Files:**
- Create: `config/scoring.yaml`, `app/curation/config.py`, `tests/curation/__init__.py`, `tests/curation/test_config.py`
- Modify: `app/core/config.py` (`scoring_config_path`), `app/worker.py` (carrega no import), `.env.example`

**Interfaces:**
- Produces: `ScoringConfigError(ValueError)`; `load_scoring_config(path: Path | str | None = None) -> ScoringConfig` (default `DEFAULT_SCORING_PATH = <repo>/config/scoring.yaml`).
- Produces: `ScoringConfig` (Pydantic, frozen, `extra="forbid"`): `version: str`, `thresholds: Thresholds(auto_min_score:int=80, auto_min_confidence:Decimal=0.70, review_min_score:int=60, auto_min_history_snapshots:int=3)`, `gates: GateParams(max_price_age_minutes:int, min_seller_reputation:Decimal (0..100), default_min_sane_price:Decimal, accessory_blocklist:list[str])`, `weights: dict[ComponentName, int]` (7 chaves, soma 100), `components: ComponentParams`, `confidence: ConfidenceParams`, `categories: dict[str, CategoryOverride]`.
- Produces: `CategoryOverride(relevance: Decimal | None, rating_prior_mean: Decimal | None, weights: dict[str, int] | None)` e `ScoringConfig.for_category(slug: str | None, category_config: Mapping[str, Any] | None) -> CategoryRules`, com `CategoryRules(slug, weights: dict[str,int], relevance: Decimal, rating_prior_mean: Decimal, min_sane_price: Decimal, accessory_terms: tuple[str, ...])`. Precedência: `Category.config["scoring"]` > `scoring.yaml categories[slug]` > defaults; `min_sane_price` e `accessory_blocklist` vêm de `Category.config` (já existentes); termos de acessório = global ∪ categoria (normalizados sem acento, casefold), salvo `accessory_ignore_global: true`. Pesos mesclados revalidados (soma 100) — erro → `ScoringConfigError`.
- Produces: `COMPONENTS: tuple[str, ...] = ("discount_vs_median", "historical_low", "cross_listing", "seller", "rating", "category_relevance", "shipping")`; `normalize_text(s: str) -> str`.
- Produces: `Settings.scoring_config_path: Path` (env `SCORING_CONFIG_PATH`, default `config/scoring.yaml`).

- [x] **Step 1: testes que falham** — `test_default_file_loads` (versão não vazia, pesos = valores do design, soma 100, limiares 80/0.70/60); `test_weights_must_sum_100`; `test_unknown_key_rejected`; `test_float_rejected` (`auto_min_confidence: 0.7` sem aspas); `test_version_required_and_max_32`; `test_category_override_precedence` (YAML define relevância 0.9, `Category.config.scoring.relevance` "0.4" vence); `test_category_weights_override_revalidated` (soma ≠ 100 → `ScoringConfigError`); `test_accessory_terms_union_and_normalized` ("Película" → "pelicula"); `test_accessory_ignore_global`; `test_min_sane_price_from_category_config_or_default`; `test_settings_scoring_path_default`.
- [x] **Step 2:** `uv run pytest tests/curation -q` → FAIL (ImportError).
- [x] **Step 3:** implementar; `app/worker.py` chama `load_scoring_config(_settings.scoring_config_path)` no import.
- [x] **Step 4:** PASS + ruff.
- [x] **Step 5:** commit `feat(curation): config de scoring versionada e validada`.

### Task 2: Fatos do snapshot, códigos de motivo e hard gates

**Files:**
- Create: `app/curation/facts.py`, `app/curation/reasons.py`, `app/curation/gates.py`, `tests/curation/factories.py`, `tests/curation/test_gates.py`

**Interfaces:**
- Produces: `Reason(StrEnum)` com códigos estáveis — gates: `unavailable`, `stale_price`, `mock_in_production`, `out_of_scope_category`, `accessory`, `below_sane_price`, `low_seller_reputation`, `coupon_expired`, `shipping_unknown_international`; decisão: `low_score`, `low_confidence`, `insufficient_history`, `score_below_auto`. `GATE_REASONS: frozenset[Reason]`.
- Produces: `SnapshotFacts` (dataclass frozen): `snapshot_id:int, listing_id:int, marketplace:str, title:str, category_slug:str|None, category_active:bool, data_origin:str, source:str, observed_at:datetime, available:bool, price:Decimal, price_with_coupon:Decimal|None, list_price:Decimal|None, shipping_cost:Decimal|None, international:bool, comparable_price:Decimal, rating:Decimal|None, rating_count:int|None, sold_count:int|None, seller_known:bool, seller_official:bool, seller_reputation:Decimal|None, coupon_still_valid:bool|None, product_id:int|None, peer_prices:tuple[Decimal,...], history:PriceStats`. Propriedade `item_price = price_with_coupon or price`.
- Produces: `check_gates(facts: SnapshotFacts, rules: CategoryRules, cfg: ScoringConfig, *, now: datetime, app_env: str) -> list[Reason]` — todos os gates violados, na ordem do enum (não para no primeiro: o relatório precisa da distribuição).
- Produces (testes): `make_facts(**overrides) -> SnapshotFacts`, `make_stats(**overrides) -> PriceStats`.

Regras decididas: `stale_price` se `now − observed_at > max_price_age_minutes` (60); `mock_in_production` se `data_origin == "mock"` e `app_env == "production"`; `out_of_scope_category` se sem categoria ou categoria inativa; `accessory` por termo inteiro (regex com fronteira alfanumérica sobre texto normalizado); `below_sane_price` compara `item_price` (sem frete/impostos, que mascarariam um preço errado); `low_seller_reputation` só com reputação conhecida (0..100) < 60 e não loja oficial; `coupon_expired` se `coupon_still_valid is False`; `shipping_unknown_international` se `international` e `shipping_cost is None`.

- [x] **Step 1: testes table-driven** (`pytest.mark.parametrize` com id por caso): cada gate isolado dispara exatamente seu código; item limpo → `[]`; múltiplos gates acumulam em ordem; `test_accessory_word_boundary` ("SSD 1TB alta capacidade" e "Gabinete showcase" passam; "Capa para Galaxy" e "PELÍCULA de vidro" falham); `test_domestic_unknown_shipping_is_not_a_gate`; `test_mock_ok_outside_production` (local/test/staging); `test_official_store_skips_reputation_gate`.
- [x] **Step 2–4:** FAIL → implementar → PASS + ruff.
- [x] **Step 5:** commit `feat(curation): hard gates com motivos estáveis`.

### Task 3: Componentes do score e total

**Files:**
- Create: `app/curation/score.py`, `tests/curation/test_score.py`

**Interfaces:**
- Produces: `score_components(facts: SnapshotFacts, rules: CategoryRules, cfg: ScoringConfig) -> dict[str, Decimal]` (chaves = `COMPONENTS`, valores 0..1 com 4 casas) e `total_score(components: Mapping[str, Decimal], weights: Mapping[str, int]) -> int`.

Fórmulas (p = `comparable_price`, preço final):
- `discount_vs_median`: `ref = min(mediana_30d, mediana_90d)` dentre as conhecidas (a menor é conservadora contra preço inflado antes da "promoção"); `parte_mediana = clamp((ref − p)/ref / full_discount)` (0.30), 0 sem histórico; `parte_lista = list_price_cap × clamp((list − item_price)/list / full_discount)`; componente = `max` das duas.
- `historical_low`: sem mínimo → 0; `p ≤ min` → 1; senão `clamp(1 − ((p − min)/min)/decay)` (decay 0.15).
- `cross_listing`: sem produto ou sem pares → `neutral` (0.5); senão `(nº pares mais caros + ½ nº iguais) / nº pares`.
- `seller`: desconhecido → 0.3; oficial → 1; reputação conhecida → `rep/100`; senão 0.5.
- `rating`: votos `n = rating_count`, ou `floor(sold_count × 0.1)` se não houver contagem; sem rating → `n = 0`; Bayesiano `(C·m + n·r)/(C + n)` com `C = prior_votes` (50) e `m = rules.rating_prior_mean`; componente `clamp((bayes − floor)/(5 − floor))` (floor 3.5).
- `category_relevance`: `rules.relevance`.
- `shipping`: desconhecido → 0.3; 0 → 1; senão `clamp(1 − (frete/p)/max_share)` (0.10).

- [x] **Step 1: testes table-driven** por componente (casos com valores exatos: mediana 1000 e p 850 → 0.5000; p 700 → 1; p 1100 → 0; sem histórico e De/Por 5499→3999 → 0.2273 (= 0.25 × 0.9093); mínimo 1000, p 1075 → 0.5000; pares [900, 1000, 1000, 1200] com p 1000 → 0.5000; rating 4.8 sem contagem com 4100 vendas → 0.8312; sem rating → prior 4.3 → 0.5333…); `test_total_is_floor_of_weighted_sum`; `test_total_deterministic_and_bounded` (todos 1 → 100; todos 0 → 0); `test_list_price_alone_cannot_reach_review` (De/Por 90% de desconto, resto neutro → score < 60).
- [x] **Step 2–4:** FAIL → implementar → PASS + ruff.
- [x] **Step 5:** commit `feat(curation): componentes e total do Deal Score`.

### Task 4: Confiança e regra de decisão

**Files:**
- Create: `app/curation/confidence.py`, `app/curation/decision.py`, `tests/curation/test_confidence.py`, `tests/curation/test_decision.py`

**Interfaces:**
- Produces: `Confidence(total: Decimal, components: dict[str, Decimal], source_factor: Decimal)` e `compute_confidence(facts: SnapshotFacts, cfg: ScoringConfig, *, now: datetime, app_env: str) -> Confidence`.
- Produces: `decide(*, gates: Sequence[Reason], score: int, confidence: Decimal, history_snapshots: int, cfg: ScoringConfig) -> tuple[DealStatus, list[Reason]]` com `DealStatus = Literal["approved", "review", "rejected"]`.

Confiança = `floor₂(Σ wᵢ·cᵢ × fator_fonte)`, pesos `history_days 0.30, snapshots 0.25, freshness 0.10, completeness 0.20, product_match 0.15`:
`history_days = min(dias/14, 1)`; `snapshots = min(n/10, 1)` (ambos do histórico **anterior**); `freshness = clamp(1 − idade/max_price_age)`; `completeness = 0.5·frete conhecido + 0.3·vendedor conhecido + 0.2·rating conhecido` (o redutor para frete doméstico desconhecido); `product_match`: sem produto 0, produto sem pares 0.5, com pares 1. Fator da fonte: `api 1.0, manual 0.85, mock 0.5`; em `local`/`test` o mock usa o fator de `api` ("mock é ok em local"). Sem histórico o máximo é 0.45 < 0.70.
Decisão: gates → `rejected` + gates; `score ≥ 80 ∧ conf ≥ 0.70 ∧ histórico ≥ 3` → `approved`; `score ≥ 60 ∨ conf < 0.70` → `review` com motivos (`low_confidence`, `insufficient_history`, `score_below_auto`, os que se aplicam); senão `rejected` + `low_score`. `rejection_reasons` = "por que não foi aprovado".

- [x] **Step 1: testes** — `test_no_history_confidence_below_auto` (melhor caso sem histórico = 0.45); `test_full_history_confidence` (20 dias, 12 snapshots, tudo conhecido, com pares → 1.00); `test_domestic_unknown_shipping_reduces_confidence` (−0.10); `test_mock_factor_by_env` (local 1.0, staging 0.5); `test_confidence_floors` (0.6999 → 0.69); decisão table-driven: (gates → rejected), (85, 0.80, 5 → approved), (85, 0.80, 2 → review [insufficient_history]), (85, 0.60, 5 → review [low_confidence]), (65, 0.90, 5 → review [score_below_auto]), (40, 0.30, 0 → review [low_confidence, insufficient_history, score_below_auto]), (40, 0.90, 5 → rejected [low_score]), limites exatos 80/0.70/60.
- [x] **Step 2–4:** FAIL → implementar → PASS + ruff.
- [x] **Step 5:** commit `feat(curation): confiança e regra de decisão`.

### Task 5: Serviço `evaluate_snapshot`, migration 0006 e métricas SQL

**Files:**
- Create: `app/curation/service.py`, `migrations/versions/0006_curation_metrics.py`, `tests/db/test_curation_service.py`, `tests/db/test_migration_0006.py`
- Modify: `app/curation/models.py` (`Deal.evaluated_at`)

**Interfaces:**
- Consumes: Tasks 1–4; `price_stats(session, listing_id, *, now, until)`; `apply_coupon`.
- Produces: `SnapshotNotFound(LookupError)`; `load_facts(session, snapshot_id: int, *, config: ScoringConfig, now: datetime) -> tuple[SnapshotFacts, CategoryRules]`; `evaluate_snapshot(session, snapshot_id: int, *, config: ScoringConfig, now: datetime, app_env: str) -> DealDecision` (faz `flush`, nunca `commit`); `DealDecision(deal_id:int, snapshot_id:int, status:str, score:int, confidence:Decimal, reasons:tuple[str,...], scoring_version:str, reevaluated:bool)`; `CurationContext(config: ScoringConfig, app_env: str)` (dataclass frozen, usado pelo pipeline).
- Produces (banco): coluna `deal.evaluated_at TIMESTAMPTZ NULL` + índice `ix_deal_evaluated_at`; views `deal_decision_daily(day, marketplace, data_origin, status, scoring_version, deals, avg_score, avg_confidence)` e `deal_reason_daily(day, marketplace, data_origin, status, reason, deals)` (dia UTC de `evaluated_at`).

Algoritmo: `INSERT deal(status='candidate') ON CONFLICT (snapshot_id) DO NOTHING` → `SELECT … FOR UPDATE` → se `published`/`expired`, devolve sem alterar (`reevaluated=False`) → senão calcula e grava status, motivos, score, confiança, versão, `evaluated_at=now`, e `deal_score(components={"score":…, "confidence":…, "inputs":…}, weights={"score":…, "confidence":…}, total)` (valores como string decimal). Pares: último snapshot (disponível) de cada outro listing do mesmo produto e mesma origem, observado em `[observed_at − 48 h, observed_at]`. `coupon_still_valid`: há cupom público vigente em `now` (do listing ou geral) que reproduz `price_with_coupon` sobre `price`.

- [x] **Step 1: testes (banco)** — `test_rich_history_drop_is_approved` (12 snapshots em 20 dias a 1000.00, novo a 700.00 com frete 0, loja oficial, rating → `approved`, score ≥ 80, confiança ≥ 0.70, breakdown gravado); `test_absurd_price_is_rejected_even_with_great_score` (mesma história, 5.00 → `rejected`, `below_sane_price`, score alto gravado); `test_no_history_never_approved` (item perfeito sem histórico → `review`, `low_confidence`); `test_evaluate_twice_is_idempotent` (1 deal, 1 deal_score, mesma decisão); `test_published_deal_not_reevaluated`; `test_history_excludes_evaluated_snapshot` (o próprio snapshot não vira "mínimo histórico"); `test_peers_from_same_product` (2 listings com mesmo produto); `test_coupon_expired_gate`; `test_international_unknown_shipping_rejected`; `test_mock_in_production_rejected`; `test_views_count_by_status_and_reason`. Migration: `test_0006_downgrade_and_upgrade` (coluna e views somem e voltam).
- [x] **Step 2–4:** FAIL → implementar → PASS + `uv run alembic check` limpo.
- [x] **Step 5:** commit `feat(curation): evaluate_snapshot idempotente, migration 0006 e views de métricas`.

### Task 6: Integração no pipeline (descoberta, watchlist, tasks, `--once`)

**Files:**
- Modify: `app/discovery/service.py`, `app/discovery/watchlist.py`, `app/tasks/__init__.py`, `app/tasks/discovery.py`, `app/discovery/run.py`
- Test: `tests/db/test_curation_pipeline.py`, `tests/db/test_cli_run.py`, `tests/tasks/test_tasks.py`

**Interfaces:**
- Consumes: `evaluate_snapshot`, `CurationContext`, `load_scoring_config`.
- Produces: kw opcional `curation: CurationContext | None = None` em `persist_items`, `discover_category`, `discover_all`, `refresh_watchlist`; `RunCounters.decisions: Counter[str]`, `RunCounters.curation_errors: int`; `RunSummary.decisions: dict[str, int]` (default `{}`) e `RunSummary.curation_errors: int = 0`; `TaskDeps.curation: CurationContext | None = None`.

Decisão: inline, depois do commit do item, em transação própria (`evaluate_snapshot` + `commit`; exceção → `rollback`, log `curation_failed`, `curation_errors += 1`). Não altera o status do run (o snapshot foi gravado). CLI: linha `CURADORIA aprovados=… revisão=… rejeitados=… falhas=…`; exit 1 também se houver `curation_errors`; config inválida → exit 2.

- [x] **Step 1: testes** — `test_pipeline_twice_produces_expected_distribution` (seed + `discover_all` 2× com mocks e relógio crescente → 128 deals: 0 approved, 60 review, 68 rejected; motivos: `unavailable` 24, `accessory` 24, `below_sane_price` 24, `shipping_unknown_international` 32; todo deal com `scoring_version`); `test_curation_failure_keeps_snapshot` (evaluate que levanta → snapshot gravado, run `succeeded`, `curation_errors == n`); `test_watchlist_evaluates_snapshots`; `test_without_curation_no_deals` (compatibilidade); CLI: saída contém `CURADORIA`; `test_task_passes_curation_context` (fake deps).
- [x] **Step 2–4:** FAIL → implementar → PASS + ruff.
- [x] **Step 5:** commit `feat(curation): avaliação inline na descoberta e watchlist`.

### Task 7: CLI de relatório e documentação

**Files:**
- Create: `app/curation/report.py`, `tests/db/test_curation_report.py`
- Modify: `docs/ARCHITECTURE.md`, `docs/SETUP.md`, `README.md`, `.env.example`

**Interfaces:**
- Produces: `CurationReport(since: date, total: int, by_status: dict[str,int], by_marketplace: dict[str, dict[str,int]], top_reasons: list[tuple[str,str,int]], versions: list[str], avg_score: dict[str, Decimal | None])`; `build_report(session, *, since: date, marketplace: str | None = None, top: int = 10) -> CurationReport`; `main(argv: list[str] | None = None, *, session_factory=None) -> int` — `python -m app.curation.report [--days N=7] [--marketplace CODE] [--top N=10]`.

- [x] **Step 1: testes** — `test_report_counts_from_views` (deals criados à mão: contagens por status/marketplace e motivos ordenados por frequência); `test_report_cli_prints_sections` (`STATUS`, `POR MARKETPLACE`, `MOTIVOS`, exit 0); `test_report_empty_database` (mensagem "nenhum deal", exit 0).
- [x] **Step 2–4:** FAIL → implementar → PASS.
- [x] **Step 5:** docs (ARCHITECTURE: fluxo e fórmulas da fase 4, interfaces para a fase 5; SETUP: `SCORING_CONFIG_PATH`, calibração, consultas SQL, CLI; README: estado fases 0–4; `.env.example`). Suíte com e sem banco, ruff, `alembic check`; rodar `--once` 2× + relatório contra o compose e colar a saída nos Desvios.
- [x] **Step 6:** commit `feat(curation): relatório de decisões e documentação da fase 4`.

---

## Self-review

- Cobertura: config versionada + override + validação na subida (T1); gates com enum e frete desconhecido (T2, T4); 7 componentes, De/Por limitado, total inteiro determinístico, `until` excluindo o snapshot (T3, T5); confiança separada com dias/snapshots/fonte/frescor/completude (T4); `evaluate_snapshot` idempotente com `scoring_version` e breakdown (T5); pipeline inline + `--once` (T6); métricas SQL (T5 views) + relatório (T7); testes pedidos: table-driven (T2–T4), confiança (T4), idempotência (T5), ponta a ponta 2× (T6), preço errado e sem histórico (T5).
- Tipos: `ScoringConfig`/`CategoryRules` (T1) consumidos em T2–T5; `SnapshotFacts` (T2) em T3–T5; `Reason` (T2) em T4/T5/T7; `CurationContext` (T5) em T6.
- Review Focus: 1 → T5; 2 → T2/T4; 3 → T5; 4 → T2; 5 → T6.

## Desvios do plano

Registrados durante a execução (2026-11-28). Cada item: o que mudou / decidi — por quê — custo se errado.

- **Task 1:** `DEFAULT_SCORING_PATH` mora em `app/core/config.py` (reexportado por `app/curation/config.py`) para `Settings.scoring_config_path` não importar a curadoria. `.env.example` deixa `SCORING_CONFIG_PATH` comentado: um caminho relativo dependeria do diretório atual.
- **Task 1:** escala de `seller.reputation_score` fixada em 0..100 (a coluna é `NUMERIC(5,2)` e nenhum conector a preenche hoje). Custo se errado: o gate de reputação e o componente de vendedor precisam de reescala quando um conector real popular a coluna.
- **Task 1:** override no banco usa a chave `category.config["scoring"]` (relevance, rating_prior_mean, weights); acessórios: `accessory_blocklist` da categoria **somada** à global, e `accessory_ignore_global: true` desliga a global. Override inválido no banco não derruba a subida (não é lido na subida): falha a avaliação daquela categoria (`curation_failed`).
- **Task 1:** lista global de acessórios propositalmente curta (película, capinha, adesivo, skin, chaveiro): "case", "suporte", "cabo" são acessório numa categoria e produto noutra (gabinete = case), então ficam nas listas por categoria.
- **Task 3:** o valor esperado do rating no plano (4.8 com 4100 vendas → 0.8312) estava com erro de conta; o correto, e testado, é 0.8304 ((50·4.3 + 410·4.8)/460 = 4.7457 → 0.8304).
- **Task 3/4:** score e confiança são truncados (`floor`), não arredondados — arredondar 79.5 para 80 ou 0.695 para 0.70 empurraria deals para dentro do limiar.
- **Task 4:** além da confiança, `approved` exige `auto_min_history_snapshots` (3) snapshots anteriores: com 2 snapshots espaçados de 14 dias a fórmula daria 0.80 de confiança. Gera o motivo `insufficient_history`.
- **Task 4:** `rejection_reasons` é preenchido também em `review` (motivos de não aprovação: `low_confidence`, `insufficient_history`, `score_below_auto`); o relatório separa por status. Custo: o nome da coluna fica impreciso; a fase 5 deve filtrar por `status`.
- **Task 5:** a assinatura pedida `evaluate_snapshot(session, snapshot_id, *, config, now)` ganhou `app_env` obrigatório (gate `mock_in_production` e fator de fonte do mock). Exigir o argumento obriga o chamador a declarar o ambiente; um default silencioso tornaria esse gate opcional sem que ninguém percebesse.
- **Task 5:** `DealDecision.score`/`confidence` são `Optional` (um deal terminal antigo pode não tê-los); `reevaluated=False` quando o deal já estava `published`/`expired`.
- **Task 5:** o score é calculado e gravado mesmo quando um gate rejeita: a calibração precisa saber que um preço errado teria tirado 90 pontos. A decisão continua `rejected`.
- **Task 5:** migration 0006 adiciona `deal.evaluated_at` (indexada): `created_at` é `server_default now()`, então não refletia o `now` injetado nem as reavaliações; as views usam o dia UTC de `evaluated_at`.
- **Task 5:** `coupon_expired` é aproximado: o snapshot não guarda qual cupom foi aplicado, então o gate verifica se **algum** cupom público vigente do listing/marketplace reproduz `price_with_coupon` a partir de `price`. Custo: dois cupons com o mesmo desconto se mascaram mutuamente.
- **Task 5:** pares de `cross_listing` são o último snapshot de cada outro listing do produto (mesma `data_origin`) em `[observed_at − 48 h, observed_at]`; se esse último estiver indisponível, o listing é ignorado (não se volta a um preço disponível mais antigo).
- **Task 6:** integração inline (não task `curation.evaluate`): menos peças, sem fila, sem estado intermediário entre tasks. Falha de curadoria não muda o status do run (o snapshot foi gravado), mas faz o CLI sair com 1. Não há backfill automático de snapshots sem deal (achado por SQL; documentado em SETUP).
- **Task 7:** commit dividido em dois (CLI de relatório; documentação), para não perder trabalho em interrupções por limite de API durante a execução.
- **Execução:** o relatório e o `--once` do passo final rodaram no banco de desenvolvimento do compose (`zapofertas`), cujo schema eu recriei (`DROP SCHEMA public CASCADE`) antes de `alembic upgrade head` + seed; o volume é descartado no fim (`docker compose down -v`).

### Saída contra o Postgres do compose (schema recriado, `alembic upgrade head` + seed)

Primeira execução do `--once` (12 linhas `succeeded` omitidas):

```
TOTAL runs=76 (vazios=64 pulados=0 parciais=0 falhos=0) vistos=64 novos=64 erros=0 | banco: listings=64 snapshots=64 produtos=16
CURADORIA aprovados=0 revisão=30 rejeitados=34 falhas=0 (versão 2026-11-28.1; detalhes: python -m app.curation.report)
```

Segunda execução:

```
TOTAL runs=76 (vazios=64 pulados=0 parciais=0 falhos=0) vistos=64 novos=0 erros=0 | banco: listings=64 snapshots=128 produtos=16
CURADORIA aprovados=0 revisão=30 rejeitados=34 falhas=0 (versão 2026-11-28.1; detalhes: python -m app.curation.report)
```

`python -m app.curation.report`:

```
Curadoria desde 2026-11-22 (dia UTC) · deals=128 · versões: 2026-11-28.1

STATUS       deals      %   score médio
review          60   46.9   44.0
rejected        68   53.1   42.2

POR MARKETPLACE
aliexpress    rejected=32
amazon        review=20 rejected=12
mercadolivre  review=20 rejected=12
shopee        review=20 rejected=12

MOTIVOS (status · motivo · deals)
review     insufficient_history                 60
review     low_confidence                       60
review     score_below_auto                     60
rejected   shipping_unknown_international       32
rejected   accessory                            24
rejected   below_sane_price                     24
rejected   unavailable                          24
```

Nenhum `approved` no pipeline mock, como esperado: as fixtures não mudam de preço e não há histórico (confiança ≤ 0.47). Todo o AliExpress cai em `shipping_unknown_international`: o mock marca os itens como internacionais e nenhum informa frete.

### Correções pós-revisão

Achados da revisão independente da fase 4 (2026-11-28), corrigidos com TDD: cada cenário virou
primeiro um teste de banco que reproduzia o erro (o deal saía `approved`) e depois passou. A
numeração é a da revisão. `config/scoring.yaml` foi de `2026-11-28.1` para `2026-11-28.3`.

1. **C1 — preço errado com histórico bom era aprovado** (RTX 4090: 12 snapshots a R$ 12.000, depois
   R$ 1.200 → approved, score 90). Novo bloqueio `suspicious_discount`: desconto >
   `approval_blockers.max_auto_discount_pct` (0.60, override por categoria em `scoring`) sobre a menor
   mediana própria, **ou** preço < `min_peer_ratio` (0.40) × mediana dos pares. Bloqueios impedem
   `approved` (vai para `review`), mas nunca rejeitam sozinhos: se o score for < 60 e a confiança
   alta, a regra de `low_score` continua valendo. Commit `1ccb957`.
2. **I1 — mais caro que outras lojas era aprovado** (queda de R$ 2.000 para R$ 1.000 com 3 pares a
   R$ 900). Novo bloqueio `above_peer_median` (preço final > mediana dos pares). Commit `1ccb957`.
3. **C2 — horas de histórico bastavam** (10 snapshots a cada 30 min + 1 par → approved, score 98,
   conf 0.70). `thresholds.auto_min_history_days` (7) virou condição de `approved` com o motivo novo
   `insufficient_history_days` (separado de `insufficient_history`, que conta snapshots). Pesos da
   confiança rebalanceados para dias 0.40 / snapshots 0.20 / frescor 0.05 / completude 0.20 / produto
   0.15: sem dias de histórico o teto é 0.60. O frescor é sempre 1 na avaliação inline, por isso o
   peso baixo; está documentado em `scoring.yaml`, no módulo e na ARCHITECTURE. Commit `20b1ef0`.
4. **M1 — vendedor desconhecido era aprovado.** Bloqueio `unknown_seller`. Commit `91da12a`.
5. **I3 — piso de sanidade e lista de acessórios sem validação.** `min_sane_price` precisa ser > 0
   (seed e `for_category`; `default_min_sane_price` também > 0); `accessory_blocklist` precisa ser
   lista de strings (string pura é erro). Categoria sem piso próprio → bloqueio
   `missing_sane_price` (o default global continua como piso do gate). Commit `91da12a`.
6. **I2 — plural de acessório passava** ("Kit 3 Películas", "Capas", "Suportes", "Cabos"). Cada
   palavra do termo aceita -s/-es e, se termina em -ão, -ões/-ães/-ãos, sempre com fronteira de
   palavra; "capacidade", "capacete" e "cabeamento" continuam não casando. Commit `672b66d`.
7. **I4 — contrato com a fase 5 (superação).** As avaliações do mesmo listing são serializadas por
   `FOR UPDATE` no `listing`. Deals `candidate`/`review`/`approved` de snapshots anteriores viram
   `expired` com o motivo `superseded`; um snapshot antigo avaliado depois de um mais novo nasce
   `expired`/`superseded`; `rejected`/`published`/`expired` não são tocados. O teste de concorrência
   (4 threads, conexões próprias, commits reais) falha 6 de 6 vezes sem o lock (mutação checada).
   A ARCHITECTURE documenta que a fase 5 publica só `approved` não superado, trava o deal ao
   enfileirar e revalida preço/disponibilidade/link antes de enviar. Efeito no pipeline mock: os 30
   `review` da 1ª rodada passam a `expired`. Commit `6717883`.
8. **M2 — mutantes sobreviventes.** Testes para: cupom não público não valida o preço; cupom de outra
   `data_origin` não valida (filtro novo na curadoria e em `find_public_coupon`, que a normalização
   agora chama com a origem do item); pares exigem a mesma origem. Removi cada filtro um por vez e
   em todos os casos algum teste falhou. Commit `d2842ec`.
9. **M4 — categoria.** Na normalização, a categoria pedida na descoberta (`fallback_category_slug`)
   vence o `category_hint` do conector quando ambos existem; o hint vale quando não há categoria
   pedida ou ela não existe. Commit `240fe3e`. Efeito colateral não tratado: um listing descoberto em
   duas categorias tem a categoria sobrescrita pela última descoberta (o upsert faz `COALESCE` com o
   valor novo).
10. **M3 e M5 — débito registrado, não corrigido.**
    - M3 (performance): ~8 queries por snapshot avaliado; `price_stats` carrega para Python até ~4.300
      snapshots/listing (90 dias a cada 30 min) a cada avaliação; um `deal` + `deal_score` JSONB por
      snapshot. Aceitável no MVP; considerar mediana em SQL ou cache por listing/run.
    - M5: `coupon_expired` é aproximado (o snapshot não guarda o cupom aplicado) — custo aceito.

Outros débitos que ficam: não há backfill automático de snapshots sem deal; `seller.reputation_score`
continua sem fonte; o `coupon_expired` segue aproximado (o snapshot não guarda o cupom aplicado).

#### Saída contra o Postgres do compose após as correções (schema recriado + seed)

1ª e 2ª execuções do `--once`:

```
TOTAL runs=76 (vazios=64 pulados=0 parciais=0 falhos=0) vistos=64 novos=64 erros=0 | banco: listings=64 snapshots=64 produtos=16
CURADORIA aprovados=0 revisão=30 rejeitados=34 falhas=0 (versão 2026-11-28.3; detalhes: python -m app.curation.report)
TOTAL runs=76 (vazios=64 pulados=0 parciais=0 falhos=0) vistos=64 novos=0 erros=0 | banco: listings=64 snapshots=128 produtos=16
CURADORIA aprovados=0 revisão=30 rejeitados=34 falhas=0 (versão 2026-11-28.3; detalhes: python -m app.curation.report)
```

`python -m app.curation.report --top 20`:

```
Curadoria desde 2026-11-22 (dia UTC) · deals=128 · versões: 2026-11-28.3

STATUS       deals      %   score médio
review          30   23.4   54.0
rejected        68   53.1   42.2
expired         30   23.4   34.0

POR MARKETPLACE
aliexpress    rejected=32
amazon        review=10 rejected=12 expired=10
mercadolivre  review=10 rejected=12 expired=10
shopee        review=10 rejected=12 expired=10

MOTIVOS (status · motivo · deals)
rejected   shipping_unknown_international       32
expired    insufficient_history                 30
expired    insufficient_history_days            30
expired    low_confidence                       30
expired    score_below_auto                     30
expired    superseded                           30
review     insufficient_history                 30
review     insufficient_history_days            30
review     low_confidence                       30
review     score_below_auto                     30
rejected   accessory                            24
rejected   below_sane_price                     24
rejected   unavailable                          24
expired    unknown_seller                        9
review     unknown_seller                        9
```
