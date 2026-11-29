# Arquitetura implementada

Documento vivo: descreve o que **existe no código**. A visão completa (fases futuras) está no
design aprovado, `docs/superpowers/specs/2026-11-27-zapofertas-design.md`.

Monólito modular Python, síncrono (SQLAlchemy 2.0 + psycopg 3, `httpx.Client`): Celery é
síncrono e o volume é baixo. Postgres guarda tudo; Redis é broker do Celery, rate limit,
circuit breaker e locks.

## Fases 6–9 — integrações e operação

- Os publishers usam Telegram Bot API e WAHA GOWS quando configurados e com
  `DRY_RUN=false`. O modo de teste marca mensagens com `[TESTE]`. Os dois
  adaptadores verificam o destino permitido, o HEAD do link, e consultam o
  kill switch imediatamente antes da chamada de envio. O limite global é
  reservado no banco sob lock consultivo.
- Os conectores Shopee e AliExpress substituem os mocks quando habilitados.
  Ambos assinam suas consultas e usam o cliente resiliente. Sem confirmação
  de estoque, guardam a oferta como indisponível para publicação. A CLI de
  validação testa a resposta da API antes da primeira coleta.
- O Compose de produção isola PostgreSQL e Redis, com AOF para Redis. O deploy
  inclui backup, restauração isolada, recuperação de coletas abandonadas e CI.
- `SHADOW_MODE=true` permite coleta e curadoria com a publicação de ofertas
  bloqueada. O relatório compara dias UTC completos e usa a decisão original
  armazenada no score, mesmo quando o estado da oferta muda depois.

Detalhes em [publicação](PUBLICACAO.md), [marketplaces](MARKETPLACES.md),
[deploy](RUNBOOK.md) e [shadow](SHADOW.md).

## Fase 5 — publicação simulada

```mermaid
flowchart LR
  DEAL[(Deal aprovado)] --> ENQUEUE[Outbox e link de afiliado]
  ENQUEUE --> PENDING[(Publicação pendente)]
  PENDING --> CLAIM[Reserva por canal]
  CLAIM --> VALIDATE[Revalidação e renderização]
  VALIDATE --> SEND[DryRunPublisher]
  SEND --> SENT[(Publicação, mensagem e resultado)]
  CLAIM --> REAPER[Recupera reserva abandonada]
  REAPER --> UNKNOWN[(Envio incerto)]
```

- `app/publishing/outbox.py` seleciona deals recentes na ordem do score, exige canal
  autorizado e respeita deduplicação, janela por produto e limite diário. A chave única
  é derivada de canal, anúncio, faixa de preço e cupom e permanece reservada
  depois de uma falha terminal. As transações de enqueue usam um lock consultivo
  do Postgres para serializar as decisões de limite entre processos.
- `app/affiliate/engine.py` gera ou reaproveita um link por deal e canal. A allowlist
  vem de `config/publishing.yaml`, que também define as regras e os templates.
- `app/publishing/dispatcher.py` persiste a reserva antes do envio, revalida o snapshot,
  disponibilidade, cupom, canal e link e guarda a mensagem enviada. Uma falha com certeza
  de entrega zero pode ser repetida com backoff. Um resultado incerto vira `unknown` e
  fica fora dos retries automáticos. O reaper aplica essa regra a reservas abandonadas.
- `app/publishing/killswitch.py` combina a flag de configuração e a flag imediata do Redis.
  Falha no Redis bloqueia a publicação. O dispatcher consulta a flag novamente antes da entrega.
- `app/publishing/publishers.py` seleciona `DryRunPublisher` para `DRY_RUN=true` ou
  canal `dry_run`. Um destino real precisa de credenciais e configuração. Deals mock só entram
  no canal `dry_run`, com guarda no código e no banco. Para ensaio de ofertas
  reais, use um canal separado do destino que será ativado: uma simulação grava
  `sent` e consome a chave de idempotência do canal selecionado.
- A migration `0007` grava o cupom aplicado e as condições no snapshot, além de
  guardar mensagem, origem simulada da entrega, tentativas e dados de deduplicação na publicação.

## Fase 4 — curadoria determinística (gates + Deal Score + confiança)

```mermaid
flowchart LR
  PERSIST[persist_items<br/>commit do item] -->|snapshot_id| EVAL[curation.service<br/>evaluate_snapshot]
  EVAL --> FACTS[load_facts<br/>snapshot · listing · categoria · vendedor<br/>price_stats until=observed_at · pares do produto · cupom]
  FACTS --> GATES[gates.check_gates]
  FACTS --> SCORE[score.score_components<br/>total_score]
  FACTS --> CONF[confidence.compute_confidence]
  GATES & SCORE & CONF --> DEC[decision.decide]
  DEC --> DEAL[(deal + deal_score)]
  DEAL --> VIEWS[(views deal_decision_daily ·<br/>deal_reason_daily)]
  VIEWS --> REPORT[python -m app.curation.report]
  YAML[config/scoring.yaml<br/>+ category.config] --> EVAL
```

