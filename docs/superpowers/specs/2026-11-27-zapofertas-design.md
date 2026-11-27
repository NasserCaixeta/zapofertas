# ZapOfertas — Design do MVP

> Status: **AGUARDANDO APROVAÇÃO FINAL** · 2026-11-27 · Base factual: [`docs/RESEARCH.md`](../../RESEARCH.md)
> Nada aqui foi implementado. Após aprovação, este conteúdo é desmembrado em `ARCHITECTURE.md`, `DATABASE.md`, `MARKETPLACES.md`, `DECISIONS.md` e `ROADMAP.md`.

## 1. Intenção

Motor automatizado que descobre, valida, pontua e publica ofertas de tecnologia com link de afiliado próprio, começando por WhatsApp. Sucesso = pipeline completo rodando local sem credenciais, e publicação real de ofertas **verificadas** assim que as integrações forem aprovadas, numa VPS barata.

**Anti-objetivos** (falha mesmo que "funcione"): publicar preço errado/simulado num grupo real; perder o número do WhatsApp por spam; ter a conta de afiliado banida por violar termos; depender de scraping que quebra toda semana.

## 2. Viabilidade por marketplace

| | Descoberta | Validação de preço | Link afiliado automático | Conciliação | Bloqueio principal |
|---|---|---|---|---|---|
| **Shopee** | ✅ API (`productOfferV2`) | ✅ API | ✅ `generateShortLink` + subIds | ✅ `conversionReport` | Aprovação da Open API |
| **AliExpress** | ✅ API (`hotproduct`, `featuredpromo`, `product.query`) | ✅ API | ✅ `link.generate` + tracking_id | ✅ `order.list` | Aprovação do app; cálculo de ICMS |
| **Amazon** | ❌ até 10 vendas/30d | ❌ até a API (scraping de preço proibido) | 🟡 `tag=` na URL canônica (validar política) | painel manual | **Creators API exige vendas prévias** |
| **Mercado Livre** | 🟡 API de itens com OAuth (validar) | 🟡 idem | ❌ só gerador manual no painel | painel manual | **Sem API de link de afiliado** |

**Leitura franca:** Shopee + AliExpress sustentam a automação total. Amazon e ML, por razões de política (não de engenharia), exigiriam humano no circuito para gerar o link.

**Escopo do MVP (decidido):** integrações reais apenas **Shopee e AliExpress**. Amazon e ML existem no MVP só como **conectores mock** que declaram as capacidades esperadas, para provar que o pipeline é agnóstico a marketplace. O sistema inteiro roda e é testado **sem nenhuma credencial**; credenciais apenas ligam conectores reais via feature flag.

## 3. Principais bloqueios e como contorná-los (dentro das regras)

1. **Amazon sem API até ter vendas** → **fora do MVP**. Caminho futuro registrado: fila de curadoria manual (link `tag=` / SiteStripe) até atingir 10 vendas/30d, depois conector Creators API. Nenhuma mudança fora de `connectors/amazon/` deve ser necessária.
2. **ML sem API de link** → **fora do MVP**. Caminho futuro registrado: bot admin no Telegram pede o link do Gerador apenas para deals já aprovados pelo score; sistema valida domínio (`mercadolivre.com/sec/`, `mercadolivre.com.br/social/`). O contrato de afiliados já prevê `generated_by = manual` para isso.
3. **WhatsApp sem API oficial para grupos** (Groups API oficial = máx. 8 participantes) → gateway não oficial isolado atrás de interface, número dedicado, cadência conservadora, Telegram como canal oficial paralelo. Ver §5.
4. **Termos de canais não confirmados** → antes de produção, ler termos de cada programa dentro do painel e registrar em `MARKETPLACES.md` (tarefa sua, eu preparo o checklist).

## 4. Estratégias de coleta comparadas

| Estratégia | Custo | Robustez | Risco legal | Recomendação |
|---|---|---|---|---|
| **APIs oficiais** (Shopee/AliExpress hot products, campanhas, busca por categoria) | baixo | alta | baixo | **Núcleo do MVP** |
| **Watchlist** (catálogo de produtos acompanhados, re-consultados via API) | baixo | alta | baixo | **MVP** — gera o histórico que o Deal Score precisa |
| **Curadoria manual assistida** (você/bot cola URL) | seu tempo | alta | baixo | Pós-MVP (Amazon/ML) |
| **Agregadores** (Pelando etc.) | médio | baixa (HTML muda, bloqueio) | Promobit proíbe; Pelando cinzento | **Fora do MVP**; interface pronta para plugar depois |
| Scraping direto de marketplaces | alto | baixa | alto | **Não fazer** |

