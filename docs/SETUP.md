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
| `USD_BRL` | `5.50` | Câmbio estático: faixa de US$ 50 do II e conversão de preços em USD. |
| `TAX_REFERENCE_UF` | `SP` | UF de referência do ICMS (informativo; a alíquota vem de `TAX_ICMS_RATE`). |
| `TAX_ICMS_RATE` | `0.18` | ICMS sobre compra internacional, calculado "por dentro". Em `[0, 1)`. |
| `TAX_II_THRESHOLD_USD` | `50` | Limite (inclusivo) da faixa isenta do Remessa Conforme. |
| `TAX_II_RATE_BELOW`, `TAX_II_RATE_ABOVE` | `0`, `0.60` | Alíquota do II até / acima do limite. |
| `TAX_II_DEDUCTION_USD` | `20` | Dedução fixa (US$) aplicada ao II acima do limite (fontes divergem: 20 vs 30). |
| `DISCOVERY_INTERVAL_MINUTES` | `30` | Intervalo do `discovery.dispatch` no Beat. |
| `WATCHLIST_INTERVAL_MINUTES` | `120` | Intervalo do `discovery.watchlist` no Beat. |
| `RETENTION_HOUR_UTC` | `4` | Hora (UTC) do `maintenance.retention` diário. |
| `DISCOVERY_LIMIT_PER_CATEGORY` | `50` | Itens pedidos ao conector por (marketplace, categoria). |
| `DISCOVERY_LOCK_TTL_S` | `900` | TTL do lock Redis por (marketplace, categoria). `discovery.category` tem `soft_time_limit` = TTL − 60 s e `time_limit` = TTL − 30 s. |
| `WATCHLIST_LOCK_TTL_S` | `3600` | TTL do lock da watchlist (mesmas folgas de time limit). Retenção: TTL fixo de 1 h. |
| `SCORING_CONFIG_PATH` | `config/scoring.yaml` do repositório | Config da curadoria (pesos, limiares, listas). Inválida = worker/beat/CLI não sobem. |

Valores decimais (câmbio, alíquotas) são lidos como `Decimal`; passe strings (`0.18`), nunca float.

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
publicação em canal não autorizado. A migration `0004` adiciona `collection_run.category_id`; a
`0005` adiciona CHECKs em `coupon` (`discount_pct` 0..100, `discount_value` e `min_order` ≥ 0) e o
índice `ix_collection_run_category_id`.
A migration `0006` adiciona `deal.evaluated_at` (indexada) e as views de métricas
`deal_decision_daily` e `deal_reason_daily`.
A migration `0003` adiciona:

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

## Descoberta, watchlist e retenção (fase 3)

Descoberta síncrona local (sem Celery), usando os conectores do registry (mocks em `local`):

```bash
uv run alembic upgrade head && uv run python -m app.catalog.seed
uv run python -m app.discovery.run --once                       # todos os marketplaces × categorias ativas
uv run python -m app.discovery.run --once --marketplace shopee --category smartphones --limit 5
```

Imprime uma linha por execução com itens ou erro e um `TOTAL` com as contagens do banco. Exit 0 se
todos os runs ficaram `succeeded`/`skipped`; 1 se algum ficou `partial` ou `failed`; 2 em erro de uso
(sem `--once`, categoria ou marketplace inexistente). Rodar duas vezes não duplica listings (gera um novo snapshot por item). O CLI não
usa lock: não rode junto com o worker apontando para o mesmo banco.

Agenda do Celery Beat (`app/tasks/schedule.py`, configurável pelas variáveis acima):

| Task | Default | O que faz |
|---|---|---|
| `discovery.dispatch` | a cada 30 min | enfileira um `discovery.category` por (marketplace com discover/search, categoria ativa) |
| `discovery.category` | — | lock `lock:discover:{marketplace}:{slug}` → descoberta + normalização; lock ocupado → `locked` |
| `discovery.watchlist` | a cada 2 h | re-consulta (`get_item`) os itens de `watchlist_item` vencidos (`interval_minutes`) |
| `maintenance.retention` | diária, 04:00 UTC | aplica `retention_policy` |

Chamar uma task manualmente com o worker rodando:
`uv run celery -A app.worker call discovery.category --args='["shopee","placas-de-video"]'`.

Acompanhar uma coleta:

```sql
SELECT id, kind, status, items_seen, items_new, error_count FROM collection_run ORDER BY id DESC LIMIT 20;
SELECT occurred_at, operation, error_type, http_status, message FROM integration_error ORDER BY id DESC LIMIT 20;
```

Retenção (`retention_policy`, editável por SQL): `raw` vira NULL após `raw_payload_days`; snapshots
mais antigos que `snapshot_days` são apagados, **exceto** os referenciados por `deal` (auditoria do
que foi curado/publicado). Marketplace sem política não é tocado. Não há agregação de longo prazo:
o mínimo histórico cobre só a janela retida.

