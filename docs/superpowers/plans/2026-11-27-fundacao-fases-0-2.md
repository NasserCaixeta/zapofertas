# Fundação (Fases 0–2) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Esqueleto executável do ZapOfertas — config validada, health check, schema completo com migrations, seeds configuráveis, contrato de conectores, cliente HTTP resiliente e mocks dos 4 marketplaces — tudo rodando sem credenciais.

**Architecture:** Monólito modular em `app/`. Stack **síncrona** (SQLAlchemy 2.0 sync + psycopg 3, `httpx.Client`): Celery é síncrono e o volume é baixo, então async só traria `asyncio.run` espalhado. Isso substitui o `async def` do esboço de contrato no design §6 — mesma interface, sem `async`.

**Tech Stack:** Python 3.12, uv, FastAPI, Pydantic v2 + pydantic-settings, SQLAlchemy 2.0, Alembic, psycopg 3, PostgreSQL 16, Redis 7, Celery 5, HTTPX, tenacity, structlog, pytest, respx, fakeredis, ruff, Docker Compose.

**Spec:** `docs/superpowers/specs/2026-11-27-zapofertas-design.md` (seções 6, 7, 10, 12 fases 0–2). Base factual: `docs/RESEARCH.md`.

## Global Constraints

- Python `>=3.12`; dependências via `uv` (`pyproject.toml` + `uv.lock` versionado).
- Segredos só em variáveis de ambiente; `.env` no `.gitignore`; `.env.example` lista toda variável lida por `Settings`.
- `APP_ENV ∈ {local, test, staging, production}`; `DRY_RUN` default `true`.
- Em `production`, nenhum conector com `data_origin="mock"` pode ser registrado.
- Conector real habilitado (`<MKT>_ENABLED=true`) sem credenciais → falha na subida com mensagem que nomeia a variável faltante.
- Toda tabela que guarda dado de marketplace tem coluna `data_origin` (`'real' | 'mock'`).
- Links mock usam exclusivamente o host `mock.zapofertas.invalid` (TLD `.invalid`, RFC 2606 — nunca resolve).
- Dinheiro: `Decimal` em Python, `NUMERIC(12,2)` no banco, moeda `CHAR(3)`. Nunca `float`.
- Timestamps sempre `TIMESTAMPTZ` / `datetime` com tz UTC.
- Códigos de marketplace: `shopee`, `aliexpress`, `amazon`, `mercadolivre`.
- Logs JSON via structlog com `correlation_id`.
- `ruff check` e `ruff format --check` limpos em todo commit.

## Review Focus

1. **Preço em formato de API** (string `"1.299,90"`, string `"1299.90"`, inteiro em centavos/micros) → `parse_money` devolve `Decimal` correto ou `None`; nunca `float`, nunca exceção não tratada. Teste na Task 6.
2. **Campos opcionais ausentes na fixture** (sem `original_price`, sem `rating`, sem vendedor) → `RawListing` com `None`, sem crash. Teste na Task 7.
3. **Habilitar conector real sem credencial** → `Settings()` levanta `ValidationError` citando `SHOPEE_APP_SECRET` (etc.). Teste na Task 1.
4. **Mock em produção** → `build_registry` com `APP_ENV=production` nunca contém conector mock, mesmo com `MOCK_CONNECTORS=true`. Teste na Task 6.
5. **Publicação de deal mock em canal real** → trigger no banco rejeita o INSERT em `publication`. Teste na Task 4.

---

### Task 1: Esqueleto do projeto e configuração validada

**Files:**
- Create: `pyproject.toml`, `.gitignore`, `.env.example`, `app/__init__.py`, `app/core/__init__.py`, `app/core/config.py`, `tests/__init__.py`, `tests/conftest.py`, `tests/core/test_config.py`

**Interfaces:**
- Produces: `app.core.config.Settings` (pydantic-settings, `env_file=".env"`), `get_settings() -> Settings` (cacheado com `lru_cache`), `MarketplaceCode = Literal["shopee","aliexpress","amazon","mercadolivre"]`.
- Campos de `Settings`: `app_env`, `dry_run: bool = True`, `database_url: PostgresDsn`, `redis_url: RedisDsn`, `log_level = "INFO"`, `mock_connectors: bool = True`, `shopee_enabled = False`, `shopee_app_id: str | None`, `shopee_app_secret: SecretStr | None`, `aliexpress_enabled = False`, `aliexpress_app_key`, `aliexpress_app_secret: SecretStr | None`, `aliexpress_tracking_id`, `amazon_enabled = False`, `mercadolivre_enabled = False`, `kill_switch: bool = False`.

- [x] **Step 1:** `uv init --package` ajustado para layout `app/`; adicionar dependências da Tech Stack (dev: pytest, respx, fakeredis, ruff). `.gitignore` com `.env`, `__pycache__`, `.venv`, `.pytest_cache`.
- [x] **Step 2: Testes que falham** em `tests/core/test_config.py`:

```python
def test_defaults_are_safe(monkeypatch, base_env):
    s = Settings()
    assert s.dry_run is True and s.shopee_enabled is False and s.kill_switch is False

def test_enabled_shopee_without_secret_fails(base_env, monkeypatch):
    monkeypatch.setenv("SHOPEE_ENABLED", "true")
    monkeypatch.setenv("SHOPEE_APP_ID", "x")
    with pytest.raises(ValidationError, match="SHOPEE_APP_SECRET"):
        Settings()

def test_enabled_aliexpress_requires_tracking_id(base_env, monkeypatch):
    monkeypatch.setenv("ALIEXPRESS_ENABLED", "true")
    monkeypatch.setenv("ALIEXPRESS_APP_KEY", "k"); monkeypatch.setenv("ALIEXPRESS_APP_SECRET", "s")
    with pytest.raises(ValidationError, match="ALIEXPRESS_TRACKING_ID"):
        Settings()

def test_amazon_and_ml_cannot_be_enabled_in_mvp(base_env, monkeypatch):
    monkeypatch.setenv("AMAZON_ENABLED", "true")
    with pytest.raises(ValidationError, match="AMAZON_ENABLED"):
        Settings()
```