## 5. WhatsApp — recomendação

**WAHA com engine GOWS**, self-hosted, atrás de um `Publisher` port.

- **Por que não Evolution API:** desde a v2.4.0 exige ativação em servidor de licenças externo (503 sem ativação) e tem licença Apache com condições extras. Introduz dependência de terceiro em um componente crítico.
- **Por que não Baileys direto:** exigiria sidecar Node.js mantido por nós; WAHA já é esse sidecar empacotado, REST, Apache-2.0, e desde 2026.6 todos os recursos são gratuitos.
- **Por que não Cloud API oficial:** limite de 8 participantes por grupo inviabiliza.
- **Trocar depois é barato:** o domínio só conhece `Publisher.send(channel, message) -> DeliveryResult`.

Salvaguardas: número dedicado; só grupos onde o número é admin e que estão cadastrados em `channels` com `authorized=true`; jitter entre envios; limite diário por grupo e global; janela de horário; kill switch global; modo `dry_run` default.

## 6. Arquitetura

Monólito modular Python (FastAPI só para health/admin interno + webhooks), Celery workers + Beat, Postgres, Redis, WAHA. Sem microsserviços.

```mermaid
flowchart LR
  subgraph Sources[Fontes]
    SH[Shopee API]:::ok
    AE[AliExpress API]:::ok
    AMZ[Amazon manual/Creators]:::warn
    ML[ML API + link manual]:::warn
    WL[Watchlist]
    MOCK[Mock providers]:::mock
  end
  Sources --> D[discover]
  D --> N[normalize]
  N --> V[validate]
  V --> P[(persist<br/>listing + snapshot)]
  P --> A[price analysis]
  A --> C[curate / Deal Score]
  C -->|score ≥ auto| L[affiliate link]
  C -->|zona cinza / baixa confiança| R[(review: só registrado<br/>p/ calibração)]
  L --> Q[(publication outbox)]
  Q --> PUB[publisher worker]
  PUB --> WA[WAHA → WhatsApp]
  PUB --> TG[Telegram Bot API]
  PUB --> DRY[DryRun sink]
  classDef ok fill:#d4f7d4,stroke:#2a2;
  classDef warn fill:#fff2c2,stroke:#c90;
  classDef mock fill:#eee,stroke:#999,stroke-dasharray: 4 2;
```

### Módulos (pacotes Python)

```
app/
  core/          config (pydantic-settings), logging (structlog + correlation id), db, errors
  connectors/    base.py (Protocol + Capability enum), shopee/, aliexpress/, amazon/, mercadolivre/, mock/
  discovery/     orquestra fontes por categoria/agenda; grava CollectionRun
  catalog/       normalização, matching de produto (identificadores), categorias configuráveis
  pricing/       histórico, estatísticas (mín., mediana 30/90d), preço final (frete, ICMS, cupom)
  curation/      regras de rejeição (hard gates) + Deal Score + confiança
  affiliate/     geração/validação de links por marketplace; registro de tracking/subIds
  publishing/    outbox, rate limits, janelas, templates de mensagem, Publisher port + adapters
  admin/         endpoints internos (pausa, kill switch) + alertas via bot Telegram (só saída)
  tasks/         definições Celery (finas — só chamam serviços)
```

### Contrato de conector

```python
class Capability(StrEnum):
    DISCOVER_DEALS = auto(); SEARCH = auto(); GET_ITEM = auto()
    PRICE = auto(); AVAILABILITY = auto(); COUPONS = auto(); AFFILIATE_LINK = auto()

class MarketplaceConnector(Protocol):
    marketplace: MarketplaceCode
    capabilities: frozenset[Capability]
    data_origin: Literal["real", "mock"]
    async def discover(self, category: CategoryConfig, limit: int) -> list[RawListing]: ...
    async def get_item(self, external_id: str) -> RawListing | None: ...
    async def make_affiliate_link(self, canonical_url: str, sub_ids: SubIds) -> AffiliateLinkResult: ...
```

