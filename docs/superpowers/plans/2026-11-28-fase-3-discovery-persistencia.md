# Fase 3 — Discovery, Normalização e Persistência Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Pipeline mock → banco: descoberta por (marketplace, categoria), normalização de `RawListing` em seller/listing/produto/snapshot com `final_price`, watchlist, estatísticas de preço para a fase 4, retenção, tasks Celery com lock e um CLI síncrono `--once`.

**Architecture:** Serviços síncronos puros em `app/pricing`, `app/catalog`, `app/discovery` (recebem `Session`/factory, conectores e config por parâmetro); tasks Celery finas em `app/tasks/` só montam dependências (sessão, registry, Redis) e chamam os serviços. Upserts via `INSERT … ON CONFLICT` do Postgres; snapshots append-only. Cada (marketplace, categoria) roda na sua própria transação e com lock Redis, e qualquer exceção é contida ali.

**Tech Stack:** Python 3.12, SQLAlchemy 2.0 (sync, `postgresql.insert`), Alembic, Celery 5 (beat), redis-py, fakeredis, pytest, ruff.

**Spec:** `docs/superpowers/specs/2026-11-27-zapofertas-design.md` (§6 módulos e contrato, §7 modelo de dados e retenção, §8 preço final, §12 fase 3, §13 cadência). Plano anterior (interfaces existentes): `docs/superpowers/plans/2026-11-27-fundacao-fases-0-2.md`.

## Global Constraints

- Dinheiro: `Decimal` em Python, `NUMERIC(12,2)` no banco, arredondamento `ROUND_HALF_UP` para 2 casas. Nunca `float` (inclusive mediana e câmbio).
- Timestamps `TIMESTAMPTZ`/`datetime` com tz UTC; serviços recebem `now: datetime` injetável.
- `data_origin` de seller/listing/snapshot/collection_run = `data_origin` do `RawListing`/conector; nunca muda num listing existente (trigger `price_snapshot_origin_guard`).
- Matching de produto só por identificador forte (EAN/GTIN/ASIN/MPN+marca). Sem fuzzy.
- Preço final = `price_with_coupon` (cupom público válido) ou `price`, + `shipping_cost` (se conhecido), + `estimated_taxes` (internacional). Descontos condicionais não entram.
- Impostos internacionais: UF de referência `SP`, ICMS `0.18`, II `0` até US$ `50` (Remessa Conforme), `0.60` acima com dedução US$ `20`, câmbio `USD_BRL` estático — **tudo em `Settings`**, nada hardcoded no cálculo.
- Cadência default: descoberta a cada 30 min, watchlist a cada 2 h, retenção diária — configurável por env.
- Tasks Celery só chamam serviços; lock Redis por (marketplace, categoria); idempotentes (rodar 2× não duplica listing; gera 2 snapshots).
- Falha de um marketplace/categoria nunca afeta os demais; toda falha vira `IntegrationError`.
- Fora do escopo: curadoria/score (fase 4), publicação (5+), conectores reais (7).
- `ruff check` e `ruff format --check` limpos em todo commit; testes de banco em banco `*_test`.

## Review Focus

1. **Mesmo `external_id` chega com `data_origin` diferente do listing já gravado** (ex.: mock gravado, depois conector real) → item rejeitado com `IntegrationError` (`OriginMismatch`), demais itens do lote seguem; nunca altera a origem do listing. Teste na Task 3.
2. **Mesmo GTIN chega por dois marketplaces com formatos diferentes** (`"7891234567895"` vs `"07891234567895"`, ou como `ean` num e `gtin` noutro) → um único `Product`; GTIN com dígito verificador inválido é ignorado. Testes nas Tasks 2 e 3.
3. **Conector levanta no meio do lote / exceção não-ConnectorError (bug)** → run `failed` com `IntegrationError`, outros marketplaces `succeeded`; o run nunca fica preso em `running` por exceção capturável. Teste na Task 4.
4. **Preço em USD ou moeda desconhecida** → USD convertido para BRL pelo `USD_BRL` (original fica em `raw`); outra moeda → item rejeitado com erro, sem gravar snapshot com moeda misturada. Teste na Task 3.
5. **Estatísticas com snapshots indisponíveis ou só fora da janela** → mínimo/mediana ignoram `available=false`; mediana 30d `None` quando não há ponto na janela (sem cair para zero). Teste na Task 6.

---

### Task 1: Configuração de preço/agenda e cálculo puro de preço final

**Files:**
- Modify: `app/core/config.py`, `.env.example`
- Create: `app/pricing/final_price.py`
- Test: `tests/pricing/__init__.py`, `tests/pricing/test_final_price.py`, `tests/core/test_config.py`