`base_env` (em `conftest.py`) seta `APP_ENV=test`, `DATABASE_URL`, `REDIS_URL` e usa `Settings(_env_file=None)` para não ler `.env` local.
- [x] **Step 3:** Rodar `uv run pytest tests/core/test_config.py -v` → FAIL (import error).
- [x] **Step 4:** Implementar `Settings` com um `model_validator(mode="after")`: para cada marketplace habilitado, coletar variáveis obrigatórias faltantes e levantar `ValueError` listando os nomes em MAIÚSCULAS; `amazon_enabled`/`mercadolivre_enabled` → erro "não suportado no MVP".
- [x] **Step 5:** Escrever `.env.example` com todas as variáveis acima, comentadas, valores vazios para segredos.
- [x] **Step 6:** `uv run pytest -v && uv run ruff check . && uv run ruff format --check .` → PASS.
- [x] **Step 7:** Commit `chore: esqueleto do projeto e configuração validada`.

---

### Task 2: Logging estruturado, health check e Docker Compose

**Files:**
- Create: `app/core/logging.py`, `app/core/db.py`, `app/core/redis.py`, `app/api/__init__.py`, `app/api/main.py`, `app/worker.py`, `Dockerfile`, `docker-compose.yml`, `tests/api/test_health.py`, `tests/core/test_logging.py`

**Interfaces:**
- Consumes: `get_settings()`.
- Produces: `configure_logging(level: str) -> None`; `correlation_id: ContextVar[str | None]`; `bind_correlation_id(value: str | None = None) -> str` (gera uuid4 hex se `None`); `app.core.db.engine`, `SessionLocal`, `get_session() -> Iterator[Session]`; `app.core.redis.get_redis() -> redis.Redis`; `app.api.main.app` (FastAPI); `app.worker.celery_app` (Celery, broker = `redis_url`, `task_acks_late=True`, `worker_prefetch_multiplier=1`).
- Celery: sinais `before_task_publish` copia `correlation_id` para o header da task; `task_prerun` faz bind a partir do header.

- [x] **Step 1: Testes que falham:**

```python
def test_health_ok(client, monkeypatch):
    monkeypatch.setattr("app.api.main.check_db", lambda: True)
    monkeypatch.setattr("app.api.main.check_redis", lambda: True)
    r = client.get("/health")
    assert r.status_code == 200 and r.json() == {"status": "ok", "db": True, "redis": True}

def test_health_degraded_returns_503(client, monkeypatch):
    monkeypatch.setattr("app.api.main.check_db", lambda: False)
    monkeypatch.setattr("app.api.main.check_redis", lambda: True)
    r = client.get("/health")
    assert r.status_code == 503 and r.json()["status"] == "degraded"

def test_request_gets_correlation_id_header(client, monkeypatch):
    ...  # stubs como acima
    r = client.get("/health", headers={"X-Correlation-ID": "abc"})
    assert r.headers["X-Correlation-ID"] == "abc"

def test_log_line_is_json_with_correlation_id(capsys):
    configure_logging("INFO"); bind_correlation_id("cid-1")
    structlog.get_logger().info("hello")
    assert json.loads(capsys.readouterr().out.strip().splitlines()[-1])["correlation_id"] == "cid-1"
```

- [x] **Step 2:** Rodar → FAIL.
- [x] **Step 3:** Implementar. `check_db` = `SELECT 1` com timeout 2 s; `check_redis` = `PING`. Middleware lê/gera `X-Correlation-ID` e devolve no response. Exception handler global loga com `exc_info` e responde `{"error": "internal_error", "correlation_id": ...}`.
- [x] **Step 4:** `docker-compose.yml`: serviços `postgres` (16-alpine, volume nomeado, healthcheck `pg_isready`), `redis` (7-alpine, `--maxmemory 128mb`), `api` (uvicorn, porta 8000 só em `127.0.0.1`), `worker` (`celery -A app.worker worker -c 2`), `beat` (`celery -A app.worker beat`). Todos com `env_file: .env`. `Dockerfile` multi-stage com uv, usuário não-root.
- [x] **Step 5:** `uv run pytest -v` → PASS. Verificação manual: `cp .env.example .env && docker compose up -d --build && curl -s localhost:8000/health` → `{"status":"ok",...}`.
- [x] **Step 6:** Commit `feat: logging estruturado, health check e docker compose`.

---

### Task 3: Schema núcleo — catálogo, anúncios, preços, coletas

**Files:**
- Create: `app/core/models_base.py`, `app/catalog/__init__.py`, `app/catalog/models.py`, `app/pricing/__init__.py`, `app/pricing/models.py`, `app/discovery/__init__.py`, `app/discovery/models.py`, `alembic.ini`, `migrations/env.py`, `migrations/versions/0001_core.py`, `tests/db/conftest.py`, `tests/db/test_core_models.py`

**Interfaces:**
- Produces (SQLAlchemy 2.0 `Mapped[...]`, `Base` em `models_base.py` com `naming_convention` para constraints):
  - Enums Postgres: `data_origin ('real','mock')`, `identifier_type ('ean','gtin','mpn','asin','mlb_catalog','shopee_item','ae_product','sku')`, `snapshot_source ('api','manual','mock')`, `run_status ('running','succeeded','failed','partial')`.
  - `Marketplace(id, code UNIQUE, name, enabled)`.
  - `Category(id, slug UNIQUE, name, parent_id NULL FK self, active, config JSONB default {})`.
  - `Seller(id, marketplace_id, external_id, name, reputation_score NUMERIC(5,2) NULL, is_official_store, data_origin)` — `UNIQUE(marketplace_id, external_id)`.
  - `Product(id, canonical_name, brand NULL, category_id NULL)`.
  - `ProductIdentifier(id, product_id, type, value)` — `UNIQUE(type, value)`.
  - `Listing(id, marketplace_id, external_id, canonical_url, title, image_url NULL, seller_id NULL, product_id NULL, category_id NULL, data_origin, first_seen_at, last_seen_at)` — `UNIQUE(marketplace_id, external_id)`.
  - `PriceSnapshot(id BIGINT, listing_id, observed_at, list_price, price, price_with_coupon, shipping_cost, estimated_taxes, final_price` (todos `NUMERIC(12,2)` NULL exceto `price`)`, currency, installments JSONB NULL, available, rating NUMERIC(3,2) NULL, rating_count NULL, sold_count NULL, source, data_origin, collection_run_id NULL, raw JSONB NULL)` — índice `(listing_id, observed_at DESC)`.
  - `CollectionRun(id, marketplace_id, kind, status, started_at, finished_at NULL, items_seen, items_new, error_count, data_origin)`.
  - `IntegrationError(id, marketplace_id, collection_run_id NULL, occurred_at, operation, error_type, message, http_status NULL, retryable, context JSONB)`.