Chamar uma capacidade não declarada é erro de programação (o orquestrador consulta `capabilities` antes). Cada conector embrulha HTTPX com timeout, retry exponencial com jitter (tenacity), token bucket em Redis por marketplace e circuit breaker simples (contador de falhas em Redis → abre por N minutos). Falha de um conector registra `IntegrationError` e não afeta os demais (tasks separadas por marketplace).

### Separação mock × real

- `data_origin` é coluna em `listings`, `price_snapshots` e `deals`; o publisher **recusa** qualquer deal `mock` quando o canal é real — checagem no código *e* `CHECK`/trigger no banco.
- Mocks usam fixtures JSON versionadas no formato do payload real de cada API (quando conhecido) e passam pelo mesmo parser — isso já testa o parser.
- `APP_ENV=local|staging|production`; em `production` mock providers não são registrados.

### Fluxo de publicação (idempotência)

```mermaid
sequenceDiagram
  participant C as curation
  participant DB as Postgres
  participant W as publisher worker
  participant G as WAHA/Telegram
  C->>DB: INSERT publication(idempotency_key, status=pending) ON CONFLICT DO NOTHING
  W->>DB: SELECT ... FOR UPDATE SKIP LOCKED (respeita janela/limites)
  W->>DB: status=sending, attempt+=1
  W->>G: send (revalida preço/link < N min antes)
  G-->>W: message_id
  W->>DB: status=sent, external_message_id
```

`idempotency_key = sha256(channel_id, listing_id, price_bucket, coupon_code)`. Retry só a partir de `pending`/`failed_retryable`; se o worker morrer em `sending`, um reaper marca como `unknown` e **não reenvia automaticamente** (WhatsApp não garante idempotência — melhor perder uma oferta que duplicar). 

## 7. Modelo de dados (proposta)

Distinção central: **Produto** (o que é: "RTX 4070 Super Asus Dual") → **Anúncio/Listing** (onde é vendido: item X do vendedor Y no marketplace Z) → **Snapshot de preço** (observação em um instante) → **Deal** (um snapshot que virou candidato a publicação, com score).

```mermaid
erDiagram
  MARKETPLACE ||--o{ LISTING : has
  MARKETPLACE ||--o{ SELLER : has
  CATEGORY ||--o{ PRODUCT : classifies
  CATEGORY ||--o{ CATEGORY : parent
  PRODUCT ||--o{ PRODUCT_IDENTIFIER : "EAN/GTIN/MPN/ASIN"
  PRODUCT ||--o{ LISTING : "0..n (match opcional)"
  SELLER ||--o{ LISTING : sells
  LISTING ||--o{ PRICE_SNAPSHOT : observed
  LISTING ||--o{ COUPON : "aplicável"
  PRICE_SNAPSHOT ||--o| DEAL : "vira candidato"
  DEAL ||--|| DEAL_SCORE : "breakdown"
  DEAL ||--o{ AFFILIATE_LINK : "por canal/subId"
  DEAL ||--o{ PUBLICATION : published
  CHANNEL ||--o{ PUBLICATION : receives
  COLLECTION_RUN ||--o{ PRICE_SNAPSHOT : produced
  COLLECTION_RUN ||--o{ INTEGRATION_ERROR : logged
  WATCHLIST_ITEM }o--|| LISTING : tracks
```

Campos-chave (resumo):

- `listing`: `marketplace_id, external_id (UNIQUE por marketplace), canonical_url, title, seller_id, product_id NULL, category_id, data_origin, first_seen_at, last_seen_at`.
- `product_identifier`: `(type, value) UNIQUE` — tipos `ean, gtin, mpn, asin, mlb_catalog, shopee_item, ae_product, sku`. Matching no MVP: só por identificador forte (EAN/GTIN/ASIN/MPN+marca). Sem fuzzy (porta aberta para IA depois).
- `price_snapshot` (append-only): `listing_id, observed_at, list_price, price, price_with_coupon, shipping_cost, estimated_taxes, final_price, currency, installments JSONB, available, stock_hint, rating, rating_count, sold_count, source (api|manual|mock), collection_run_id, raw JSONB (TTL)`. Índice `(listing_id, observed_at DESC)`. Particionamento mensal só se passar de ~10M linhas.
- `deal`: `snapshot_id, status (candidate|rejected|review|approved|published|expired), rejection_reasons TEXT[], score, confidence, scoring_version`.
- `deal_score`: componentes individuais + pesos usados (JSONB) — reprodutibilidade e auditoria.
- `affiliate_link`: `deal_id, channel_id, url, short_url, tracking_id, sub_ids JSONB, generated_by (api|manual), validated_at, status`.
- `channel`: `type (whatsapp_group|telegram_channel|dry_run), external_id, authorized BOOL, daily_limit, min_interval_s, active_hours, paused BOOL`.
- `publication`: `deal_id, channel_id, idempotency_key UNIQUE, status, attempts, external_message_id, sent_at, error`.
- `category`: árvore + `config JSONB` (palavras-chave, IDs de categoria por marketplace, preço mínimo de sanidade, pesos específicos). Editável por SQL/admin, sem deploy.
- **Retenção:** `retention_policy` por marketplace (dias para `raw` e para snapshots). Ex.: Amazon 1 dia de preço exibível (hipótese até ler os termos), demais 365 dias agregados.