**Interfaces:**
- Produces (Settings, env homônimo em maiúsculas): `usd_brl: Decimal = Decimal("5.50")`, `tax_reference_uf: str = "SP"`, `tax_icms_rate: Decimal = Decimal("0.18")`, `tax_ii_threshold_usd: Decimal = Decimal("50")`, `tax_ii_rate_below: Decimal = Decimal("0")`, `tax_ii_rate_above: Decimal = Decimal("0.60")`, `tax_ii_deduction_usd: Decimal = Decimal("20")`, `discovery_interval_minutes: int = 30`, `watchlist_interval_minutes: int = 120`, `retention_hour_utc: int = 4`, `discovery_limit_per_category: int = 50`, `discovery_lock_ttl_s: int = 900`. Taxas validadas em `[0, 1)`, `usd_brl > 0`; float recusado como nos demais campos monetários.
- Produces: `PricingConfig` (dataclass frozen com os campos `usd_brl, reference_uf, icms_rate, ii_threshold_usd, ii_rate_below, ii_rate_above, ii_deduction_usd`) + `PricingConfig.from_settings(s: Settings) -> PricingConfig`.
- Produces: `estimate_import_taxes(customs_value_brl: Decimal, cfg: PricingConfig) -> Decimal` e `compute_final_price(*, price: Decimal, price_with_coupon: Decimal | None, shipping_cost: Decimal | None, international: bool, cfg: PricingConfig) -> PriceBreakdown` com `PriceBreakdown(estimated_taxes: Decimal | None, final_price: Decimal)`.

Algoritmo de impostos (decidido; documentar no docstring): valor aduaneiro = base + frete; `usd = valor / usd_brl`; `II = valor × rate_below` se `usd ≤ threshold`, senão `max(0, valor × rate_above − deduction_usd × usd_brl)`; ICMS "por dentro": `ICMS = (valor + II) × icms / (1 − icms)`; `taxes = II + ICMS`, quantizado.

- [x] **Step 1: testes que falham** — `test_domestic_final_price_is_price_plus_shipping` (100.00 + frete 15.00 → 115.00, taxes None); `test_coupon_price_replaces_price`; `test_unknown_shipping_is_not_added`; `test_international_below_threshold_only_icms` (valor 200.00, usd_brl 5.50 → II 0, ICMS = 200×0.18/0.82 = 43.90, final 243.90); `test_international_above_threshold_ii_with_deduction` (valor 550.00 = US$100 → II = 330.00 − 110.00 = 220.00; ICMS = 770×0.18/0.82 = 169.02; taxes 389.02; final 939.02); `test_threshold_is_inclusive` (exatamente US$50 → II 0); `test_rates_come_from_config` (icms 0.20 muda o resultado); `test_settings_pricing_defaults` e `test_settings_rejects_rate_ge_1` em `tests/core/test_config.py`.
- [x] **Step 2:** `uv run pytest tests/pricing tests/core/test_config.py -q` → FAIL (ImportError / atributo inexistente).
- [x] **Step 3:** implementar Settings + `final_price.py`; `.env.example` lista as novas variáveis.
- [x] **Step 4:** mesmo comando → PASS; `uv run ruff check . && uv run ruff format --check .` limpos.
- [x] **Step 5:** commit `feat(pricing): config de impostos/agenda e cálculo de preço final`.

### Task 2: Normalização de identificadores fortes

**Files:**
- Create: `app/catalog/identifiers.py`
- Test: `tests/catalog/__init__.py`, `tests/catalog/test_identifiers.py`

**Interfaces:**
- Produces: `strong_identifiers(identifiers: Mapping[str, str], brand: str | None = None) -> dict[str, str]` — chaves possíveis `gtin`, `asin`, `mpn` (tipos do enum `identifier_type`).
  - `ean`/`gtin`: só dígitos; comprimento 8, 12, 13 ou 14; dígito verificador GS1 (mod 10) válido; saída tipo `gtin`, zero-padded a 14 dígitos (EAN-13 e GTIN-14 do mesmo item coincidem). Inválido → descartado.
  - `asin`: `strip().upper()`, exatamente 10 alfanuméricos.
  - `mpn`: só com marca (argumento `brand` ou chave `brand` no mapping); valor `"<marca>|<mpn>"` minúsculo, espaços colapsados. Sem marca → descartado.
  - Demais chaves (`shopee_item`, `ae_product`, `mlb_catalog`, `sku`, …) → ignoradas (não são identificadores de produto entre marketplaces).

- [x] **Step 1: testes** — `test_ean13_and_gtin14_normalize_to_same_value` (`{"ean": "7891234567895"}` e `{"gtin": "07891234567895"}` → `{"gtin": "07891234567895"}`); `test_invalid_check_digit_is_dropped` (`"7891234567890"` → `{}`); `test_non_digit_or_bad_length_dropped`; `test_asin_uppercased_and_validated`; `test_mpn_requires_brand`; `test_mpn_with_brand_is_namespaced` (`{"mpn": " RTX4070-O12G ", "brand": "ASUS"}` → `{"mpn": "asus|rtx4070-o12g"}`); `test_weak_identifiers_ignored`.
- [x] **Step 2:** `uv run pytest tests/catalog/test_identifiers.py -q` → FAIL (ImportError).
- [x] **Step 3:** implementar.
- [x] **Step 4:** PASS + ruff.
- [x] **Step 5:** commit `feat(catalog): normalização de identificadores fortes (GTIN/ASIN/MPN+marca)`.