- Fixture `db_session` (em `tests/db/conftest.py`): usa `TEST_DATABASE_URL`, roda `alembic upgrade head` uma vez por sessão, cada teste dentro de transação com rollback (`join_transaction_mode="create_savepoint"`). Se `TEST_DATABASE_URL` ausente → `pytest.skip` com mensagem `"suba o postgres: docker compose up -d postgres"`.

- [x] **Step 1: Testes que falham:**

```python
def test_listing_unique_per_marketplace(db_session, shopee, aliexpress):
    db_session.add_all([mk_listing(shopee, "123"), mk_listing(aliexpress, "123")]); db_session.flush()  # ok
    db_session.add(mk_listing(shopee, "123"))
    with pytest.raises(IntegrityError): db_session.flush()

def test_identifier_unique_across_products(db_session): ...  # mesmo (ean, "789...") em 2 produtos → IntegrityError

def test_snapshot_money_roundtrips_as_decimal(db_session, listing):
    snap = PriceSnapshot(listing=listing, price=Decimal("1299.90"), currency="BRL", available=True,
                         source="mock", data_origin="mock", observed_at=utcnow())
    db_session.add(snap); db_session.flush(); db_session.refresh(snap)
    assert snap.price == Decimal("1299.90")

def test_alembic_downgrade_base_and_upgrade_again(alembic_runner): ...  # downgrade base → upgrade head sem erro
```

- [x] **Step 2:** `docker compose up -d postgres`; `uv run pytest tests/db -v` → FAIL.
- [x] **Step 3:** Implementar modelos; `alembic init migrations`, `env.py` lê `get_settings().database_url` e `target_metadata = Base.metadata`; gerar `0001_core` com `--autogenerate` e **revisar à mão** (enums, índice DESC).
- [x] **Step 4:** `uv run pytest -v` → PASS.
- [x] **Step 5:** Commit `feat: schema núcleo de catálogo, preços e coletas`.

---

### Task 4: Schema de curadoria, afiliados e publicação + guarda mock×real

**Files:**
- Create: `app/curation/__init__.py`, `app/curation/models.py`, `app/affiliate/__init__.py`, `app/affiliate/models.py`, `app/publishing/__init__.py`, `app/publishing/models.py`, `migrations/versions/0002_deals_publishing.py`, `tests/db/test_deal_models.py`

**Interfaces:**
- Consumes: modelos da Task 3.
- Produces:
  - Enums: `deal_status ('candidate','rejected','review','approved','published','expired')`, `channel_type ('whatsapp_group','telegram_channel','dry_run')`, `publication_status ('pending','sending','sent','failed_retryable','failed','unknown')`, `link_origin ('api','manual','mock')`.
  - `Coupon(id, marketplace_id, listing_id NULL, code, discount_value NUMERIC NULL, discount_pct NUMERIC(5,2) NULL, min_order NUMERIC NULL, valid_from NULL, valid_until NULL, is_public, data_origin)`.
  - `Deal(id, snapshot_id UNIQUE, listing_id, status, rejection_reasons TEXT[] default '{}', score SMALLINT NULL, confidence NUMERIC(3,2) NULL, scoring_version NULL, data_origin, created_at)`.
  - `DealScore(deal_id PK/FK, components JSONB, weights JSONB, total SMALLINT)`.
  - `AffiliateLink(id, deal_id, channel_id NULL, url, short_url NULL, tracking_id NULL, sub_ids JSONB, generated_by link_origin, validated_at NULL, status)`.
  - `Channel(id, type, name, external_id, authorized BOOL default false, paused BOOL default false, daily_limit INT, min_interval_s INT, active_hours JSONB)` — `UNIQUE(type, external_id)`.
  - `Publication(id, deal_id, channel_id, idempotency_key UNIQUE, status, attempts default 0, external_message_id NULL, scheduled_at, sent_at NULL, last_error NULL)`.
  - `WatchlistItem(id, listing_id UNIQUE, interval_minutes default 120, active, added_at)`.
  - `RetentionPolicy(marketplace_id PK, raw_payload_days INT, snapshot_days INT)`.
  - **Trigger** `publication_guard` (BEFORE INSERT OR UPDATE em `publication`): `RAISE EXCEPTION 'mock deal cannot be published to real channel'` se `deal.data_origin='mock'` e `channel.type <> 'dry_run'`; e `RAISE EXCEPTION 'channel not authorized'` se `channel.authorized = false` e `channel.type <> 'dry_run'`.

- [x] **Step 1: Testes que falham:**

```python
def test_mock_deal_to_whatsapp_channel_is_rejected_by_db(db_session, mock_deal, wa_channel_authorized):
    db_session.add(Publication(deal=mock_deal, channel=wa_channel_authorized, idempotency_key="k1",
                               status="pending", scheduled_at=utcnow()))
    with pytest.raises(DBAPIError, match="mock deal cannot be published"): db_session.flush()

def test_mock_deal_to_dry_run_channel_is_allowed(db_session, mock_deal, dry_run_channel): ...  # flush ok

def test_unauthorized_channel_is_rejected_by_db(db_session, real_deal, wa_channel_unauthorized): ...

def test_idempotency_key_unique(db_session, mock_deal, dry_run_channel): ...  # 2ª com mesma key → IntegrityError
```