Adicionar um anúncio à watchlist: `INSERT INTO watchlist_item (listing_id, interval_minutes) VALUES (<id>, 120);`

## Curadoria (fase 4)

Cada snapshot novo da descoberta e da watchlist é avaliado na hora (gates → score → confiança →
`deal` com `approved`/`review`/`rejected`). O `--once` imprime uma linha
`CURADORIA aprovados=… revisão=… rejeitados=… falhas=…`. O exit code é 1 se alguma avaliação falhar.

```bash
uv run python -m app.curation.report                     # últimos 7 dias
uv run python -m app.curation.report --days 1 --marketplace shopee --top 20
```

Calibração: edite `config/scoring.yaml` (e **mude `version`**) ou, por categoria e sem deploy,
`category.config`:

```sql
-- override de relevância/pesos/prior de rating de uma categoria (validado na avaliação)
UPDATE category SET config = config || '{"scoring": {"relevance": "0.8"}}' WHERE slug = 'monitores';
-- piso de sanidade e acessórios (somados à lista global do YAML)
UPDATE category SET config = config || '{"min_sane_price": "500.00"}' WHERE slug = 'monitores';
```

Um override inválido no banco faz a avaliação dos itens daquela categoria falhar (`curation_failed`
no log, `falhas=` no CLI), não a subida.

Consultas úteis:

```sql
SELECT * FROM deal_decision_daily ORDER BY day DESC, marketplace, status;
SELECT reason, sum(deals) FROM deal_reason_daily WHERE status = 'rejected' GROUP BY 1 ORDER BY 2 DESC;
SELECT d.id, d.status, d.score, d.confidence, d.rejection_reasons, s.components->'score'
  FROM deal d JOIN deal_score s ON s.deal_id = d.id ORDER BY d.id DESC LIMIT 20;
-- snapshots sem deal (falha de curadoria)
SELECT s.id FROM price_snapshot s LEFT JOIN deal d ON d.snapshot_id = s.id WHERE d.id IS NULL;
```

No pipeline mock nada é aprovado: sem histórico a confiança fica ≤ 0.40 e o deal vai para `review`.
Na segunda rodada os `review` da primeira passam a `expired` (`superseded`): só o deal do último
snapshot de cada listing fica "vivo". Para ver `approved` é preciso histórico (≥ 3 snapshots
anteriores cobrindo ≥ 7 dias), queda real de preço sem cara de preço errado (≤ 60% abaixo da
mediana, não acima da mediana de outras lojas), vendedor identificado e categoria com
`min_sane_price`; os testes `tests/db/test_curation_service.py` montam esse cenário.

## Publicação simulada (fase 5)

Rode o setup e as migrations até `0007`. Para a demonstração síncrona, mantenha o
PostgreSQL e o Redis no ar e execute os comandos em um banco local com fixtures mock.
Use `APP_ENV=local`, `MOCK_CONNECTORS=true`, `DRY_RUN=true` e as flags reais desligadas.
Execute a demonstração sem worker/beat apontando para o mesmo banco para manter a sequência
de etapas previsível.

```bash
uv run python -m app.discovery.run --once
uv run python -m app.demo.seed_history
uv run python -m app.discovery.run --once
uv run python -m app.publishing.channels seed-dry-run
uv run python -m app.publishing.preview
uv run python -m app.publishing.run --once
uv run python -m app.publishing.preview --sent 3
uv run python -m app.publishing.run --once
```

O seed sintético só roda em `local` e `test`, seleciona anúncios mock em revisão por falta
de histórico e marca as linhas com `raw.synthetic=true`. A segunda descoberta avalia
ofertas contra esse histórico. O canal local é provisionado de forma idempotente e preserva
pausas e configurações aplicadas depois da primeira execução.

A prévia padrão simula o enfileiramento e desfaz as escritas no PostgreSQL. A geração
de um link ainda pode consultar o conector (apenas mocks nesta fase). Use `--pending`
para inspecionar a fila ou `--sent N` para mostrar as últimas mensagens armazenadas.
O primeiro ciclo de publicação grava as mensagens aprovadas como `sent` e
`dry_run=true`. O segundo ciclo deve indicar zero novos envios.

Para bloquear publicação imediatamente via Redis:

```bash
uv run python -m app.publishing.killswitch on --reason manutenção
uv run python -m app.publishing.killswitch status
uv run python -m app.publishing.killswitch off
```

A flag `KILL_SWITCH=true` da configuração continua bloqueando mesmo após o comando
`off`. O Redis indisponível também bloqueia. O Celery Beat usa
`PUBLISHING_ENQUEUE_INTERVAL_S`, `PUBLISHING_DISPATCH_INTERVAL_S` e
`PUBLISHING_REAP_INTERVAL_S` para os ciclos de fila, entrega e recuperação.