### Task 3: Normalizador RawListing → seller/listing/produto/snapshot

**Files:**
- Modify: `app/connectors/base.py` (RawListing), `app/connectors/mock/aliexpress.py`
- Create: `app/pricing/coupons.py`, `app/catalog/normalize.py`
- Test: `tests/db/test_normalize.py`, `tests/connectors/test_mock_parsers.py` (caso novo)

**Interfaces:**
- Consumes: `compute_final_price`, `PricingConfig` (Task 1); `strong_identifiers` (Task 2); modelos existentes.
- Produces (RawListing): campos novos com default — `shipping_cost: Decimal | None = None` (≥ 0, float recusado) e `international: bool = False`. O parser do AliExpress marca `international=True` (hipótese registrada: hotproduct é cross-border; o conector real decide pelo payload na fase 7).
- Produces: `find_public_coupon(session, *, marketplace_id: int, listing_id: int, code: str, now: datetime) -> Coupon | None` (mesmo marketplace, mesmo `code`, `is_public`, dentro de `valid_from/valid_until` quando definidos, `listing_id` nulo ou igual) e `apply_coupon(price: Decimal, coupon: Coupon) -> Decimal | None` (`discount_value` ou `discount_pct`; respeita `min_order`; resultado mínimo 0.01; nada aplicável → `None`).
- Produces: `class NormalizationError(Exception)`, subclasses `OriginMismatch` e `UnsupportedCurrency`.
- Produces: `normalize_listing(session: Session, raw: RawListing, *, marketplace_id: int, pricing: PricingConfig, now: datetime, collection_run_id: int | None = None, fallback_category_slug: str | None = None) -> NormalizeResult` com `NormalizeResult(listing_id: int, snapshot_id: int, product_id: int | None, created: bool)`. Faz `flush`, não `commit`.

Regras (decididas):
- Moeda: `BRL` como veio; `USD` → `price`, `list_price`, `shipping_cost` × `usd_brl` (quantizado), snapshot gravado em `BRL`; outra → `UnsupportedCurrency`.
- Seller: upsert `ON CONFLICT (marketplace_id, external_id)` atualizando `name` (se veio) e `is_official_store` (se veio); sem `seller_external_id` → `seller_id` nulo; nome ausente → `external_id` como nome.
- Listing: upsert `ON CONFLICT (marketplace_id, external_id) DO UPDATE` de `canonical_url, title, image_url, seller_id, category_id (COALESCE com o atual), last_seen_at = now`, `RETURNING id, data_origin, (xmax = 0)` → `created`. Origem gravada ≠ `raw.data_origin` → `OriginMismatch` (antes de qualquer escrita no listing, via SELECT prévio).
- Categoria: `raw.category_hint` → `Category.slug`; se não existir, `fallback_category_slug`; nenhuma → mantém a atual.
- Produto: identificadores fortes → procura `ProductIdentifier` existentes; achou → usa o de menor `product_id` (conflito entre produtos só é logado, sem merge) e adiciona os ids faltantes com `ON CONFLICT DO NOTHING`; não achou → cria `Product(canonical_name=title, brand=None, category_id)` + ids dentro de savepoint; se a inserção do id colidir (corrida), desfaz o savepoint e usa o produto existente. Listing recebe `product_id`.
- Snapshot: sempre novo; `source = "mock"` se mock, senão `"api"`; `raw` = payload com `Decimal → str` (JSONB); cupom aplicado só se `raw.coupon_code` e `find_public_coupon` achar; `final_price`/`estimated_taxes` via `compute_final_price`.

- [x] **Step 1: testes de banco** (fixture `pricing` com `PricingConfig` default, marketplaces/categorias criados na transação): `test_first_run_creates_listing_seller_snapshot`; `test_second_run_updates_listing_and_appends_snapshot` (2 chamadas → 1 listing, 2 snapshots, `last_seen_at` e título atualizados, `created` True/False); `test_data_origin_propagates_to_all_rows` (mock e real); `test_origin_mismatch_raises_and_keeps_listing`; `test_category_from_hint_then_fallback`; `test_same_gtin_from_two_marketplaces_shares_product`; `test_no_strong_identifier_no_product`; `test_public_valid_coupon_sets_price_with_coupon_and_final`; `test_expired_or_private_coupon_ignored`; `test_international_listing_has_estimated_taxes`; `test_usd_converted_to_brl`; `test_unknown_currency_rejected`; `test_raw_payload_stored_without_float`. Parser: `test_aliexpress_marks_international`.
- [x] **Step 2:** `TEST_DATABASE_URL=… uv run pytest tests/db/test_normalize.py tests/connectors -q` → FAIL.
- [x] **Step 3:** implementar.
- [x] **Step 4:** PASS + suíte completa com banco + ruff.
- [x] **Step 5:** commit `feat(catalog): normalização e persistência de RawListing com histórico append-only`.