- [x] **Step 2:** Rodar → FAIL.
- [x] **Step 3:** Implementar modelos; migration `0002` com autogenerate + trigger em `op.execute` (função plpgsql) e `DROP` correspondente no downgrade.
- [x] **Step 4:** `uv run pytest -v` → PASS (inclui o teste de downgrade/upgrade da Task 3).
- [x] **Step 5:** Commit `feat: schema de deals, afiliados e publicação com guarda mock/real`.

---

### Task 5: Categorias e marketplaces configuráveis (seed idempotente)

**Files:**
- Create: `config/categories.yaml`, `app/catalog/seed.py`, `tests/db/test_seed.py`

**Interfaces:**
- Consumes: `Marketplace`, `Category`, `RetentionPolicy`.
- Produces: `load_categories(path: Path) -> list[CategorySpec]` (pydantic: `slug`, `name`, `parent: str | None`, `active: bool = True`, `config: dict`); `seed(session: Session, categories_path: Path) -> SeedResult(created: int, updated: int)`; CLI `uv run python -m app.catalog.seed`.
- `config/categories.yaml` contém as 19 categorias do escopo (placas de vídeo, processadores, placas-mãe, memória RAM, SSD/armazenamento, fontes, gabinetes e refrigeração, monitores, notebooks, smartphones, tablets, mouses, teclados, headsets, consoles, jogos, smartwatches, rede, periféricos/outros) com `config.keywords`, `config.min_sane_price` e `config.accessory_blocklist` (lista vazia quando não aplicável). Slugs em kebab-case ASCII (`placas-de-video`).
- Marketplaces semeados: os 4 códigos, `enabled=false`. Retenção default: `raw_payload_days=7`, `snapshot_days=365`; Amazon `snapshot_days=1` (hipótese do design §7).

- [x] **Step 1: Testes que falham:**

```python
def test_seed_is_idempotent(db_session, tmp_categories):
    first = seed(db_session, tmp_categories); second = seed(db_session, tmp_categories)
    assert first.created > 0 and second.created == 0
    assert db_session.scalar(select(func.count()).select_from(Marketplace)) == 4

def test_seed_updates_changed_config(db_session, tmp_categories): ...  # altera keywords no YAML → updated == 1

def test_unknown_parent_fails_fast(tmp_path): ...  # parent inexistente → ValueError citando o slug

def test_repo_categories_yaml_is_valid():
    specs = load_categories(Path("config/categories.yaml"))
    assert len(specs) == 19 and len({s.slug for s in specs}) == 19
```

- [x] **Step 2:** Rodar → FAIL. **Step 3:** Implementar (upsert por `slug`/`code`; pais antes dos filhos). **Step 4:** PASS.
- [x] **Step 5:** Commit `feat: categorias configuráveis e seed idempotente`.

---

### Task 6: Contrato de conectores, parsing de dinheiro e registro por feature flag

**Files:**
- Create: `app/connectors/__init__.py`, `app/connectors/base.py`, `app/connectors/money.py`, `app/connectors/registry.py`, `tests/connectors/test_money.py`, `tests/connectors/test_registry.py`

**Interfaces:**
- Consumes: `Settings`, `MarketplaceCode`.
- Produces (`base.py`):
  - `class Capability(StrEnum): DISCOVER_DEALS, SEARCH, GET_ITEM, PRICE, AVAILABILITY, COUPONS, AFFILIATE_LINK` (valores = nome em minúsculas).
  - `class RawListing(BaseModel, frozen=True)`: `marketplace: MarketplaceCode`, `external_id: str`, `canonical_url: HttpUrl`, `title: str`, `image_url: HttpUrl | None`, `price: Decimal`, `list_price: Decimal | None`, `currency: str = "BRL"`, `available: bool`, `seller_external_id: str | None`, `seller_name: str | None`, `seller_is_official: bool | None`, `rating: Decimal | None`, `rating_count: int | None`, `sold_count: int | None`, `coupon_code: str | None`, `identifiers: dict[str, str] = {}`, `category_hint: str | None`, `data_origin: Literal["real","mock"]`, `raw: dict`.
  - `class SubIds(BaseModel)`: `channel: str`, `campaign: str | None = None`, `deal_id: int | None = None` → `as_list() -> list[str]` (ordem fixa, sem `None`).
  - `class AffiliateLinkResult(BaseModel)`: `url: HttpUrl`, `short_url: HttpUrl | None`, `tracking_id: str | None`, `sub_ids: list[str]`, `generated_by: Literal["api","manual","mock"]`.
  - `class MarketplaceConnector(Protocol)`: `marketplace: MarketplaceCode`; `capabilities: frozenset[Capability]`; `data_origin: Literal["real","mock"]`; `discover(category: CategorySpec, limit: int) -> list[RawListing]`; `get_item(external_id: str) -> RawListing | None`; `make_affiliate_link(canonical_url: str, sub_ids: SubIds) -> AffiliateLinkResult`.
  - `class UnsupportedCapability(Exception)`; helper `require(connector, cap: Capability) -> None`.
- `money.py`: `parse_money(value: str | int | float | Decimal | None, *, unit: Literal["unit","cents","micros"] = "unit") -> Decimal | None` — aceita `"1.299,90"`, `"1299.90"`, `"R$ 1.299,90"`, `129990` (cents), `1299900000` (micros); quantiza a 2 casas `ROUND_HALF_UP`; valor não parseável ou negativo → `None`. `float` é convertido via `str()`.
- `registry.py`: `MOCK_FACTORIES: dict[MarketplaceCode, Callable[[], MarketplaceConnector]] = {}` (preenchido na Task 7); `build_registry(settings: Settings, mock_factories: Mapping[...] | None = None) -> dict[MarketplaceCode, MarketplaceConnector]` (default `MOCK_FACTORIES`) — mocks registrados se `settings.mock_connectors and settings.app_env != "production"`; real substitui mock do mesmo marketplace quando `<mkt>_enabled`. Nesta fase não existe conector real: habilitar Shopee/AliExpress registra um `NotImplementedConnector` que levanta `UnsupportedCapability` em tudo (placeholder trocado na fase 7).

