# ZapOfertas

Motor automatizado que descobre, valida, pontua e publica ofertas de tecnologia com link
de afiliado próprio (WhatsApp e Telegram). Monólito modular em Python: FastAPI (health/admin),
Celery (worker + beat), PostgreSQL e Redis, tudo via Docker Compose.

Estado atual: **fundação (fases 0–2)** — configuração validada, health check, schema completo
com migrations, seeds de categorias/marketplaces, contrato de conectores, cliente HTTP
resiliente e mocks dos 4 marketplaces. Roda inteiro **sem nenhuma credencial**.
Curadoria, publicação e conectores reais entram nas próximas fases
(ver `docs/superpowers/specs/2026-11-27-zapofertas-design.md`).

## Como rodar

Pré-requisitos: [uv](https://docs.astral.sh/uv/) e Docker com Compose.

```bash
cp .env.example .env              # valores default são seguros (DRY_RUN=true, mocks ligados)
docker compose up -d              # postgres, redis, api, worker, beat
uv sync                           # ambiente local para CLI e testes
uv run alembic upgrade head       # cria o schema (usa DATABASE_URL do .env)
uv run python -m app.catalog.seed # marketplaces, retenção e categorias (idempotente)
curl -s localhost:8000/health     # {"status":"ok","db":true,"redis":true}
```

## Testes

```bash
uv run pytest                     # testes de banco são pulados sem TEST_DATABASE_URL
uv run ruff check . && uv run ruff format --check .
```

Para rodar também os testes de banco (Postgres real), veja [`docs/SETUP.md`](docs/SETUP.md).

## Estrutura

```
app/
  core/        config (pydantic-settings), logging (structlog + correlation id), db, redis
  api/         FastAPI: /health
  worker.py    Celery (worker + beat)
  catalog/     marketplaces, categorias, vendedores, produtos, anúncios; seed
  pricing/     snapshots de preço, retenção
  discovery/   execuções de coleta, erros de integração, watchlist
  curation/    deals, score, cupons
  affiliate/   links de afiliado
  publishing/  canais e outbox de publicações (trigger de guarda mock × real)
  connectors/  contrato, parsing monetário, registry por feature flag, cliente HTTP, mocks
config/categories.yaml   categorias do escopo (editável sem deploy)
migrations/              Alembic
tests/fixtures/marketplaces/  payloads no formato nativo de cada API (schema não verificado)
```

Documentação: [`docs/RESEARCH.md`](docs/RESEARCH.md) (pesquisa) ·
[`docs/superpowers/specs/`](docs/superpowers/specs/) (design) · [`docs/SETUP.md`](docs/SETUP.md) (setup).