### Task 4: Serviço de discovery com CollectionRun, IntegrationError e isolamento

**Files:**
- Create: `migrations/versions/0004_collection_run_category.py`, `app/discovery/errors.py`, `app/discovery/service.py`
- Modify: `app/discovery/models.py` (`CollectionRun.category_id`)
- Test: `tests/db/test_discovery_service.py`

**Interfaces:**
- Consumes: `normalize_listing`, `NormalizationError` (Task 3); `require`, `Capability`, `UnsupportedCapability`, `ConnectorError`, `MarketplaceConnector`, `CategorySpec`.
- Produces (schema): `collection_run.category_id INTEGER NULL REFERENCES category(id) ON DELETE SET NULL`.
- Produces: `record_integration_error(session, *, marketplace_id: int, collection_run_id: int | None, exc: BaseException, operation: str, context: dict | None = None) -> IntegrationError` (ConnectorError → `operation`, `http_status`, `retryable` dele; outras → `retryable=False`; marca `exc.__zapofertas_recorded__ = True`).
- Produces: `make_error_hook(session_factory, marketplace_id, run_id) -> Callable[[ConnectorError], None]` (grava em sessão própria e commita; usado como `on_error` do `ResilientClient` na fase 7) e contextvar `current_error_hook` lida por `connector_error_hook(err)` (função estável para os conectores reais registrarem como `on_error`).
- Produces: `RunSummary(marketplace: str, category: str | None, kind: str, run_id: int | None, status: Literal["succeeded","partial","failed","skipped"], items_seen: int, items_new: int, error_count: int)`.
- Produces: `discover_category(session_factory: Callable[[], Session], connector: MarketplaceConnector, category: CategorySpec, *, pricing: PricingConfig, limit: int, now: Callable[[], datetime] = utcnow) -> RunSummary`.
- Produces: `active_categories(session) -> list[CategorySpec]` e `discover_all(session_factory, registry: Mapping[str, MarketplaceConnector], *, pricing, limit, categories: list[CategorySpec] | None = None, now=utcnow) -> list[RunSummary]`.

Regras: sem `DISCOVER_DEALS` nem `SEARCH` → `skipped`, sem run. Marketplace sem linha no banco → `failed`, run não criado, log `marketplace_not_seeded`. Run criado e commitado como `running` (kind `"discover"`, `category_id`, `data_origin` do conector); exceção em `discover()` → `IntegrationError` (se o hook ainda não gravou) + `failed`; cada item em savepoint, `NormalizationError`/`SQLAlchemyError` → `IntegrationError(operation="normalize")`; status final: 0 erros → `succeeded`; erros e ≥1 item gravado → `partial`; erros e nenhum gravado → `failed`. `finished_at`, `items_seen`, `items_new`, `error_count` sempre gravados (bloco `finally` em sessão nova se a anterior quebrou).

- [x] **Step 1: testes** (conectores stub em memória): `test_run_records_counts_and_succeeds`; `test_running_twice_does_not_duplicate_listings`; `test_failing_marketplace_does_not_affect_others` (stub que levanta `UpstreamError` + mock bom em `discover_all`); `test_unexpected_exception_marks_failed_with_error_row`; `test_bad_item_gives_partial`; `test_connector_without_discover_capability_is_skipped` (`NotImplementedConnector`); `test_error_hook_records_once` (hook grava, exceção relevantada não duplica); `test_migration_0004_adds_category_id`.
- [x] **Step 2:** rodar → FAIL. **Step 3:** implementar. **Step 4:** PASS + suíte + ruff; `alembic check` limpo contra o banco de teste.
- [x] **Step 5:** commit `feat(discovery): serviço de descoberta com CollectionRun, erros e isolamento`.

### Task 5: Watchlist

**Files:**
- Create: `app/discovery/watchlist.py`
- Test: `tests/db/test_watchlist.py`

**Interfaces:**
- Consumes: `normalize_listing`, `record_integration_error`, `RunSummary`.
- Produces: `due_watchlist(session, *, now: datetime) -> list[tuple[WatchlistItem, str]]` (itens ativos cujo último snapshot é mais antigo que `interval_minutes` ou inexistente; devolve com o código do marketplace) e `refresh_watchlist(session_factory, registry, *, pricing, now=utcnow) -> list[RunSummary]` — um run `kind="watchlist"` por marketplace com itens vencidos; sem `GET_ITEM` → `skipped`; `get_item → None` conta como visto, loga `watchlist_item_missing`, não grava snapshot nem desativa; erro por item → `IntegrationError` (`operation="get_item"`).

- [x] **Step 1: testes**: `test_due_respects_interval`; `test_refresh_appends_snapshot_for_due_items`; `test_not_due_item_untouched`; `test_missing_item_logged_not_deactivated`; `test_marketplace_without_get_item_skipped`.
- [x] **Step 2–4:** FAIL → implementar → PASS + ruff.
- [x] **Step 5:** commit `feat(discovery): re-consulta da watchlist por intervalo`.

### Task 6: Estatísticas de preço por listing

