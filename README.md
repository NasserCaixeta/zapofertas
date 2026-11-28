# ZapOfertas

Motor automatizado que descobre, valida, pontua e publica ofertas de tecnologia com link
de afiliado próprio (WhatsApp e Telegram). Monólito modular em Python: FastAPI (health/admin),
Celery (worker + beat), PostgreSQL e Redis, tudo via Docker Compose.

Estado atual: **fases 0–3** — configuração validada, health check, schema completo com
migrations, seeds, contrato de conectores, cliente HTTP resiliente, mocks dos 4 marketplaces e
o pipeline de descoberta: normalização, persistência de listings/produtos, histórico de preços
com preço final (cupom, frete, impostos de importação), watchlist, estatísticas de preço,
retenção e tasks Celery agendadas. Roda inteiro **sem nenhuma credencial**.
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
uv run python -m app.discovery.run --once   # descoberta síncrona com os mocks → banco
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
  tasks/       tasks Celery finas (descoberta, watchlist, retenção) e agenda do Beat
  catalog/     marketplaces, categorias, vendedores, produtos, anúncios; seed; normalização
  pricing/     snapshots, preço final, cupons, estatísticas, retenção
  discovery/   serviço de descoberta, watchlist, erros de integração, CLI `--once`
  curation/    deals, score, cupons
  affiliate/   links de afiliado
  publishing/  canais e outbox de publicações (trigger de guarda mock × real)
  connectors/  contrato, parsing monetário, registry por feature flag, cliente HTTP, mocks
config/categories.yaml   categorias do escopo (editável sem deploy)
migrations/              Alembic
tests/fixtures/marketplaces/  payloads no formato nativo de cada API (schema não verificado)
```

Documentação: [`docs/RESEARCH.md`](docs/RESEARCH.md) (pesquisa) ·
[`docs/superpowers/specs/`](docs/superpowers/specs/) (design) · [`docs/SETUP.md`](docs/SETUP.md) (setup) ·
[`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) (arquitetura implementada).