| Módulo | Responsabilidade |
|---|---|
| `app/curation/config.py` | Carrega e valida `config/scoring.yaml` (Pydantic, sem float, soma de pesos 100); `for_category` mescla defaults < `categories[slug]` do YAML < `category.config["scoring"]` do banco. Piso de sanidade e lista de acessórios vêm de `category.config`. |
| `app/curation/reasons.py` | `Reason` (StrEnum): códigos estáveis de gate e de decisão gravados em `deal.rejection_reasons`. |
| `app/curation/facts.py` | `SnapshotFacts`: entrada pura das regras. |
| `app/curation/gates.py` | Hard gates; devolve todos os violados, em ordem estável. |
| `app/curation/score.py` | Sete componentes 0..1 e total inteiro 0..100. |
| `app/curation/confidence.py` | Confiança 0..1, separada do score. |
| `app/curation/decision.py` | `approved` / `review` / `rejected` + motivos. |
| `app/curation/service.py` | `load_facts`, `evaluate_snapshot` (upsert idempotente de `deal`/`deal_score`), `CurationContext`. |
| `app/curation/report.py` | CLI do relatório de decisões (calibração da fase 9). |

**Integração (decidida): inline.** `persist_items` avalia cada snapshot logo depois do commit
da normalização, numa transação própria. Uma falha de curadoria é logada (`curation_failed`) e
contada em `RunSummary.curation_errors`: o snapshot fica gravado e o status do run não muda. Sem
fila nova, sem estado intermediário entre tasks. O snapshot que ficou sem deal pode ser achado por SQL
(`price_snapshot` sem `deal`); não há backfill automático.

**Hard gates** (todos acumulados): `unavailable`; `stale_price` (> 60 min); `mock_in_production`;
`out_of_scope_category` (sem categoria ou categoria inativa); `accessory` (termo inteiro, sem acento,
com plural pt-BR -s/-es/-ões: "Capas" e "Películas" casam, "capacidade" não); `below_sane_price` (preço do item com cupom, **sem** frete/impostos,
abaixo de `min_sane_price`); `low_seller_reputation` (reputação conhecida < 60/100, exceto loja
oficial); `coupon_expired` (nenhum cupom público vigente reproduz `price_with_coupon`);
`shipping_unknown_international`.
**Frete desconhecido** (achado 4 da fase 3): internacional → gate (o imposto foi estimado sem o
frete); doméstico → não rejeita; reduz a completude da confiança (−0.10) e o componente de frete (0.3).

**Bloqueios de aprovação** (nunca rejeitam sozinhos; um deal que seria `approved` vai para
`review`): `suspicious_discount` (desconto > `max_auto_discount_pct` = 60% sobre a menor mediana
própria, override por categoria, ou preço < 40% da mediana dos pares — perfil de preço errado);
`above_peer_median` (há outros listings do produto e este está acima da mediana deles);
`unknown_seller` (sem vendedor); `missing_sane_price` (categoria sem `min_sane_price` próprio).
`min_sane_price` precisa ser > 0 e `accessory_blocklist` uma lista de strings (seed e avaliação).

**Score** = `floor(Σ peso × componente)`, componentes `Decimal` com 4 casas, `p` = preço final:

| Componente | Peso | Cálculo |
|---|---|---|
| `discount_vs_median` | 30 | `clamp((ref − p)/ref / 0.30)`, `ref` = **menor** das medianas 30/90d anteriores; o "De/Por" entra só como `0.25 × clamp(desc/0.30)` (máx. 25% do componente) |
| `historical_low` | 20 | 1 se `p ≤ mínimo`; linear até 0 em +15% |
| `cross_listing` | 15 | `(pares mais caros + ½ iguais) / pares` (último snapshot de cada outro listing do mesmo produto e origem, 48 h); sem produto/pares → 0.5 |
| `seller` | 10 | oficial 1; reputação/100; conhecido sem reputação 0.5; desconhecido 0.3 |
| `rating` | 10 | Bayesiano `(50·prior + n·r)/(50 + n)` normalizado de [3.5, 5]; `n` = `rating_count` ou 10% das vendas; prior por categoria |
| `category_relevance` | 10 | config por categoria (default 0.7) |
| `shipping` | 5 | grátis 1; `1 − (frete/p)/0.10`; desconhecido 0.3 |