- [x] **Step 1: Testes que falham:**

```python
@pytest.mark.parametrize("raw,unit,expected", [
    ("1.299,90", "unit", Decimal("1299.90")), ("1299.90", "unit", Decimal("1299.90")),
    ("R$ 1.299,90", "unit", Decimal("1299.90")), (129990, "cents", Decimal("1299.90")),
    (1299900000, "micros", Decimal("1299.90")), ("abc", "unit", None), (None, "unit", None),
    ("-5", "unit", None), (0.1 + 0.2, "unit", Decimal("0.30")),
])
def test_parse_money(raw, unit, expected): assert parse_money(raw, unit=unit) == expected

def test_registry_registers_mock_factories_in_local(settings_local, fake_factories):
    reg = build_registry(settings_local, mock_factories=fake_factories)
    assert set(reg) == set(fake_factories) and all(c.data_origin == "mock" for c in reg.values())

def test_registry_production_never_has_mocks(settings_prod_mock_flag_on, fake_factories):
    reg = build_registry(settings_prod_mock_flag_on, mock_factories=fake_factories)
    assert all(c.data_origin != "mock" for c in reg.values())

def test_enabled_real_marketplace_replaces_mock(settings_local_shopee_enabled, fake_factories):
    assert build_registry(settings_local_shopee_enabled, mock_factories=fake_factories)["shopee"].data_origin == "real"

def test_require_raises_for_undeclared_capability(): ...
```

- [x] **Step 2:** FAIL. **Step 3:** Implementar. **Step 4:** PASS. (`fake_factories` é um stub de conector mínimo no `conftest.py` de `tests/connectors/`; o conector placeholder real tem `data_origin="real"`.)
- [x] **Step 5:** Commit `feat: contrato de conectores, parsing monetário e registry`.

---

### Task 7: Mock providers dos 4 marketplaces + testes de contrato

**Files:**
- Create: `app/connectors/mock/__init__.py`, `app/connectors/mock/base.py`, `app/connectors/mock/{shopee,aliexpress,amazon,mercadolivre}.py`, `tests/fixtures/marketplaces/{shopee,aliexpress,amazon,mercadolivre}/*.json`, `tests/connectors/test_contract.py`, `tests/connectors/test_mock_parsers.py`
- Modify: `app/connectors/registry.py` (preencher `MOCK_FACTORIES`)

**Interfaces:**
- Consumes: tudo de `base.py`, `parse_money`, `CategorySpec`.
- Produces: `ShopeeMock`, `AliExpressMock`, `AmazonMock`, `MercadoLivreMock`; cada um com `parse(payload: dict) -> list[RawListing]` (função pura no módulo, reaproveitada pelo conector real na fase 7) e `FIXTURE_DIR`.
- Capacidades declaradas (refletem `docs/RESEARCH.md`, não o que o mock consegue):
  - Shopee: `DISCOVER_DEALS, SEARCH, GET_ITEM, PRICE, AVAILABILITY, AFFILIATE_LINK`.
  - AliExpress: `DISCOVER_DEALS, SEARCH, GET_ITEM, PRICE, AVAILABILITY, COUPONS, AFFILIATE_LINK`.
  - Amazon: `SEARCH, GET_ITEM, PRICE, AVAILABILITY, AFFILIATE_LINK`.
  - Mercado Livre: `SEARCH, GET_ITEM, PRICE, AVAILABILITY` (sem `AFFILIATE_LINK` — chamar levanta `UnsupportedCapability`).
- Fixtures no **formato nativo** de cada API conforme RESEARCH (Shopee: resposta GraphQL `data.productOfferV2.nodes[]` com preços em string; AliExpress: `aliexpress_affiliate_hotproduct_query_response.resp_result.result.products.product[]`; Amazon: shape de `SearchItems` da Creators API; ML: shape de `/items/{id}`). Cada arquivo tem `"_meta": {"schema_status": "unverified", "source": "<url de RESEARCH>"}`. Por marketplace: `discover_<categoria>.json` para ≥3 categorias (placas-de-video, ssd-armazenamento, smartphones) com ≥5 itens cada, incluindo **um item sem `original_price`/`rating`/vendedor**, **um indisponível** e **um acessório** (ex.: "Capa para Galaxy S24" em smartphones).
- Link mock: `https://mock.zapofertas.invalid/<marketplace>/<external_id>?sub=<sub_ids joined by '-'>`, `generated_by="mock"`.

- [x] **Step 1: Teste de contrato parametrizado (falha):**

```python
CONNECTORS = [ShopeeMock(), AliExpressMock(), AmazonMock(), MercadoLivreMock()]

@pytest.mark.parametrize("c", CONNECTORS, ids=lambda c: c.marketplace)
class TestConnectorContract:
    def test_discover_returns_valid_listings(self, c, gpu_category):
        if Capability.DISCOVER_DEALS not in c.capabilities and Capability.SEARCH not in c.capabilities:
            pytest.skip()
        items = c.discover(gpu_category, limit=50)
        assert items and all(i.marketplace == c.marketplace and i.data_origin == c.data_origin for i in items)
        assert all(isinstance(i.price, Decimal) and i.price > 0 for i in items)

    def test_get_item_roundtrip(self, c, gpu_category):
        first = c.discover(gpu_category, limit=1)[0]
        assert c.get_item(first.external_id) == first
        assert c.get_item("does-not-exist") is None

    def test_affiliate_link_matches_capability(self, c):
        if Capability.AFFILIATE_LINK in c.capabilities:
            r = c.make_affiliate_link("https://example.com/p/1", SubIds(channel="wa1"))
            assert r.url.host == "mock.zapofertas.invalid" and r.generated_by == "mock"
        else:
            with pytest.raises(UnsupportedCapability):
                c.make_affiliate_link("https://example.com/p/1", SubIds(channel="wa1"))
```

