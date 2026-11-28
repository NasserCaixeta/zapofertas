# Arquitetura implementada

Documento vivo: descreve o que **existe no código**. A visão completa (fases futuras) está no
design aprovado, `docs/superpowers/specs/2026-11-27-zapofertas-design.md`.

Monólito modular Python, síncrono (SQLAlchemy 2.0 + psycopg 3, `httpx.Client`): Celery é
síncrono e o volume é baixo. Postgres guarda tudo; Redis é broker do Celery, rate limit,
circuit breaker e locks.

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
