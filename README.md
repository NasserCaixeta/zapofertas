# ZapOfertas

Motor automatizado que descobre, valida, pontua e publica ofertas de tecnologia com link
de afiliado próprio (WhatsApp e Telegram). Monólito modular em Python: FastAPI (health/admin),
Celery (worker + beat), PostgreSQL e Redis, tudo via Docker Compose.

Estado atual: **fases 0–5** — configuração validada, health check, schema completo com
migrations, seeds, contrato de conectores, cliente HTTP resiliente, mocks dos 4 marketplaces e
o pipeline de descoberta: normalização, persistência de listings/produtos, histórico de preços
com preço final (cupom, frete, impostos de importação), watchlist, estatísticas de preço,
retenção e tasks Celery agendadas, e a curadoria determinística (hard gates, Deal Score 0–100,
confiança, decisões `approved`/`review`/`rejected` com motivos, config em `config/scoring.yaml`).
Roda inteiro **sem nenhuma credencial**.
A publicação simulada inclui links de afiliado, fila idempotente, limites por canal e
mensagens em pt-BR. Os adaptadores de envio e conectores reais entram nas próximas fases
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
uv run python -m app.discovery.run --once   # descoberta síncrona com os mocks → banco (+ curadoria)
uv run python -m app.curation.report        # distribuição de decisões e motivos
```

## Demonstração de publicação local

Com `APP_ENV=local`, `DRY_RUN=true` e mocks ligados, rode os comandos abaixo após o setup.
O histórico sintético permite à curadoria aprovar algumas ofertas mock.

```bash
uv run python -m app.demo.seed_history
uv run python -m app.discovery.run --once
uv run python -m app.publishing.channels seed-dry-run
uv run python -m app.publishing.preview
uv run python -m app.publishing.run --once
uv run python -m app.publishing.preview --sent 3
```

Veja o fluxo, os controles e a agenda em [SETUP](docs/SETUP.md).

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
  curation/    config de scoring, gates, Deal Score, confiança, decisão, relatório
  affiliate/   links de afiliado
  publishing/  canais, outbox, mensagens, despacho, dry-run e kill switch
  demo/        histórico sintético para demonstração local
  connectors/  contrato, parsing monetário, registry por feature flag, cliente HTTP, mocks
config/categories.yaml   categorias do escopo (editável sem deploy)
config/scoring.yaml      pesos, limiares e listas da curadoria (versionado)
config/publishing.yaml   dedup, limites, templates e domínios de afiliados
migrations/              Alembic
tests/fixtures/marketplaces/  payloads no formato nativo de cada API (schema não verificado)
```

Documentação: [`docs/RESEARCH.md`](docs/RESEARCH.md) (pesquisa) ·
[`docs/superpowers/specs/`](docs/superpowers/specs/) (design) · [`docs/SETUP.md`](docs/SETUP.md) (setup) ·
[`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) (arquitetura implementada).