## 8. Curadoria e Deal Score

**Etapa 1 — hard gates (rejeição com motivo):** indisponível; preço não validado há > N min; link inválido; `data_origin=mock` em canal real; categoria fora do escopo; heurística de acessório (título contém "capa", "película", "suporte" para categoria smartphone etc. — lista configurável); preço abaixo do piso de sanidade da categoria; vendedor abaixo de reputação mínima; cupom expirado.

**Etapa 2 — score 0–100** = soma ponderada de componentes normalizados 0–1:

| Componente | Exemplo de cálculo | Peso inicial |
|---|---|---|
| Desconto vs. mediana 30/90d (preço final) | `clamp((mediana - final) / mediana / 0.30)` | 30 |
| Proximidade do menor preço histórico | 1 se ≤ mínimo; decai linear até +15% | 20 |
| Comparação com outros listings do mesmo produto | rank do preço final entre equivalentes | 15 |
| Reputação do vendedor / loja oficial | por marketplace | 10 |
| Avaliação e volume (`rating × log(count)`) | Bayesiano com prior por categoria | 10 |
| Relevância da categoria/produto | config por categoria | 10 |
| Frete/condições (frete grátis, Full, Prime) | | 5 |

**Confiança (0–1), separada do score**: dias de histórico, nº de snapshots, fonte (api > manual), frescor. Decisão: `auto` se `score ≥ 80 e confidence ≥ 0.7`; `review` se `score ≥ 60` ou confiança baixa; senão rejeita. Sem histórico → confiança baixa → **nunca auto** (no MVP: registrada, não publicada), em vez de score inflado pelo "De/Por" do marketplace.

**Preço final** = `price_with_coupon (se cupom público e válido) + shipping (CEP de referência configurável) + estimated_taxes (internacional: ICMS configurável por UF; II conforme faixa)`. Descontos condicionais (só app, só novos usuários, só Pix) entram como *flags* na mensagem e **não** no preço comparável.

Pesos, limiares e listas em `config/scoring.yaml` versionado + override por categoria. `scoring_version` gravado em cada deal.

## 9. Deduplicação e anti-spam

- Mesmo listing: não republicar em um canal antes de `min_republish_hours` **a menos que** `final_price` caia ≥ X% em relação à última publicação ou surja cupom novo.
- Mesmo produto (vários listings): no máximo 1 publicação por produto por canal por janela.
- Limites por canal: intervalo mínimo + jitter, teto diário, horário ativo, pausa manual.
- Revalidação just-in-time (preço + disponibilidade + HEAD do link) imediatamente antes do envio.
- Kill switch global em Redis + flag no banco (dupla checagem).

## 10. Segurança e observabilidade (dimensionadas para 1 VPS)

- `pydantic-settings` com validação na subida; segredos só em `.env` (fora do git) — `.env.example` documentado.
- **SSRF:** toda URL externa passa por allowlist de domínios por marketplace, resolução DNS bloqueando IPs privados, sem seguir redirect para fora da allowlist.
- Logs JSON (structlog) com `correlation_id` propagado em headers Celery.
- Métricas: tabela `metrics_daily` + contadores derivados de `deal`, `publication`, `integration_error` (consultas SQL). **Sem Prometheus/Grafana no MVP**; Flower para filas. Alertas (falha de conector, WAHA desconectado, kill switch) vão para o bot Telegram admin.
- Backup: `pg_dump` diário comprimido + envio para storage S3-compatível barato (Backblaze B2/Cloudflare R2), retenção 14 dias, restore testado no roteiro.

## 11. Custos estimados (mensal)