**Files:**
- Create: `app/pricing/stats.py`
- Test: `tests/db/test_price_stats.py`

**Interfaces:**
- Produces: `PriceStats(listing_id: int, snapshot_count: int, history_days: int, first_observed_at: datetime | None, last_observed_at: datetime | None, min_price: Decimal | None, median_30d: Decimal | None, median_90d: Decimal | None)` e `price_stats(session, listing_id: int, *, now: datetime, until: datetime | None = None) -> PriceStats`.
- Regras: preço comparável = `COALESCE(final_price, price)`; só snapshots `available = true`; `until` (exclusivo) permite à fase 4 comparar o snapshot atual contra o histórico anterior a ele; `history_days = (last − first).days`; medianas calculadas em Python com `Decimal` (`statistics.median`), quantizadas; `min_price` sobre todo o histórico retido.

- [x] **Step 1: testes**: `test_no_history_returns_empty_stats` (count 0, tudo None, days 0); `test_min_and_medians_with_history` (snapshots em −100, −60, −20, −10, −1 dias); `test_final_price_preferred_over_price`; `test_unavailable_snapshots_ignored`; `test_until_excludes_current_snapshot`; `test_median_even_count_is_mean_of_middle`.
- [x] **Step 2–4:** FAIL → implementar → PASS + ruff.
- [x] **Step 5:** commit `feat(pricing): estatísticas de histórico de preço por listing`.

### Task 7: Retenção

**Files:**
- Create: `app/pricing/retention.py`
- Test: `tests/db/test_retention.py`

**Interfaces:**
- Produces: `RetentionResult(raw_cleared: int, snapshots_deleted: int)` e `apply_retention(session, *, now: datetime) -> RetentionResult` (faz `flush`; o chamador commita).
- Regras (decididas): por `RetentionPolicy`: `raw = NULL` em snapshots do marketplace com `observed_at < now − raw_payload_days`; `DELETE` de snapshots com `observed_at < now − snapshot_days` **exceto** os referenciados por `deal` (FK sem cascade; são a auditoria do que foi curado/publicado — o `raw` deles é zerado normalmente). Marketplace sem política → nada é apagado. Agregação de longo prazo (design §7 "365 dias agregados") fica fora desta fase: o mínimo histórico passa a cobrir só a janela retida.

- [x] **Step 1: testes**: `test_raw_cleared_after_raw_days`; `test_old_snapshots_deleted_recent_kept`; `test_snapshot_referenced_by_deal_preserved`; `test_policy_is_per_marketplace` (Amazon 1 dia, Shopee 365); `test_marketplace_without_policy_untouched`.
- [x] **Step 2–4:** FAIL → implementar → PASS + ruff.
- [x] **Step 5:** commit `feat(pricing): retenção de payload bruto e snapshots por marketplace`.

### Task 8: Lock Redis, tasks Celery e agenda do Beat

**Files:**
- Create: `app/core/locks.py`, `app/tasks/__init__.py`, `app/tasks/discovery.py`, `app/tasks/maintenance.py`
- Modify: `app/worker.py`
- Test: `tests/core/test_locks.py`, `tests/tasks/__init__.py`, `tests/tasks/test_tasks.py`

**Interfaces:**
- Produces: `redis_lock(redis: Redis, key: str, ttl_s: int) -> ContextManager[bool]` (`SET key token NX EX ttl`; libera com Lua compare-and-delete só se o token for o seu); chaves `lock:discover:{marketplace}:{slug}` e `lock:watchlist:{marketplace}`, `lock:retention`.
- Produces (tasks, nomes estáveis): `discovery.dispatch` (fan-out: um `discovery.category` por marketplace com capacidade × categoria ativa), `discovery.category(marketplace: str, category_slug: str) -> dict` (lock → `discover_category`; lock ocupado → `{"status": "locked"}`), `discovery.watchlist() -> list[dict]`, `maintenance.retention() -> dict`. Dependências via `app/tasks/__init__.py`: `deps()` cacheado devolvendo `TaskDeps(session_factory, registry, redis, pricing, settings)`; testes substituem com `monkeypatch`.
- Produces: `build_beat_schedule(settings: Settings) -> dict` em `app/worker.py` (dispatch a cada `discovery_interval_minutes`, watchlist a cada `watchlist_interval_minutes`, retenção `crontab(hour=retention_hour_utc, minute=0)`); `celery_app.conf.beat_schedule = build_beat_schedule(_settings)`; `include=["app.tasks.discovery", "app.tasks.maintenance"]`.

- [x] **Step 1: testes** (fakeredis): `test_lock_is_exclusive_and_released`; `test_lock_not_released_by_other_owner` (expira e outro dono pega; o primeiro não apaga a chave do segundo); `test_category_task_skips_when_locked`; `test_category_task_calls_service` (deps falsas registram a chamada); `test_dispatch_fans_out_per_marketplace_and_category` (`delay` substituído); `test_beat_schedule_uses_settings` (30 min / 120 min / crontab hora 4; override por env muda).
- [x] **Step 2–4:** FAIL → implementar → PASS + ruff.
- [x] **Step 5:** commit `feat(tasks): tasks Celery finas com lock Redis e agenda do Beat`.