- [x] **Step 2: Testes de parser (falham):** `test_item_without_optional_fields_parses_to_none` (por marketplace), `test_unavailable_item_has_available_false`, `test_fixture_meta_marks_unverified` (todo JSON em `tests/fixtures/marketplaces/**` tem `_meta.schema_status`).
- [x] **Step 3:** Rodar → FAIL. **Step 4:** Escrever fixtures e mocks (mock lê fixture por `category.slug`; `discover` respeita `limit`; categoria sem fixture → `[]`). Preencher `MOCK_FACTORIES`.
- [x] **Step 5:** Teste extra em `tests/connectors/test_registry.py`: `test_default_registry_local_has_four_mocks` — `build_registry(settings_local)` (factories default) devolve os 4 códigos, todos `data_origin == "mock"`.
- [x] **Step 6:** `uv run pytest -v` → PASS.
- [x] **Step 7:** Commit `feat: mock providers dos 4 marketplaces e testes de contrato`.

---

### Task 8: Cliente HTTP resiliente (timeout, retry, rate limit, circuit breaker)

**Files:**
- Create: `app/connectors/http.py`, `app/connectors/errors.py`, `tests/connectors/test_http.py`

**Interfaces:**
- Consumes: `get_redis()`.
- Produces:
  - `errors.py`: `ConnectorError(marketplace, operation, retryable: bool, http_status: int | None)`, subclasses `RateLimited`, `CircuitOpen`, `UpstreamError`.
  - `http.py`: `class ResilientClient` com `__init__(self, marketplace: MarketplaceCode, *, redis: Redis, base_url: str, timeout_s: float = 10.0, max_attempts: int = 4, rate_per_s: float = 1.0, burst: int = 2, breaker_threshold: int = 5, breaker_cooldown_s: int = 300)` e `request(self, method: str, path: str, *, operation: str, **kwargs) -> httpx.Response`.
  - Retry (tenacity): em `httpx.TimeoutException`, `httpx.TransportError`, status `429` e `5xx`; espera `wait_random_exponential(multiplier=1, max=30)`; respeita `Retry-After` quando presente. `4xx` ≠ 429 → `UpstreamError(retryable=False)` sem retry.
  - Rate limit: token bucket em Redis (script Lua atômico, chave `rl:{marketplace}`); sem token → espera até 5 s, depois `RateLimited`.
  - Breaker: contador `cb:{marketplace}:fails` (TTL = cooldown); ≥ threshold → chave `cb:{marketplace}:open` com TTL cooldown; aberto → `CircuitOpen` imediato sem chamada de rede; sucesso zera contador.
  - Hook `on_error: Callable[[ConnectorError], None] | None` para a camada de discovery gravar `IntegrationError` (usado na fase 3).
  - **Sem proteção SSRF aqui**: base_url é fixa por conector; SSRF entra no módulo de download de imagem (fase 6).

- [x] **Step 1: Testes que falham** (respx + fakeredis, `wait` substituído por `wait_none` via parâmetro/monkeypatch):

```python
def test_retries_5xx_then_succeeds(client, respx_mock):
    route = respx_mock.get("https://api.test/x").mock(side_effect=[httpx.Response(503), httpx.Response(200)])
    assert client.request("GET", "/x", operation="t").status_code == 200 and route.call_count == 2

def test_4xx_not_retried(client, respx_mock): ...  # 400 → UpstreamError(retryable=False), call_count == 1
def test_gives_up_after_max_attempts(client, respx_mock): ...  # 4×503 → UpstreamError(retryable=True)
def test_breaker_opens_and_short_circuits(client, respx_mock): ...  # 5 falhas → 6ª levanta CircuitOpen sem chamar rede
def test_breaker_is_per_marketplace(redis): ...  # breaker aberto em shopee não afeta aliexpress
def test_on_error_hook_called(client, respx_mock): ...
```

- [x] **Step 2:** FAIL. **Step 3:** Implementar. **Step 4:** PASS.
- [x] **Step 5:** Atualizar `README.md` (o que é, como rodar: `cp .env.example .env`, `docker compose up -d`, `uv run python -m app.catalog.seed`, `uv run pytest`) e criar `docs/SETUP.md` com as variáveis e o fluxo de testes com Postgres.
- [x] **Step 6:** `uv run pytest -v && uv run ruff check .` → PASS. Commit `feat: cliente HTTP resiliente por marketplace; docs de setup`.

---

## Fora deste plano (próximos planos)

Fase 3 normalização/persistência/discovery tasks Celery · Fase 4 curadoria · Fase 5 dedup/outbox/templates/dry-run · Fase 6 publishers WAHA/Telegram + SSRF de imagens · Fase 7 conectores reais · Fase 8 deploy/backup.

---

## Desvios do plano

Registrados durante a execução (2026-11-27). Cada item: o que mudou — por quê.