| Item | Estimativa |
|---|---|
| VPS 2 vCPU / 4 GB (Hetzner CX22 ou similar BR) | R$ 30–60 |
| Chip pré-pago dedicado ao WhatsApp | R$ 15–25 |
| Backup em object storage (< 10 GB) | R$ 0–5 |
| Domínio (opcional) | R$ 4 |
| APIs de marketplaces / WAHA / Telegram | R$ 0 |
| **Total** | **≈ R$ 50–95** |

Memória estimada: Postgres 512 MB, Redis 128 MB, 2 workers Celery ~400 MB, WAHA/GOWS ~150 MB, API ~150 MB → cabe em 4 GB com folga.

## 12. Roadmap

| Fase | Entrega | Critério de pronto |
|---|---|---|
| 0 | Esqueleto, Docker Compose, config validada, CI de testes, logging | `docker compose up` + health check verde |
| 1 | Schema + Alembic, seeds de categorias e marketplaces | migrations sobem/descem; testes de modelo |
| 2 | Contratos de conectores + mocks dos 4 marketplaces com fixtures (Amazon/ML só mock) | testes de contrato passam para mocks |
| 3 | Normalização, persistência, histórico de preços | pipeline mock grava listings/snapshots |
| 4 | Curadoria (gates + score + confiança) | testes table-driven de score; motivos de rejeição |
| 5 | Dedup, outbox, templates, `DryRunPublisher` | pipeline ponta a ponta em dry-run, sem duplicatas sob retry |
| 6 | Publishers reais: WAHA (WhatsApp) e Telegram Bot API, alertas operacionais, kill switch | envio real só para grupo/canal privado de teste, com deal marcado como teste |
| 7 | Conectores reais Shopee e AliExpress, desligados por feature flag; ativação só valida schema contra fixtures | com flag off tudo continua verde; com flag on + credencial, modo **shadow** |
| 8 | Deploy VPS (Docker Compose), backup + restore testado, runbook | restore testado |
| 9 | Shadow 1–2 semanas → calibrar limiares → ligar auto-publicação | decisão sua com base nos números |

Fases 0–8 não dependem de credenciais. Pós-MVP: Amazon (manual → Creators API), Mercado Livre (link via bot), agregadores.

## 13. O que fica para o implementador decidir

Nomes de tabelas/colunas finais, layout exato de pastas, escolha entre `tenacity` vs retry nativo do Celery por chamada, formato das fixtures.

**Calls feitos por mim (corrija se discordar):**
- Fixtures da Shopee/AliExpress são escritas a partir das fontes de terceiros listadas em RESEARCH e marcadas `schema_status: unverified`; serão corrigidas quando o conector real rodar a primeira vez.
- Zona 60–79 e baixa confiança **não publica** no MVP: fica registrada para calibrar os limiares. Sem fila de revisão humana.
- Telegram tem dois papéis: canal público de ofertas e bot de alertas para você (só saída). Sem comandos interativos no MVP.
- Cadência inicial: descoberta por categoria a cada 30 min, watchlist a cada 2 h, tudo configurável.
- Preço final internacional: UF de referência `SP` (ICMS 18% configurável), CEP de referência configurável.
- Imagem da oferta: URL da imagem vinda da API, baixada com proteção SSRF e enviada como mídia.
- Hospedagem não afeta o código (Docker Compose); decide-se na fase 8.

## 14. Decisões que precisam da sua aprovação

### Já decididas (2026-11-27)

- **Stack:** Python (FastAPI, Celery, Postgres, Redis), conforme §6.
- **Canais:** WhatsApp (WAHA, não oficial, risco aceito) **e** Telegram desde o MVP.
- **Credenciais:** Shopee Open API **aprovada**; AliExpress **em análise**; Amazon/ML pendentes.
- **Conectores:** contrato definido agora; schema de cada API validado quando a credencial for usada pela primeira vez (não bloqueia o desenvolvimento).
- **Escopo MVP:** reais só Shopee + AliExpress; Amazon/ML como mocks; **independente de credenciais**.
- **Agregadores:** fora do MVP (Promobit excluído pelos termos).
- **Modo shadow:** obrigatório antes de auto-publicação (proposto por mim).

### Pendências sem impacto no código

- Hospedagem (BR vs. exterior) — decidir na fase 8.
- Checklist de termos dos programas (leitura logada no painel) — antes do primeiro envio real.