### Task 9: CLI `--once`, documentação e prova ponta a ponta

**Files:**
- Create: `app/discovery/run.py`, `docs/ARCHITECTURE.md`, `tests/db/test_cli_run.py`
- Modify: `docs/SETUP.md`, `README.md`

**Interfaces:**
- Produces: `main(argv: list[str] | None = None, *, session_factory=None, registry=None) -> int` — `python -m app.discovery.run --once [--marketplace CODE] [--category SLUG] [--limit N]`; sem `--once` → erro de uso (exit 2; agenda contínua é o Beat). Sem lock (execução local). Imprime uma linha por run com itens ou erro, e um total (`runs`, `listings` e `snapshots` no banco). Exit 0 se nenhum run `failed`, senão 1.

- [x] **Step 1: teste** `test_cli_once_writes_listings_and_snapshots` (registry mock real, categorias seed do YAML na transação; 2 execuções → listings iguais, snapshots dobram; saída contém `shopee` e `TOTAL`); `test_cli_requires_once`.
- [x] **Step 2–4:** FAIL → implementar → PASS.
- [x] **Step 5:** docs: SETUP (novas variáveis, CLI, agenda, retenção), README (estado fase 3), ARCHITECTURE (fluxo da fase 3 e decisões). Rodar contra o compose: `alembic upgrade head`, seed, `--once` duas vezes; colar a saída nos Desvios.
- [x] **Step 6:** suíte completa com e sem banco + ruff; commit `feat(discovery): CLI de descoberta síncrona e documentação da fase 3`.

---

## Self-review

- Cobertura do escopo: normalização/upsert (T3), produto por id forte (T2/T3), categoria (T3), snapshot + final_price + impostos em config (T1/T3), data_origin (T3/T4), discovery + capabilities + CollectionRun + IntegrationError + isolamento (T4), watchlist (T5), estatísticas (T6), retenção (T7), tasks + lock + beat (T8), CLI (T9), testes pedidos (upsert 2× T3/T4, isolamento T4, internacional T1/T3, stats T6, lock T8).
- Tipos: `PricingConfig` (T1) consumido em T3/T4/T5/T8; `RunSummary` (T4) reutilizado em T5/T8/T9; `normalize_listing` com mesma assinatura em T4/T5.
- Review Focus: cada item tem teste na task dona (T2, T3, T4, T6).

## Desvios do plano

Registrados durante a execução (2026-11-28). Cada item: o que mudou / decidi — por quê — custo se errado.