- **Task 1:** `base_env` isola o `.env` local fazendo `monkeypatch.setitem(Settings.model_config, "env_file", None)` (e removendo do ambiente toda variável lida por `Settings`) em vez de `Settings(_env_file=None)` — os testes do plano chamam `Settings()` sem argumentos, então o isolamento precisa estar na fixture.
- **Task 1:** `ruff` exclui `docs/` (`extend-exclude`) — o ruff 0.17 formata blocos Python dentro de Markdown, e os trechos ilustrativos do plano/design (com `...` e `;`) não são código final.
- **Task 1:** SQLAlchemy fixado em `>=2.0.58,<2.1` (a resolução default traria 2.1.x) para seguir a stack declarada "SQLAlchemy 2.0".
- **Task 1:** `README.md` mínimo criado já na Task 1 porque `pyproject.toml` o referencia; o conteúdo real entra na Task 8.
- **Task 2:** `app.core.db.engine`/`SessionLocal` existem como atributos de módulo, mas são criados sob demanda (`__getattr__` + `get_engine()`/`get_sessionmaker()` cacheados) — importar o módulo não exige `DATABASE_URL`; o mesmo vale para `get_redis()`. `check_db`/`check_redis` vivem em `app.core.db`/`app.core.redis` e são reexportados por `app.api.main` (onde os testes os substituem).
- **Task 2:** o "exception handler global" é implementado dentro do middleware de correlation id (try/except em volta de `call_next`), porque um handler registrado em `ServerErrorMiddleware` roda fora do contexto do middleware e não teria o `correlation_id` nem devolveria o header.
- **Task 2:** dependência `celery[redis]` em vez de `celery` — o transporte Redis do kombu importa `packaging`, que só vem com o extra; sem ele worker/beat caíam no container (o venv de dev mascarava, pois o pytest traz `packaging`).
- **Task 2:** Dockerfile usa `python:3.12-slim-bookworm` + binário `uv` copiado de `ghcr.io/astral-sh/uv:0.12.6` (a tag combinada `uv:0.12.6-python3.12-bookworm-slim` não existe). Postgres e Redis expostos só em `127.0.0.1` (necessário para testes de banco a partir do host); api/worker/beat sobrescrevem `DATABASE_URL`/`REDIS_URL` para os hosts do compose.
- **Task 3:** novo módulo `app/models.py` que importa todos os modelos, usado por `migrations/env.py` para montar `target_metadata` (evita depender da ordem de import).
- **Task 3:** `env.py` usa `sqlalchemy.url` do `Config` quando definido (testes apontam para `TEST_DATABASE_URL`) e cai em `get_settings().database_url` caso contrário; `fileConfig` é pulado quando o chamador seta `config.attributes["configure_logger"] = False`, para não sobrescrever o logging structlog nos testes.
- **Task 3:** a fixture de sessão recria o schema `public` (DROP/CREATE) antes do `upgrade head`, e por isso exige que o nome do banco de `TEST_DATABASE_URL` termine em `_test` (guarda contra apagar o banco de dev). Fixture `alembic_runner` expõe `upgrade`/`downgrade` e sempre volta a `head` no teardown.
- **Task 3:** `0001_core` gerada por autogenerate e revisada: enums Postgres declarados uma vez com `postgresql.ENUM(create_type=False)`, criados explicitamente no upgrade e dropados no downgrade; índice `(listing_id, observed_at DESC)` confirmado. `alembic check` após `upgrade head` não detecta diferenças.
- **Task 3:** `utcnow()` (usado pelos testes do plano) vive em `app/core/models_base.py`. Testes extras: enum rejeita `data_origin` inválido; `CollectionRun`/`IntegrationError` com defaults; índice DESC presente.
- **Task 4:** `WatchlistItem` foi para `app/discovery/models.py` e `RetentionPolicy` para `app/pricing/models.py` (o plano não indicava o módulo; nenhum dos três pacotes da Task 4 é dono natural deles). Tabelas continuam na migration `0002`.
- **Task 4:** trigger `publication_guard` refinado no UPDATE: checa sempre no INSERT; no UPDATE só quando muda `deal_id`/`channel_id` ou quando o status passa para `sending`/`sent`. Motivo: com checagem incondicional, desautorizar um canal impediria até gravar `failed` nas publicações já existentes (worker travado). Envio continua bloqueado. Erros usam `ERRCODE = check_violation`. Testes extras cobrem os dois casos de UPDATE.
- **Task 4:** `ruff` configurado com `known-first-party = ["app", "tests"]` (sem isso, imports de módulos ainda inexistentes eram classificados como terceiros durante o RED).
- **Task 5:** regras de upsert decididas: categorias seguem o YAML (fonte da verdade); marketplaces atualizam `name` mas nunca sobrescrevem `enabled` (estado operacional); `retention_policy` só é criada se ausente (valores editados por SQL são preservados). `SeedResult` conta marketplaces + políticas + categorias (primeira execução no repo: 27 criados).
- **Task 5:** `min_sane_price` no YAML é string decimal (`"400.00"`); `CategorySpec` rejeita `float` e valores não-decimais (restrição global "nunca float"). Slugs validados como kebab-case ASCII; slug duplicado e ciclo também falham rápido.
- **Task 5:** bug encontrado ao rodar o CLI: `python -m app.catalog.seed` falhava porque nem todos os modelos estavam importados (relationships por nome). Corrigido importando `app.models` em `seed.py` e em `get_sessionmaker()`; teste de regressão roda `configure_mappers()` num interpretador limpo.
- **Task 5:** a árvore do YAML do repo é plana (19 categorias raiz); suporte a `parent` é testado com YAML temporário.
- **Task 6:** `parse_money` — regras de ambiguidade decididas: com `.` e `,` o último é o decimal; só `,` é decimal (pt-BR); um único `.` seguido de exatamente 3 dígitos (`"1.299"`) é milhar (preço com 3 casas não existe na prática); `bool`, `NaN`/`Infinity` e negativos → `None`. A unidade (`cents`/`micros`) também se aplica a strings numéricas.
- **Task 6:** `RawListing` recusa `float` em `price`/`list_price`/`rating` (validator `before`) e exige `price > 0`; o contrato garante Decimal desde a borda.
- **Task 6:** `build_registry` valida que cada factory devolve conector do marketplace e `data_origin` esperados, e tem uma checagem final que levanta `RuntimeError` se houver mock em `production` (defesa em profundidade). `NotImplementedConnector` declara `capabilities = frozenset()`.
- **Task 6:** `CategorySpec` é importado de `app.catalog.seed` só sob `TYPE_CHECKING` em `base.py`/`registry.py`, para o contrato de conectores não carregar os modelos do banco em runtime.
- **Task 7:** `parse(payload, *, data_origin="mock")` — parâmetro keyword-only extra para o conector real (fase 7) reaproveitar o mesmo parser marcando `"real"`. Itens malformados (preço inválido, campo obrigatório ausente) são descartados com log `listing_skipped`, sem derrubar o lote.
- **Task 7:** fixtures carregadas com `json.loads(parse_float=Decimal)` (`load_fixture`) — nenhum `float` chega ao parser. Cada fixture tem `_meta.schema_status = "unverified"`, `source` (URL do RESEARCH) e `notes` apontando os campos que são hipótese do mock: Shopee `priceBeforeDiscount`/`stock`, AliExpress `available_stock`; ML usa o multiget `/items?ids=` embrulhado em `results`. AliExpress `evaluate_rate` (% positivas) é convertido para escala 0–5.
- **Task 7:** 5–6 itens por categoria (placas-de-video, ssd-armazenamento, smartphones) em cada marketplace, com IDs fictícios determinísticos; `canonical_url`/`image_url` usam os domínios reais dos marketplaces com IDs fictícios (formato nativo); só os links de afiliado mock usam `mock.zapofertas.invalid`. Link mock: `external_id` é resolvido pelo `canonical_url` conhecido, com fallback para o último segmento do path.
- **Task 7:** o mock sobrescreve `category_hint` com o slug da fixture (`discover_<slug>.json`), garantindo `get_item(x) == discover(...)[i]`.
- **Task 7:** `.dockerignore` reinclui `tests/fixtures` (`!tests/fixtures`) — os mocks leem as fixtures em runtime; sem isso o registry no container ficaria vazio. Verificado com `docker compose run api` (5 itens por marketplace em smartphones).
- **Task 8:** `ResilientClient.__init__` ganhou parâmetros keyword-only para teste e composição: `on_error` (o hook do plano), `wait` (estratégia tenacity; testes usam `wait_none()`), `sleep` e `clock` (relógio falso nos testes de retry/rate limit, sem dormir de verdade) e `transport` (httpx).
- **Task 8:** o breaker conta **cada tentativa** que falha de forma retentável (429/5xx/timeout/transporte), e o estado aberto é checado antes de cada tentativa — se abrir no meio do retry, a chamada termina com `CircuitOpen` sem novas requisições. 4xx (≠ 429) não conta para o breaker. Contador em janela fixa (TTL definido no primeiro incremento).
- **Task 8:** `Retry-After` (segundos) substitui a espera exponencial daquela tentativa, limitado a 60 s; formato HTTP-date é ignorado. Falha do hook `on_error` é logada e não mascara o erro original.
- **Task 8:** `fakeredis[lua]` (traz `lupa`) como dependência de dev — o token bucket é um script Lua. Script também verificado manualmente contra o Redis 7 do compose.
- **Task 8:** Step 6 do plano pede só `pytest` + `ruff check`; também rodei `ruff format --check` (restrição global).

