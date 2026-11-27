# Setup e testes

## Variáveis de ambiente

Todas lidas por `app.core.config.Settings` (validadas na subida) e listadas em `.env.example`.
O `.env` local nunca vai para o git.

| Variável | Default | Descrição |
|---|---|---|
| `APP_ENV` | — (obrigatória) | `local`, `test`, `staging` ou `production`. Em `production` nenhum conector mock é registrado. |
| `DRY_RUN` | `true` | Publicação simulada. |
| `DATABASE_URL` | — (obrigatória) | DSN Postgres, ex. `postgresql+psycopg://zap:zap@localhost:5432/zapofertas`. |
| `REDIS_URL` | — (obrigatória) | DSN Redis, ex. `redis://localhost:6379/0`. |
| `LOG_LEVEL` | `INFO` | Nível de log (JSON em stdout). |
| `MOCK_CONNECTORS` | `true` | Registra os mocks dos 4 marketplaces (ignorado em `production`). |
| `KILL_SWITCH` | `false` | Kill switch global de publicação. |
| `SHOPEE_ENABLED` | `false` | Liga o conector real; exige `SHOPEE_APP_ID` e `SHOPEE_APP_SECRET`. |
| `SHOPEE_APP_ID`, `SHOPEE_APP_SECRET` | vazio | Credenciais da Shopee Affiliate Open API. |
| `ALIEXPRESS_ENABLED` | `false` | Liga o conector real; exige `ALIEXPRESS_APP_KEY`, `ALIEXPRESS_APP_SECRET` e `ALIEXPRESS_TRACKING_ID`. |
| `ALIEXPRESS_APP_KEY`, `ALIEXPRESS_APP_SECRET`, `ALIEXPRESS_TRACKING_ID` | vazio | Credenciais do AliExpress Open Platform + tracking ID do Portals. |
| `AMAZON_ENABLED`, `MERCADOLIVRE_ENABLED` | `false` | Sem conector real no MVP: `true` faz a subida falhar. |

Variáveis usadas só fora do `Settings`:

| Variável | Uso |
|---|---|
| `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB` | Container `postgres` do compose (e montagem do `DATABASE_URL` de api/worker/beat). |
| `TEST_DATABASE_URL` | Banco dos testes de banco (o nome **precisa** terminar em `_test`). |

Habilitar um conector real sem a credencial correspondente faz `Settings()` falhar com uma
mensagem que nomeia a variável faltante (ex.: `SHOPEE_ENABLED=true exige as variáveis: SHOPEE_APP_SECRET`).

No `docker compose`, os serviços `api`, `worker` e `beat` sobrescrevem `DATABASE_URL` e
`REDIS_URL` para os hosts internos (`postgres`, `redis`); o `.env` vale para comandos no host.
Postgres (5432), Redis (6379) e API (8000) são expostos apenas em `127.0.0.1`.

## Testes

Sem banco (rápido, sem Docker):

```bash
uv run pytest
```

Os testes em `tests/db/` são pulados com a mensagem `suba o postgres: docker compose up -d postgres`
quando `TEST_DATABASE_URL` não está definida.

Com Postgres real:

```bash
docker compose up -d postgres
docker compose exec postgres psql -U zap -d zapofertas -c "CREATE DATABASE zapofertas_test"   # uma vez
TEST_DATABASE_URL=postgresql+psycopg://zap:zap@localhost:5432/zapofertas_test uv run pytest -v
```

Como funciona a fixture de banco (`tests/db/conftest.py`):

- uma vez por sessão: recria o schema `public` do banco de teste e roda `alembic upgrade head`
  (por isso o nome do banco precisa terminar em `_test`);
- cada teste roda dentro de uma transação com rollback ao final
  (`join_transaction_mode="create_savepoint"`), então o banco fica limpo entre testes;
- `alembic_runner` permite testar `downgrade`/`upgrade` e sempre volta para `head`.

Testes de HTTP usam `respx` (sem rede) e `fakeredis[lua]` (o token bucket é um script Lua).

## Migrations

```bash
uv run alembic upgrade head
uv run alembic downgrade base
uv run alembic revision --autogenerate -m "descricao"   # revise à mão (enums, índices, triggers)
uv run alembic check                                     # schema == modelos?
```

Enums Postgres são criados e dropados explicitamente nas migrations. A migration `0002` cria o
trigger `publication_guard`, que rejeita no banco publicação de deal mock em canal real e
publicação em canal não autorizado. A migration `0003` adiciona:

- guarda em `deal`: `listing_id` igual ao do snapshot e `data_origin` igual em deal, snapshot e listing;
- guarda em `price_snapshot`: `data_origin` igual ao do listing;
- `channel_type_guard`: impede mudar o `type` de um canal com publicações `pending`/`sending`.

## Seeds

```bash
uv run python -m app.catalog.seed                  # usa config/categories.yaml
uv run python -m app.catalog.seed outro.yaml
```

Idempotente: categorias seguem o YAML (upsert por `slug`); marketplaces são criados com
`enabled=false` e nunca têm `enabled` sobrescrito; políticas de retenção só são criadas se
ausentes (7 dias de payload bruto, 365 dias de snapshots; Amazon 1 dia).