**Confiança** = `floor₂((0.40·dias/14 + 0.20·snapshots/10 + 0.05·frescor + 0.20·completude +
0.15·match de produto) × fator da fonte)`. Fonte: api 1.0, manual 0.85, mock 0.5 (em `local`/`test`
o mock vale como api). Sem histórico o máximo é 0.40; sem **dias** de histórico (muitos snapshots
em poucas horas) é 0.60. Na avaliação inline o frescor é sempre 1 (avalia-se no instante da
observação), por isso pesa só 0.05; ele importa em reavaliações posteriores.

**Decisão:** gate → `rejected`; `score ≥ 80 ∧ confiança ≥ 0.70 ∧ ≥ 3 snapshots anteriores ∧
≥ 7 dias de histórico ∧ nenhum bloqueio` → `approved`; senão, `score ≥ 60 ∨ confiança < 0.70` →
`review`; senão `rejected` (`low_score`). `rejection_reasons` guarda "por que não foi aprovado"
também em `review` (bloqueios, `low_confidence`, `insufficient_history`,
`insufficient_history_days`, `score_below_auto`) e ganha `superseded` quando o deal expira por
superação. No MVP `review` não publica.

**Determinismo e idempotência:** medianas, mínimo e pares são relativos a `snapshot.observed_at`
(o snapshot avaliado nunca entra no próprio histórico); só frescor e `stale_price` dependem do
`now`. `deal` é criado como `candidate` (`ON CONFLICT (snapshot_id) DO NOTHING`), travado com
`FOR UPDATE` e atualizado; `published`/`expired` nunca são reavaliados. `deal_score.components`
guarda `score`, `confidence`, `confidence_source_factor` e `inputs` (medianas, mínimo, pares...);
`weights` guarda os pesos efetivos da categoria. Cada deal grava `scoring_version` e `evaluated_at`.

**Métricas SQL** (migration 0006): `deal_decision_daily(day, marketplace, data_origin, status,
scoring_version, deals, avg_score, avg_confidence)` e `deal_reason_daily(day, marketplace,
data_origin, status, reason, deals)`, por dia UTC de `evaluated_at`.

### Interfaces para a fase 5

```python
# app/curation/service.py
evaluate_snapshot(session, snapshot_id: int, *, config: ScoringConfig, now: datetime,
                  app_env: str) -> DealDecision          # flush, sem commit
# DealDecision(deal_id, snapshot_id, status, score, confidence, reasons: tuple[str, ...],
#              scoring_version, reevaluated: bool)
load_facts(session, snapshot_id, *, config, now) -> tuple[SnapshotFacts, CategoryRules]
CurationContext(config: ScoringConfig, app_env: str)

# app/curation/config.py
load_scoring_config(path: Path | str | None = None) -> ScoringConfig   # ScoringConfigError
ScoringConfig.for_category(slug, category_config) -> CategoryRules

# app/discovery: kw opcional curation: CurationContext | None em persist_items,
# discover_category, discover_all, refresh_watchlist; RunSummary.decisions / .curation_errors
```

**Contrato com a fase 5 (superação):** avaliações do mesmo listing são serializadas por
`SELECT … FOR UPDATE` na linha do `listing`. Ao avaliar um snapshot, os deals não terminais
(`candidate`/`review`/`approved`) de snapshots **anteriores** do mesmo listing passam a `expired`
com o motivo `superseded` (na mesma transação); se já existe deal de um snapshot **posterior**, o
deal avaliado nasce `expired`/`superseded`. Deals `rejected`, `published` e `expired` não são
tocados. Resultado: no máximo um deal "vivo" por listing, o do último snapshot avaliado.

A fila recebe deals `approved` sob lock. O dispatcher revalida o snapshot e aceita
`published` em canais adicionais já reservados. A curadoria nunca reabre os estados
`published` e `expired`.

## Fase 3 — descoberta, normalização e histórico de preços

```mermaid
flowchart LR
  BEAT[Celery Beat] -->|30 min| DISP[discovery.dispatch]
  DISP -->|1 por marketplace × categoria| CAT[discovery.category<br/>lock Redis]
  BEAT -->|2 h| WL[discovery.watchlist<br/>lock Redis]
  BEAT -->|diária| RET[maintenance.retention]
  CLI[python -m app.discovery.run --once] --> SVC
  CAT --> SVC[discovery.service<br/>discover_category]
  WL --> WLS[discovery.watchlist<br/>refresh_watchlist]
  SVC -->|connector.discover| CONN[(conectores<br/>registry)]
  WLS -->|connector.get_item| CONN
  SVC --> NORM[catalog.normalize<br/>normalize_listing]
  WLS --> NORM
  NORM --> DB[(seller · listing · product ·<br/>product_identifier · price_snapshot)]
  SVC --> RUN[(collection_run ·<br/>integration_error)]
  RET --> DB
  DB --> STATS[pricing.stats<br/>price_stats → fase 4]
```

### Camadas