- **Task 1:** `retention_hour_utc` default `4` (design só diz "diária") — madrugada no Brasil (01:00 BRT), fora do horário de publicação. Custo: nenhum, é env.
- **Task 1:** `USD_BRL` default `5.50` — placeholder estático pedido pelo escopo (sem cotação online). Custo se errado: faixa de US$ 50 e conversões deslocadas ~proporcionalmente; ajustar por env.
- **Task 1:** ICMS calculado "por dentro" (`(valor + II) × icms / (1 − icms)`), como na cobrança real do Remessa Conforme, em vez de alíquota simples sobre o valor. Custo se errado: imposto estimado ~22% maior que o "por fora".
- **Task 1:** dedução do II acima de US$ 50 default US$ `20` (RESEARCH registra divergência 20 vs 30) — configurável via `TAX_II_DEDUCTION_USD`.
- **Task 2/3:** as fixtures Amazon/ML tinham EANs fictícios com dígito verificador inválido (`78900000000NN`), que a validação GS1 descartaria — o matching entre marketplaces nunca seria exercitado pelo pipeline mock. Regravei os valores como `7890000000NN` + dígito verificador válido, nos dois marketplaces de forma consistente (nenhum teste referenciava os valores antigos). Resultado no banco: 16 produtos compartilhados entre Amazon e ML.
- **Task 3:** `RawListing` ganhou `shipping_cost: Decimal | None = None` (≥ 0, float recusado) e `international: bool = False` — o contrato da fase 2 não tinha como expressar frete nem compra internacional. Defaults mantêm os parsers existentes. O mock do AliExpress marca `international=True` (hipótese: hotproduct é cross-border); ver "Hipóteses em aberto" em `docs/ARCHITECTURE.md` — se o preço da API já incluir tributos, o conector real deve marcar `False`.
- **Task 3:** `created` do `NormalizeResult` vem de um SELECT prévio (o mesmo usado para a checagem de origem) em vez de `RETURNING (xmax = 0)` — um SELECT a menos não compensava depender de coluna de sistema. Sob corrida o pior caso é `items_new` contado 2× para o mesmo listing novo; o upsert continua correto.
- **Task 3:** seller com `data_origin` diferente do item → listing gravado sem `seller_id` (log `seller_origin_mismatch`) em vez de falhar o item; seller não tem trigger de origem e o listing continua consistente.
- **Task 3:** MPN só conta como identificador forte com marca, e o `RawListing` não tem campo de marca: aceito via argumento `brand` ou chave `brand` em `identifiers`. Nenhum mock traz MPN hoje; `Product.brand` fica `NULL`.
- **Task 3:** ids fracos (`shopee_item`, `ae_product`, `mlb_catalog`, `sku`) não viram `ProductIdentifier` (são ids do anúncio, não do produto); `mlb_catalog` poderia agrupar listings do ML no futuro.
- **Task 3:** payload bruto vai para `raw` JSONB com `Decimal` como string (o JSON vem com `parse_float=Decimal`; float violaria a restrição global e o serializer default não aceita Decimal).
- **Task 3:** cupons só são aplicados se já existirem em `coupon` (públicos e vigentes); a descoberta não cria cupons a partir do payload (o mock do AliExpress traz `code_value` textual como "R$ 30", sem schema verificado). Consequência: no pipeline mock, `price_with_coupon` fica sempre `NULL`.
- **Task 4:** `discover_category` recebe `now` como *callable* (`Clock`), não `datetime`, porque o run tem início e fim em instantes diferentes; o normalizador continua recebendo `datetime`.
- **Task 4:** `marketplace.enabled` (seed cria `false`, "estado operacional") **não** é consultado pela descoberta: quem decide quais conectores rodam é o registry (feature flags de env). Senão o CLI `--once` após o seed não faria nada. Custo: dois "interruptores" com nomes parecidos; o significado de `enabled` fica para as fases de publicação/admin.
- **Task 4:** item cujo `marketplace`/`data_origin` difere do conector que o devolveu é rejeitado (`ItemMismatch`, subclasse de `NormalizationError`) antes de normalizar — defesa extra além do trigger.
- **Task 4:** um `CollectionRun` é criado mesmo para categorias sem itens (status `succeeded`, 0 vistos): 4 marketplaces × 19 categorias = 76 runs por ciclo, ~3.650/dia com a agenda default. A retenção não limpa `collection_run`. Custo: crescimento de tabela pequena; tratar na fase 8 (ou não criar runs vazios) se incomodar.
- **Task 4:** o `ErrorRecorder` (hook) grava em sessão própria e marca a exceção (`_zapofertas_recorded`) para o serviço não gravá-la de novo quando ela sobe; `error_count` soma hook + erros de item + exceção não gravada.
- **Task 5:** `due_watchlist` devolve `(WatchlistItem, código do marketplace)`, como planejado; `get_item → None` não desativa o item (pode ser transitório). Itens nunca observados (sem snapshot) vencem imediatamente.
- **Task 6:** `history_days = (último − primeiro snapshot).days` (span coberto), não `agora − primeiro` — um único snapshot antigo não deve parecer histórico longo para a confiança da fase 4. Snapshots `available=false` não entram em nenhuma estatística.
- **Task 7:** snapshots referenciados por `deal` nunca são apagados (FK sem cascade; auditoria do que foi curado/publicado), mas o `raw` deles é zerado. Para a Amazon (política hipotética de 1 dia) isso significa reter o preço de deals além de 1 dia — revisar ao ler os termos. Sem agregação de longo prazo ("365 dias agregados" do design §7): o mínimo histórico cobre só a janela retida.
- **Task 8:** `build_beat_schedule` foi para `app/tasks/schedule.py` (não `app/worker.py`), e as tasks usam `shared_task` — assim agenda e tasks são importáveis/testáveis sem `Settings` válidos no import; `app.worker` só registra (`include` + `beat_schedule`).
- **Task 8:** lock da watchlist é global (`lock:watchlist`), não por marketplace: `refresh_watchlist` processa todos os marketplaces numa chamada e já isola falhas por marketplace internamente. Retenção usa `lock:retention` (TTL 1 h).
- **Task 8:** entradas do Beat e as tasks `discovery.category` enfileiradas pelo dispatch têm `expires` = intervalo da agenda, para não acumular fila se o worker ficar parado.
- **Task 8:** verificado com worker real (`celery worker --pool solo` contra o compose): `discovery.category`, `discovery.watchlist` e `maintenance.retention` executaram com sucesso.
- **Task 9:** o CLI aceita também `--log-level` (default `WARNING`, para a saída tabular não se misturar aos logs JSON) e devolve exit 2 para categoria/marketplace inexistente (erro de uso do argparse).

### Revisão final (auto-revisão, sem subagente — instrução do pedido)

- **Corrigido:** upsert de listing sobrescrevia `seller_id` com `NULL` quando uma observação posterior vinha sem vendedor — agora `COALESCE` com o atual. Teste `test_update_without_seller_keeps_existing_seller` RED→GREEN, suíte 332/332.
- ~~**Minor (adiado):** se o `commit` do lote falhar depois dos itens processados, `items_seen/items_new` do run ficam contando itens desfeitos.~~ Resolvido pelo commit por item (ver "Correções pós-revisão", item 1).
- **Minor (adiado):** `due_watchlist` agrega `max(observed_at)` sobre toda a `price_snapshot`; trocar por `LATERAL ... LIMIT 1` usando o índice `(listing_id, observed_at DESC)` quando o volume crescer.
- **Minor (adiado):** `collection_run` cresce ~3.650 linhas/dia (runs vazios) e não tem retenção.