### Correções pós-revisão

Achados da revisão final independente, corrigidos com TDD (teste reproduzindo o bug visto falhando antes da correção).

- **parse_money (erros de 1000x):** substitui a regra da Task 6 sobre `"1.299"`. Novo parâmetro keyword-only `decimal_sep: Literal[".", ","] | None = None`. Com `decimal_sep`, o outro caractere é sempre milhar (blocos de 3 validados; inválido → `None`). Sem ele: um único tipo de separador, ocorrendo uma vez e seguido de exatamente 3 dígitos, é ambíguo → `None` (`"1.299"`, `"0.299"`, `"12.345"`, `"1,299"`, `"1299.900"`); várias ocorrências → milhar validado. Teto `9999999999.99` (NUMERIC(12,2)). Todos os parsers mock passam `decimal_sep="."` (via `positive_or_none`). Novo `parse_rating(value, *, scale_max=5)` (0..scale_max, 2 casas) usado para ratings da Shopee/Amazon e para o `evaluate_rate` do AliExpress (0..100 → /20); rating 0 continua virando `None` nos parsers.
- **Consistência de origem no banco (migration `0003_origin_guards`):** trigger `deal_origin_guard` (BEFORE INSERT OR UPDATE em `deal`) exige `deal.listing_id = price_snapshot.listing_id` e `deal.data_origin = snapshot.data_origin = listing.data_origin`; trigger `price_snapshot_origin_guard` exige `snapshot.data_origin = listing.data_origin`. Sem isso, um deal `real` sobre listing/snapshot mock passava pelo `publication_guard`.
- **Trigger em `channel` (também na `0003`):** `channel_type_guard` rejeita UPDATE que mude `type` enquanto houver publicações `pending`/`sending` no canal (cenário fechado: canal `dry_run` com publicação mock em `sending` virando `whatsapp_group` autorizado). A `0003` foi criada no commit anterior deste mesmo branch e estendida aqui, em vez de abrir uma `0004`, conforme a instrução "na 0003"; o branch não foi publicado.
- **Celery `before_task_publish`:** sem correlation_id no contexto, usa `uuid4().hex` por publicação sem fazer bind — antes, o primeiro id gerado ficava preso no contexto do publicador e era reutilizado por todas as tasks seguintes.
- **ResilientClient:** demais `httpx.HTTPError` (ex.: `TooManyRedirects`, `DecodingError`) viram `UpstreamError(retryable=False)` com `on_error` chamado, sem retry e sem contar para o breaker — antes escapavam como exceção crua do httpx.
- **Higiene (commit `chore: higiene pós-revisão`):** INCR + EXPIRE NX do breaker em pipeline transacional (contador órfão sem TTL também ganha TTL; teste dedicado); `log_level` agora é `Literal["DEBUG","INFO","WARNING","ERROR","CRITICAL"]`, aceito sem diferenciar maiúsculas; `.gitignore`/`.dockerignore` ignoram `.env.*` exceto `!.env.example`; Dockerfile copia o código como root (usuário `app` só lê — verificado: `touch /app/x` → Permission denied); `X-Correlation-ID` aceito só se casar `^[A-Za-z0-9_-]{1,64}$`, senão é gerado um novo; `tests/db/conftest.py` escapa `%` (`%%`) ao passar a URL para o `Config` do Alembic (teste com senha percent-encoded).