| Pacote | Responsabilidade |
|---|---|
| `app/tasks/` | Tasks Celery finas (`shared_task`): montam `TaskDeps` (sessão, registry, Redis, `PricingConfig`), pegam o lock e chamam o serviço. Agenda em `schedule.py`. |
| `app/discovery/service.py` | Um `CollectionRun` por (marketplace, categoria): status `running → succeeded/partial/failed`, contadores, isolamento total de exceções. |
| `app/discovery/watchlist.py` | Itens vencidos (`último snapshot + interval_minutes ≤ agora`) → `get_item` → normalização; um run `watchlist` por marketplace. |
| `app/discovery/errors.py` | `IntegrationError` a partir de `ConnectorError`/exceções; `connector_error_hook` é o `on_error` estável para conectores reais. |
| `app/catalog/normalize.py` | `RawListing` → upsert de seller e listing (`ON CONFLICT`), categoria por slug, produto por identificador forte, snapshot append-only com preço final. |
| `app/catalog/identifiers.py` | GTIN (EAN-8/UPC/EAN-13/GTIN-14 → 14 dígitos com dígito verificador), ASIN, MPN só com marca. |
| `app/pricing/final_price.py` | Preço final = cupom ou preço + frete + impostos de importação (II por faixa Remessa Conforme, ICMS por dentro), parâmetros em `Settings`. |
| `app/pricing/coupons.py` | Cupom público vigente do marketplace/listing aplicado ao preço. |
| `app/pricing/stats.py` | Mínimo histórico, medianas 30/90 dias, nº de snapshots, dias de histórico. |
| `app/pricing/retention.py` | Limpeza de `raw` e de snapshots por `retention_policy`, preservando snapshots com `deal`. |

### Garantias

- **Idempotência:** listing é único por `(marketplace_id, external_id)`; reprocessar atualiza
  título/imagem/URL/vendedor/`last_seen_at` e acrescenta um snapshot (histórico append-only).
- **Isolamento:** cada item é uma transação curta (commit por item); item ruim → `partial`;
  conector que levanta → `failed`; os demais marketplaces/categorias seguem. Contadores do
  run refletem só o que foi commitado.
- **Concorrência:** lock Redis `SET NX EX` com liberação só pelo dono (Lua) e `time_limit` da
  task abaixo do TTL; upserts e identificadores de produto com `ON CONFLICT`; `lock_timeout`
  de 5 s e até 3 tentativas por item para deadlock/serialização/lock timeout — lotes
  paralelos que compartilham GTINs ou listings completam sem erro (teste com 2 conexões).
- **Origem mock × real:** seller, listing, snapshot e run herdam `data_origin` do conector; a
  origem de um listing nunca muda (item divergente é rejeitado com `OriginMismatch`), coerente
  com o trigger `price_snapshot_origin_guard`.
- **Dinheiro:** `Decimal` ponta a ponta; USD convertido para BRL pelo câmbio configurado; outra
  moeda é rejeitada; payload bruto guardado em JSONB com decimais como string.

### Interfaces para as próximas fases

```python
# app/pricing/stats.py
price_stats(session, listing_id: int, *, now: datetime, until: datetime | None = None) -> PriceStats
# PriceStats(listing_id, snapshot_count, history_days, first_observed_at, last_observed_at,
#            min_price, median_30d, median_90d)   — Decimal | None

# app/discovery/service.py
discover_category(session_factory, connector, category: CategorySpec, *, pricing: PricingConfig,
                  limit: int, now=utcnow) -> RunSummary
discover_all(session_factory, registry, *, pricing, limit, categories=None, now=utcnow) -> list[RunSummary]

# app/catalog/normalize.py
normalize_listing(session, raw: RawListing, *, marketplace_id: int, pricing: PricingConfig,
                  now: datetime, collection_run_id: int | None = None,
                  fallback_category_slug: str | None = None) -> NormalizeResult

# app/pricing/final_price.py
compute_final_price(*, price, price_with_coupon, shipping_cost, international, cfg) -> PriceBreakdown

# app/discovery/errors.py — on_error do ResilientClient nos conectores reais (fase 7)
connector_error_hook(err: ConnectorError) -> None
```

### Hipóteses em aberto

- Se o preço da API do AliExpress já incluir tributos (❓ em `docs/RESEARCH.md`), o conector
  real deve marcar `international=False`; hoje o mock marca todos os itens como internacionais,
  e acima de US$ 50 o preço final quase dobra (II 60% − US$ 20 + ICMS por dentro).
- Frete: nenhum mock informa; `shipping_cost` desconhecido não entra no preço final.
- Cupons: só os cadastrados em `coupon` (públicos e vigentes) são aplicados; a descoberta ainda
  não cria cupons a partir do payload. Cupom que zeraria o preço não é aplicado
  (`coupon_invalid`); CHECKs no banco (migration 0005) impedem valores fora de faixa.