### Correções pós-revisão

Achados da revisão independente da fase 3 (2026-11-28), corrigidos com TDD; numeração da revisão.

1. **Deadlock entre lotes concorrentes** (amazon:placas × mercadolivre:placas com GTINs comuns; mesmo listing em 2 categorias em ordem inversa). Reproduzido em `tests/db/test_concurrency.py` com 2 threads e conexões próprias (commits reais, limpeza com `TRUNCATE`): antes, um lote terminava `partial` com 20 `DeadlockDetected` e `items_new` somava 41 para 40 listings. Correção em `persist_items`: uma transação por item (`commit` por item), `SET LOCAL lock_timeout = '5s'`, até 3 tentativas com backoff 50/100 ms para SQLSTATE `40P01`/`40001`/`55P03`; esgotado → `IntegrationError` com `context.attempts`. Contadores só somam o commitado, e `created` passou a vir de `RETURNING (xmax = 0)` (o SELECT prévio contava em dobro sob corrida). Commit `e43e017`.
2. **Cupom que zera o preço → `final_price` 0.01 silencioso.** `apply_coupon` devolve `None` e loga `coupon_invalid` se o desconto zeraria o preço, se `discount_value < 0` ou `discount_pct` fora de 0..100. Migration **0005**: CHECKs `ck_coupon_discount_pct_range` (0..100), `ck_coupon_discount_value_non_negative`, `ck_coupon_min_order_non_negative`.
3. **Faixa de US$ 50 com câmbio quebrado.** Com `USD_BRL=5.4321`, US$ 50,00 → R$ 271,61 → US$ 50,0009 (taxado). Agora o normalizador propaga `customs_value_usd` (preço + frete em USD) quando a moeda de origem é USD e não há cupom; nos demais casos a conversão BRL→USD é arredondada a centavos antes de comparar.
4. **Não corrigido aqui — requisito da fase 4:** frete desconhecido (`shipping_cost IS NULL`) não entra no `final_price`; em item internacional o imposto também é calculado sem o frete, subestimando o preço final. A fase 4 deve tratar isso como gate de rejeição ou redutor de confiança.
5. **Lock:** `WATCHLIST_LOCK_TTL_S` (default 3600, mín. 120; `DISCOVERY_LOCK_TTL_S` também passou a mín. 120); `soft_time_limit = TTL − 60 s` e `time_limit = TTL − 30 s` para `discovery.category`, `discovery.watchlist` e `maintenance.retention` (TTL fixo de 1 h) via `task_annotations` (`build_task_annotations` em `app/tasks/schedule.py`); falha do `redis.eval` na liberação é logada (`lock_release_failed`) sem mascarar o resultado nem a exceção do bloco (o TTL libera o lock).
6. **Não corrigido aqui — fase 8:** `collection_run` fica preso em `running` se o worker morrer (kill/OOM); falta um reaper.
7. **Não corrigido — débito registrado:** a retenção roda numa transação única; um `deal` concorrente referenciando um snapshot em remoção faria a retenção inteira falhar por FK (sem perda de dados; reexecuta no dia seguinte). Suspeita não reproduzida.
8. **Índice em `collection_run.category_id`** (`ix_collection_run_category_id`, na 0005; modelo com `index=True`, `alembic check` limpo).
9. **CLI:** exit 1 também quando algum run fica `partial` (antes só `failed`); o `TOTAL` mostra `parciais=`. Documentado no docstring e em `docs/SETUP.md`.
10. **Testes fracos:** o teste da task de retenção verifica que a sessão usada foi commitada depois da retenção (com o `commit` removido ele falha — checado por mutação); downgrade/upgrade da 0004 (`test_migration_0004_downgrade_and_upgrade`) e da 0005 (`test_0005_and_0004_downgrade_and_upgrade`).
11. **`ErrorRecorder.__call__`:** falha ao gravar é logada (`integration_error_not_recorded`) e nunca propaga ao conector; o hook só conta erros gravados e deixa a exceção sem a marca de gravada, para o serviço registrá-la/contá-la quando ela subir (sem contagem dupla).

Observação de processo: no item 1 o RED foi o teste de concorrência real; os testes unitários de retry (erro transitório repetido 2× e depois sucesso; esgotado após 3; não transitório sem retry) foram escritos junto com a correção.

### Saída do CLI contra o Postgres do compose (após `alembic upgrade head` + seed)

Primeira execução: 12 linhas `succeeded` (3 categorias com fixture × 4 marketplaces, 5–6 itens cada) e
`TOTAL runs=76 (vazios=64 pulados=0 falhos=0) vistos=64 novos=64 erros=0 | banco: listings=64 snapshots=64 produtos=16`.
Segunda execução: `novos=0` em todas as linhas e `banco: listings=64 snapshots=128 produtos=16`.
