# Fase 5 — Afiliados, deduplicação, outbox, mensagens e DryRunPublisher Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Deals `approved` viram publicações idempotentes (outbox) por canal, com link de afiliado validado, regras anti-spam/dedup, mensagem pt-BR só com dados verificados e envio via `DryRunPublisher`, provando o pipeline descoberta → curadoria → approved → enqueue → dry-run send sem duplicatas sob retry.

**Architecture:** Núcleo puro (config YAML validada, regras de dedup/janela/limites, chave de idempotência, renderização de mensagem, validação de URL) + serviços com banco: `affiliate.engine` (link via conector, validação por allowlist, persistência), `publishing.outbox.enqueue` (deal e listing travados com `FOR UPDATE`, `INSERT … ON CONFLICT DO NOTHING`), `publishing.dispatcher` (claim com `FOR UPDATE SKIP LOCKED` → `sending` commitado → revalidação JIT com listing/deal travados → `Publisher.send` → `sent`/`failed_retryable`/`failed`; reaper `sending` → `unknown` sem reenvio). Publishers atrás de um `Publisher` Protocol com registry por `channel_type`; `DRY_RUN=true` força o `DryRunPublisher`. Tasks Celery finas com lock Redis; CLIs de preview, execução síncrona, kill switch, seed de canal e demonstração com histórico sintético.

**Tech Stack:** Python 3.12, SQLAlchemy 2.0 sync, Alembic (migration 0007), Pydantic 2, Redis (kill switch, locks), Celery, `zoneinfo`, pytest + fakeredis, ruff.

**Spec:** `docs/superpowers/specs/2026-11-27-zapofertas-design.md` (§5 salvaguardas, §6 fluxo de publicação/idempotência e separação mock × real, §7 `affiliate_link`/`channel`/`publication`, §9 dedup e anti-spam, §13). Contrato da fase 4: `docs/ARCHITECTURE.md` ("Contrato com a fase 5"). Interfaces reais: planos das fases 0–2, 3 e 4 (seções de desvios/correções).

## Global Constraints

- Publicar **só** deal `approved` não superado; travar listing e deal (`FOR UPDATE`, nessa ordem — a mesma da curadoria) ao enfileirar e conferir de novo que segue `approved` e é o último snapshot do listing.
- `idempotency_key = sha256("v1|channel_id|listing_id|price_bucket|coupon_code")`, `INSERT … ON CONFLICT (idempotency_key) DO NOTHING`. `price_bucket` = preço final truncado (ROUND_DOWN) a 3 algarismos significativos, string sem expoente (R$ 1.234,56 → `"1230"`, R$ 99,90 → `"99.9"`, R$ 7,49 → `"7.49"`).
- Retry só a partir de `pending`/`failed_retryable`; `sending` velho → reaper → `unknown`, **nunca** reenviado automaticamente. Exceção inesperada do publisher durante o envio → `unknown` (não se sabe se entregou).
- Nunca publicar sem `affiliate_link` `valid`; host `mock.zapofertas.invalid` só para deal `mock` **e** canal `dry_run`. Marketplace sem `Capability.AFFILIATE_LINK` → deal `expired` com motivo `affiliate_unsupported`.
- Deal `mock` nunca em canal com `type <> 'dry_run'`: checado no enqueue, de novo no dispatch e pelo trigger `publication_guard`.
- `DRY_RUN=true` → todo envio vai para o `DryRunPublisher`, qualquer que seja o tipo do canal. WhatsApp/Telegram: publisher stub que recusa (fase 6).
- Kill switch: bloqueia se `Settings.kill_switch` **ou** a flag Redis `zapofertas:kill_switch` estiver ligada; Redis indisponível = bloqueado (fail-closed). Checado antes do enqueue, antes de cada claim e de novo antes de cada envio.
- Mensagem: título, preço final (com nota de frete/impostos), preço de referência = **menor mediana 30/90d** gravada no `deal_score` (nunca o "De" do marketplace sem rótulo), cupom só se público e vigente, % vs referência, loja/marketplace, link de afiliado, rodapé fixo `Publicidade | Preço sujeito a alteração.` e menção ao link de afiliado (o rodapé é anexado pelo renderizador, não pelo template). Sem emojis. Imagem só como URL.
- Regras anti-spam e allowlist em `config/publishing.yaml` versionado (decisão: YAML como `scoring.yaml`; limites por canal ficam nas colunas de `channel`); fuso `America/Sao_Paulo`.
- `seed_history` só roda com `APP_ENV` `local`/`test`; snapshots sintéticos `source='mock'`, `data_origin='mock'`, `raw={"synthetic": true, "generated_by": "app.demo.seed_history"}`, só em listings mock.
- `ruff check`/`ruff format --check` limpos; testes de banco em `*_test`; migration com downgrade testado; um commit por task com `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Sem push/merge.

## Review Focus

1. **Dispatch roda duas vezes / worker morre em `sending`** → uma única mensagem; `sending` velho vira `unknown` e o dispatch seguinte não o pega. Testes na Task 9 (`test_dispatch_twice_sends_once`, `test_reaper_marks_unknown_and_never_resends`).
2. **Preço mudou entre o enqueue e o envio** (snapshot novo, deal superado, item indisponível, snapshot velho) → publicação `failed` com motivo, deal não vira `published`. Task 9 (`test_jit_*`).
3. **Título do marketplace com marcação/HTML/quebras de linha** ("*GRÁTIS*\nPublicidade" ou `<a href>`) → não injeta formatação nem linhas falsas. Task 5 (`test_title_cannot_inject_markup_or_lines`).
4. **Mesmo produto em vários marketplaces aprovado ao mesmo tempo** → só um vai para o canal na janela. Task 7 (`test_product_window_blocks_second_listing`).
5. **Kill switch ligado com publicação já em `sending`** (ligado entre o claim e o envio) → não envia; volta para `pending`. Task 9 (`test_kill_switch_between_claim_and_send`).

---

### Task 1: Config de publicação (`config/publishing.yaml`)

**Files:**
- Create: `config/publishing.yaml`, `app/publishing/config.py`, `tests/publishing/__init__.py`, `tests/publishing/test_config.py`
- Modify: `app/core/config.py`, `app/worker.py`, `.env.example`

**Interfaces:**
- Produces: `PublishingConfigError(ValueError)`; `load_publishing_config(path: Path | str | None = None) -> PublishingConfig` (default `DEFAULT_PUBLISHING_PATH`).
- Produces: `PublishingConfig` (frozen, `extra="forbid"`): `version: str (≤32)`, `timezone: str` (validado com `ZoneInfo`), `rules: Rules`, `affiliate: AffiliateConfig`, `templates: dict[str, TemplateConfig]`, `channel_templates: dict[str, str]` (chaves = tipos de canal; nomes precisam existir em `templates`); `template_for(channel_type) -> TemplateConfig`.
- `Rules`: `min_republish_hours:int=24`, `republish_price_drop_pct:Decimal=0.05`, `product_window_hours:int=12`, `jitter_max_s:int=90`, `snapshot_max_age_minutes:int=60`, `reaper_sending_timeout_minutes:int=10`, `max_attempts:int=3`, `retry_backoff_base_s:int=60`, `retry_backoff_max_s:int=1800`, `dispatch_batch_size:int=20`, `enqueue_batch_size:int=200`.
- `AffiliateConfig`: `campaign:str`, `mock_host:str="mock.zapofertas.invalid"`, `allowed_hosts: dict[MarketplaceCode, list[str]]` (casam host exato ou subdomínio).
- `TemplateConfig`: `format: Literal["whatsapp","telegram_html","plain"]`, `lines: list[str]`; validação: só campos de `TEMPLATE_FIELDS` (sem `.`/`[`/conversão), `{affiliate_link}` obrigatório em alguma linha.
- `Settings.publishing_config_path: Path`, `publishing_enqueue_interval_s:int=300 (≥30)`, `publishing_dispatch_interval_s:int=30 (≥5)`, `publishing_reap_interval_s:int=300 (≥30)`.

- [x] **Step 1: testes que falham** — `test_default_file_loads` (versão, regras default, templates `default`/`telegram`, `channel_templates` cobre os 3 tipos); `test_float_rejected`; `test_unknown_field_in_template_rejected` (`{title.upper}` e `{nope}`); `test_template_requires_affiliate_link`; `test_channel_template_must_exist`; `test_bad_timezone_rejected`; `test_settings_defaults`.
- [x] **Step 2:** FAIL (ImportError). **Step 3:** implementar; worker carrega no import. **Step 4:** PASS + ruff.
- [x] **Step 5:** commit `feat(publishing): config de publicação versionada e validada`.

### Task 2: Kill switch (Settings + Redis) e CLI

**Files:**
- Create: `app/publishing/killswitch.py`, `tests/publishing/test_killswitch.py`

**Interfaces:**
- Produces: `KILL_SWITCH_KEY = "zapofertas:kill_switch"`; `set_kill_switch(redis, on: bool, *, reason: str | None = None, now: datetime | None = None) -> None` (on → `SET` JSON `{"on": true, "at": iso, "reason": ...}`; off → `DEL`); `KillSwitchStatus(settings_flag: bool, redis_flag: bool | None, active: bool, detail: dict | None)` com `redis_flag=None` = Redis indisponível; `kill_switch_status(settings, redis) -> KillSwitchStatus`; `is_publishing_blocked(settings, redis) -> bool` (fail-closed); `main(argv, *, settings=None, redis=None) -> int` (`on|off|status`, `--reason`; exit 0, 2 em erro de uso ou Redis fora em `on`/`off`).

- [x] **Step 1: testes** com `fakeredis`: off por default; Redis on bloqueia; Settings on bloqueia mesmo com Redis off; Redis com erro (`ConnectionError`) → `active=True, redis_flag=None`; CLI `on --reason teste` / `status` imprime `ATIVO` e motivo / `off`.
- [x] **Step 2–4:** FAIL → implementar → PASS + ruff.
- [x] **Step 5:** commit `feat(publishing): kill switch com dupla checagem e CLI`.

### Task 3: Migration 0007 (outbox enriquecido, cupom e condições no snapshot)

**Files:**
- Create: `migrations/versions/0007_publishing_outbox.py`, `tests/db/test_migration_0007.py`
- Modify: `app/publishing/models.py`, `app/pricing/models.py`, `app/connectors/base.py` (`RawListing.conditions`), `app/catalog/normalize.py`, `tests/db/test_normalize.py`

**Interfaces:**
- `price_snapshot.coupon_code VARCHAR(64) NULL` (código do cupom **aplicado**; só quando `price_with_coupon` não é nulo) e `price_snapshot.conditions TEXT[] NOT NULL DEFAULT '{}'`.
- `RawListing.conditions: tuple[Condition, ...] = ()` com `Condition = Literal["app_only","pix","new_users","members"]` (descontos condicionais viram flag na mensagem, nunca preço — design §8). Mocks não preenchem.
- `publication`: `listing_id INT NOT NULL FK listing` (backfill pelo deal), `product_id INT NULL FK product ON DELETE SET NULL`, `affiliate_link_id INT NULL FK affiliate_link ON DELETE SET NULL`, `final_price NUMERIC(12,2) NULL`, `price_bucket VARCHAR(32) NULL`, `coupon_code VARCHAR(64) NULL`, `message TEXT NULL` (texto efetivamente enviado), `dry_run BOOL NULL`, `created_at timestamptz NOT NULL DEFAULT now()`, `last_attempt_at timestamptz NULL`; CHECK `attempts >= 0`; índices `(channel_id, listing_id, created_at)`, `(channel_id, product_id, created_at)`, `(status, scheduled_at)`, `(channel_id, last_attempt_at)`.

- [x] **Step 1: testes** — `test_downgrade_upgrade_0007` (downgrade para 0006 remove colunas; upgrade volta; publicação pré-existente ganha `listing_id` do deal no upgrade); `test_normalize_records_applied_coupon_code` e `test_normalize_no_coupon_code_when_not_applied`; `test_conditions_persisted`.
- [x] **Step 2–4:** FAIL → implementar → PASS; `alembic check` limpo.
- [x] **Step 5:** commit `feat(publishing): migration 0007 do outbox e cupom aplicado no snapshot`.

### Task 4: Motor de afiliados

**Files:**
- Create: `app/affiliate/engine.py`, `tests/affiliate/__init__.py`, `tests/affiliate/test_engine.py`, `tests/db/test_affiliate_engine.py`

**Interfaces:**
- Produces: `validate_affiliate_url(url: str, *, marketplace: str, data_origin: str, channel_type: str, cfg: AffiliateConfig) -> str | None` (None = válido; senão código: `not_https`, `userinfo`, `bad_port`, `mock_host_not_allowed`, `host_not_allowed`).
- Produces: `ChannelRef(id: int, type: str)`; `LinkOutcome(ok, reason, retryable, url, short_url, tracking_id, sub_ids: list[str], generated_by)` com `public_url` (short_url ou url).
- Produces: `generate_affiliate_link(connector: MarketplaceConnector | None, *, canonical_url, marketplace, data_origin, channel: ChannelRef, deal_id: int, cfg) -> LinkOutcome` — sem conector/capability → `affiliate_unsupported` (não retryable); exceção do conector → `affiliate_link_failed` (retryable); URL ou short_url inválida → `affiliate_link_invalid`. `SubIds(channel=f"ch{channel.id}", campaign=cfg.campaign, deal_id=deal_id)`.
- Produces: `persist_affiliate_link(session, outcome, *, deal_id, channel_id, now) -> AffiliateLink` (`status` `valid` com `validated_at=now` ou `invalid`); `find_link(session, deal_id, channel_id) -> AffiliateLink | None` (mais recente).

- [x] **Step 1: testes** — table-driven de `validate_affiliate_url` (https shopee ok, subdomínio ok, `evilshopee.com.br` recusado, http, userinfo, porta, mock host em canal real/deal real recusado, mock host em dry_run+mock ok); `generate` com MercadoLivreMock (sem capability), conector que levanta, conector que devolve host fora da allowlist, ShopeeMock ok com sub_ids `["ch7","zapofertas","42"]`; banco: persistência válida/inválida.
- [x] **Step 2–4:** FAIL → implementar → PASS + ruff.
- [x] **Step 5:** commit `feat(affiliate): geração e validação de link de afiliado por marketplace`.

### Task 5: Mensagem (template, escaping, dados verificados)

**Files:**
- Create: `app/publishing/message.py`, `tests/publishing/test_message.py`, `tests/db/test_message_data.py`

**Interfaces:**
- Produces: `MessageData` (frozen): `title, marketplace_name, seller_name|None, final_price: Decimal, shipping_cost|None, estimated_taxes|None, reference_price|None, reference_window_days: int|None, coupon_code|None, conditions: tuple[str,...], affiliate_url: str, image_url|None, list_price|None`.
- Produces: `RenderedMessage(text: str, image_url: str | None)`; `render_message(data: MessageData, template: TemplateConfig) -> RenderedMessage`; `format_brl(Decimal) -> str` (`R$ 1.234,56`); `FOOTER_LINES = ("Link de afiliado: podemos receber comissão por compras feitas por ele.", "Publicidade | Preço sujeito a alteração.")`; `TEMPLATE_FIELDS`.
- Regras: linha com algum campo vazio/None é omitida; linhas em branco consecutivas colapsam; rodapé sempre anexado. Campos externos (título, vendedor, cupom) saneados: controle/quebras → espaço, espaços colapsados, título ≤ 150 chars com `…`; escaping por formato: `whatsapp` remove `*_~\``, `telegram_html` → `html.escape`, `plain` nada. `discount_pct` = `floor((ref − final)/ref × 100)` exibido como `23%` só se ≥ 1. `price_note`: impostos estimados → "inclui impostos de importação estimados"; frete `None` → "frete não incluso"; 0 → "frete grátis"; > 0 → "frete incluso". Condições → rótulos (`app_only` "só no app", `pix` "pagamento via Pix", `new_users` "só para novos usuários", `members` "só para membros/assinantes").
- Produces: `load_message_data(session, *, deal_id: int, affiliate_url: str, now: datetime) -> MessageData` — referência = menor entre `inputs.median_30d`/`median_90d` do `deal_score` (janela 30 ou 90); cupom só se `snapshot.coupon_code` e `find_public_coupon(..., data_origin=deal.data_origin)` vigente em `now`.

- [x] **Step 1: testes** — mensagem completa (todas as linhas e rodapé, valores pt-BR); `test_missing_coupon_and_image`; `test_no_reference_drops_lines`; `test_title_cannot_inject_markup_or_lines` (whatsapp e telegram_html); `test_list_price_only_when_template_labels_it`; `test_footer_always_present_even_if_template_omits`; banco: referência = menor mediana, cupom expirado não aparece, cupom de outra origem não aparece.
- [x] **Step 2–4:** FAIL → implementar → PASS + ruff.
- [x] **Step 5:** commit `feat(publishing): templates de mensagem pt-BR com escaping e dados verificados`.

### Task 6: Regras puras (bucket, chave, janela, limites, republicação)

**Files:**
- Create: `app/publishing/rules.py`, `app/publishing/reasons.py`, `tests/publishing/test_rules.py`

**Interfaces:**
- Produces: `PublishReason(StrEnum)`: `kill_switch, channel_paused, channel_unauthorized, outside_active_hours, invalid_active_hours, daily_limit, min_interval, mock_on_real_channel, already_enqueued, listing_already_queued, republish_too_soon, product_recently_published, affiliate_unsupported, affiliate_link_failed, affiliate_link_invalid, deal_not_approved, deal_superseded, snapshot_stale, unavailable, link_invalid, publisher_refused, publisher_error, max_attempts, reaped_unknown, no_final_price`.
- Produces: `price_bucket(final_price: Decimal) -> str`; `idempotency_key(channel_id, listing_id, bucket, coupon_code) -> str` (cupom `strip().upper()`, vazio se None; hex 64).
- Produces: `ActiveHours(start: time, end: time, tz: ZoneInfo) | None`; `parse_active_hours(raw: Mapping, default_tz: str) -> ActiveHours | None` (`{}` → None = sempre; `start == end` ou formato ruim → `ValueError`); `within_active_hours(ah, now) -> bool` (fim exclusivo; `end < start` atravessa meia-noite); `local_day_start(now, tz) -> datetime` (UTC).
- Produces: `jitter_s(publication_id: int, max_s: int) -> int` (determinístico via sha256); `next_send_at(last_attempt_at, last_publication_id, min_interval_s, jitter_max_s) -> datetime | None`.
- Produces: `LastPublication(at, final_price, coupon_code, status)`; `republish_decision(last, *, final_price, coupon_code, now, rules) -> PublishReason | None` (None = pode): fila ativa (`pending/sending/failed_retryable`) → `listing_already_queued`; ≥ `min_republish_hours` → ok; queda ≥ `republish_price_drop_pct` → ok; cupom novo não nulo ≠ anterior → ok; senão `republish_too_soon`.
- Produces: `retry_delay_s(attempts, base, max_s) = min(base·2^(attempts−1), max_s)`.

- [x] **Step 1: testes table-driven** — buckets (`1234.56→1230`, `99.90→99.9`, `7.49→7.49`, `1000→1000`, `0.05→0.05`, `12345.67→12300`); chave estável, muda com cupom/canal/bucket, cupom normalizado; janelas (diurna, noturna, limites, tz), `start==end` erro; jitter estável e ≤ max; republicação (cada ramo); backoff.
- [x] **Step 2–4:** FAIL → implementar → PASS + ruff.
- [x] **Step 5:** commit `feat(publishing): regras puras de dedup, janela, limites e idempotência`.

### Task 7: Enfileiramento (outbox)

**Files:**
- Create: `app/publishing/outbox.py`, `tests/db/publishing_helpers.py`, `tests/db/test_outbox.py`

**Interfaces:**
- Consumes: Tasks 1, 4, 6.
- Produces: `EnqueueReport(created: int, expired_deals: int, skipped: Counter[str], planned: list[PlannedPublication])`; `PlannedPublication(deal_id, channel_id, channel_type, listing_id, idempotency_key, affiliate_url)`.
- Produces: `enqueue(session_factory, *, registry: Mapping[str, MarketplaceConnector], cfg: PublishingConfig, blocked: bool, now: datetime, plan: bool = False) -> EnqueueReport`.
- Fluxo: `blocked` → `skipped["kill_switch"]`. Canais: `authorized` e não `paused` (os outros contam `channel_unauthorized`/`channel_paused`; `active_hours` inválido conta `invalid_active_hours`). Deals: `status='approved'` com snapshot observado há ≤ `snapshot_max_age_minutes`, por `score DESC, id`, até `enqueue_batch_size`. Por deal, transação própria: `FOR UPDATE` no listing e no deal; segue `approved` e é o último snapshot do listing (senão `deal_not_approved`/`deal_superseded`); conector sem `AFFILIATE_LINK` → deal `expired` + `affiliate_unsupported`. Por canal: mock em canal real → `mock_on_real_channel`; chave já existe → `already_enqueued`; última publicação do listing no canal → `republish_decision`; outra publicação do mesmo `product_id` no canal (status ≠ `failed`) criada há < `product_window_hours` → `product_recently_published`; publicações do canal criadas desde o início do dia local (status ≠ `failed`) ≥ `daily_limit` → `daily_limit`; link: reaproveita `valid` do (deal, canal); `invalid` já registrado → `affiliate_link_invalid`; senão gera e persiste; insere `Publication(status='pending', scheduled_at=now, ...)` com `ON CONFLICT DO NOTHING`. `plan=True`: nada é gravado (rollback), links gerados só em memória, resultado em `planned`.

- [x] **Step 1: testes** — `test_enqueue_creates_one_per_channel`; `test_enqueue_twice_is_idempotent`; `test_mock_deal_skips_real_channel`; `test_paused_and_unauthorized_channels_skipped`; `test_republish_rules` (dentro de 24 h bloqueia; queda de 5% libera; cupom novo libera); `test_product_window_blocks_second_listing`; `test_daily_limit_blocks_enqueue`; `test_unsupported_marketplace_expires_deal`; `test_invalid_link_blocks_and_is_recorded_once`; `test_superseded_or_review_deal_not_enqueued`; `test_stale_approved_not_enqueued`; `test_kill_switch_blocks_enqueue`; `test_plan_mode_writes_nothing`.
- [x] **Step 2–4:** FAIL → implementar → PASS + ruff.
- [x] **Step 5:** commit `feat(publishing): enfileiramento idempotente com dedup e anti-spam`.

### Task 8: Publisher port, DryRunPublisher e registry

**Files:**
- Create: `app/publishing/publishers.py`, `tests/publishing/test_publishers.py`

**Interfaces:**
- Produces: `ChannelTarget(id, type, external_id, name)`; `OutgoingMessage(publication_id, idempotency_key, text, image_url, link_url, data_origin)`; `DeliveryResult(ok: bool, external_message_id: str | None = None, retryable: bool = False, error: str | None = None)`.
- Produces: `Publisher(Protocol)`: `is_dry_run: bool`; `send(channel: ChannelTarget, message: OutgoingMessage) -> DeliveryResult`. Contrato: `retryable=True` só quando o publisher tem certeza de que nada foi entregue; exceção = estado desconhecido.
- Produces: `DryRunPublisher` (log `dry_run_message` com canal, publicação, texto e imagem; guarda em `self.sent`; id `dryrun-<publication_id>-<hex12>`); `RefusingPublisher(channel_type)` (recusa, `retryable=False`, erro "publisher <tipo> não implementado (fase 6)"); `PublisherRegistry(publishers=None, dry_run=None)` com `register(channel_type, publisher)` e `resolve(channel_type, *, dry_run: bool) -> Publisher`; `build_publisher_registry() -> PublisherRegistry` (whatsapp/telegram → `RefusingPublisher`).

- [x] **Step 1: testes** — dry_run força DryRun para whatsapp; canal `dry_run` sempre DryRun mesmo com `dry_run=False`; whatsapp real → recusa; `register` substitui; DryRun loga e acumula.
- [x] **Step 2–4:** FAIL → implementar → PASS + ruff.
- [x] **Step 5:** commit `feat(publishing): Publisher port, DryRunPublisher e registry por tipo de canal`.

### Task 9: Dispatcher (claim, JIT, envio) e reaper

**Files:**
- Create: `app/publishing/dispatcher.py`, `tests/db/test_dispatcher.py`

**Interfaces:**
- Consumes: Tasks 4–8.
- Produces: `DispatchReport(sent, failed, retry, unknown, skipped: Counter[str])`; `dispatch(session_factory, *, publishers: PublisherRegistry, cfg, dry_run: bool, is_blocked: Callable[[], bool], now: Callable[[], datetime] = utcnow) -> DispatchReport`; `reap(session_factory, *, cfg, now: datetime) -> int`.
- Claim (transação 1): kill switch → para. Próxima `publication` `pending`/`failed_retryable` com `scheduled_at ≤ now`, canal autorizado e não pausado, fora dos canais já bloqueados nesta rodada, `ORDER BY scheduled_at, id FOR UPDATE OF publication SKIP LOCKED LIMIT 1`; trava o canal (`FOR UPDATE SKIP LOCKED`; ocupado → bloqueia o canal na rodada); janela (`outside_active_hours`), limite diário (`sent/sending/unknown` com `last_attempt_at` ≥ início do dia local), intervalo (`next_send_at` com a última tentativa do canal) → bloqueia o canal na rodada sem tocar a publicação. Senão `sending`, `attempts+1`, `last_attempt_at=now`; commit.
- Entrega (transação 2): `FOR UPDATE` em listing, deal e publicação. Kill switch ligado → volta a `pending` (`last_error='kill_switch'`). JIT: deal `approved`/`published` (`deal_not_approved`), último snapshot do listing (`deal_superseded`), snapshot ≤ `snapshot_max_age_minutes` (`snapshot_stale`), disponível (`unavailable`), mock × canal real (`mock_on_real_channel`), link `valid` e revalidado (`link_invalid`) → `failed` com o motivo. Renderiza (`load_message_data` + template do canal), resolve o publisher, envia. `ok` → `sent`, `external_message_id`, `sent_at`, `message`, `dry_run`; deal `approved` → `published`. Recusa retryable e `attempts < max_attempts` → `failed_retryable` com `scheduled_at = now + retry_delay_s`; retryable no limite → `failed` (`max_attempts`); não retryable → `failed` (`publisher_refused: …`); exceção → `unknown` (`publisher_error: …`). Commit.
- Reaper: `sending` com `last_attempt_at < now − reaper_sending_timeout_minutes` → `unknown` (`reaped_unknown`), via `FOR UPDATE SKIP LOCKED` (não toca a linha de um envio em andamento).

- [x] **Step 1: testes** — `test_dispatch_sends_and_publishes_deal` (mensagem gravada com rodapé, `dry_run=True`, deal `published`); `test_dispatch_twice_sends_once`; `test_reaper_marks_unknown_and_never_resends`; `test_reaper_ignores_recent_sending`; `test_jit_superseded`, `test_jit_stale`, `test_jit_unavailable`, `test_jit_link_invalid`, `test_jit_deal_expired`; `test_dry_run_forces_dryrun_for_real_channel` (deal real em canal whatsapp com DRY_RUN=true → DryRun); `test_real_channel_without_dry_run_is_refused` (DRY_RUN=false → stub recusa → `failed`); `test_mock_on_real_channel_blocked_in_code` (checagem do dispatcher, chamada direta da função de JIT); `test_retryable_backoff_then_max_attempts`; `test_publisher_exception_is_unknown`; `test_min_interval_and_jitter`; `test_daily_limit_at_dispatch`; `test_outside_active_hours_waits`; `test_kill_switch_blocks_dispatch`; `test_kill_switch_between_claim_and_send`.
- [x] **Step 2–4:** FAIL → implementar → PASS + ruff.
- [x] **Step 5:** commit `feat(publishing): dispatcher com revalidação JIT, retries e reaper`.

### Task 10: Tasks Celery e agenda

**Files:**
- Create: `app/tasks/publishing.py`
- Modify: `app/tasks/__init__.py` (`TaskDeps.publishing`, `.publishers`), `app/tasks/schedule.py`, `app/worker.py` (`include`), `tests/tasks/test_tasks.py`, `tests/tasks/test_publishing_tasks.py`

**Interfaces:**
- `publishing.enqueue` (lock `lock:publishing:enqueue`, TTL 300), `publishing.dispatch` (lock `lock:publishing:dispatch`, TTL 120), `publishing.reap` (lock `lock:publishing:reap`, TTL 120); lock ocupado → `{"status": "locked"}`. `is_publishing_blocked(settings, redis)` como kill switch. Beat: intervalos de `Settings.publishing_*_interval_s`, `expires` = intervalo; annotations com folgas abaixo do TTL.

- [x] **Step 1: testes** sem banco (serviços monkeypatched): delegação com argumentos certos, locked, kill switch passado como `blocked`, agenda com as 3 entradas.
- [x] **Step 2–4:** FAIL → implementar → PASS + ruff.
- [x] **Step 5:** commit `feat(tasks): tasks periódicas de enqueue, dispatch e reaper`.

### Task 11: CLIs (preview, run, canal dry_run)

**Files:**
- Create: `app/publishing/preview.py`, `app/publishing/run.py`, `app/publishing/channels.py`, `tests/db/test_publishing_cli.py`

**Interfaces:**
- `channels.ensure_dry_run_channel(session) -> Channel` (`type='dry_run'`, `external_id='local'`, `authorized=True`, `daily_limit=100`, `min_interval_s=0`, `active_hours={}`; idempotente); CLI `python -m app.publishing.channels seed-dry-run`.
- `preview.main(argv, *, session_factory=None, registry=None, settings=None, cfg=None) -> int`: default = plano do enqueue (sem gravar) renderizado por canal; `--pending` (fila atual), `--sent N` (mensagens gravadas). Cabeçalho com DRY_RUN e kill switch.
- `run.main(argv, ...) -> int`: `--once` → reap, enqueue, dispatch (síncrono, sem lock), imprime contadores; exit 0, 2 em uso/config inválida.

- [x] **Step 1: testes** — preview mostra mensagem completa e não grava nada; `--sent` mostra a mensagem enviada; `run --once` envia via DryRun e 2ª execução não reenvia; seed idempotente.
- [x] **Step 2–4:** FAIL → implementar → PASS + ruff.
- [x] **Step 5:** commit `feat(publishing): CLIs de preview, execução síncrona e canal dry_run`.

### Task 12: Demonstração ponta a ponta e documentação

**Files:**
- Create: `app/demo/__init__.py`, `app/demo/seed_history.py`, `tests/db/test_pipeline_e2e.py`, `tests/db/test_seed_history.py`
- Modify: `docs/ARCHITECTURE.md`, `docs/SETUP.md`, `README.md`, `.env.example`, este plano (desvios + saída real)

**Interfaces:**
- `seed_history(session, *, listing_ids: Sequence[int] | None, limit: int, days: int, count: int, markup: Decimal, now: datetime) -> list[int]` — escolhe listings mock cujo último deal está em `review` só por falta de histórico (motivos ⊆ `insufficient_history`, `insufficient_history_days`, `low_confidence`, `score_below_auto`), sem histórico sintético prévio; insere `count` snapshots espaçados em `days` dias antes do primeiro snapshot do listing, preço = último preço × `markup`; devolve os listings tocados. `main(argv)` recusa `APP_ENV` fora de `local`/`test` (exit 2).
- E2E: mocks → descoberta+curadoria → `seed_history` → nova descoberta → ≥ 1 `approved` → canal dry_run → `enqueue` → `dispatch` → publicações `sent` com rodapé, deals `published`; `dispatch`/`enqueue` de novo → nada novo.

- [x] **Step 1: testes** — `test_seed_history_refuses_production`; `test_seed_history_marks_synthetic_and_only_mock`; `test_pipeline_e2e_dry_run`.
- [x] **Step 2–4:** FAIL → implementar (ajustar `markup` default até o pipeline mock aprovar) → PASS + ruff.
- [x] **Step 5:** docs; demonstração contra o compose; colar saída aqui.
- [x] **Step 6:** commit `feat(demo): histórico sintético e prova ponta a ponta em dry-run; docs da fase 5`.

---

## Desvios do plano

- As transações de enqueue usam lock consultivo do Postgres. A prévia mantém os
  resultados simulados em savepoints da mesma transação e desfaz tudo ao final,
  de modo que a janela por produto e o limite diário consideram o lote inteiro.
- O dispatcher verifica o cupom exato e confirma que ele ainda reproduz o preço
  do snapshot. A janela por produto considera a entrega (ou tentativa incerta).
  A prévia também omite preços de ofertas com cupom inválido.
- A agenda carrega a configuração por execução. O registry é criado por lote de
  despacho, mantendo a lista de mensagens do simulador limitada a esse lote.
- As chaves de idempotência existentes continuam reservadas após falha terminal.
  Simulações com ofertas reais devem usar um canal separado antes da ativação real.

### Verificação final

A revisão independente não encontrou bloqueadores para o dry-run. A suíte com
PostgreSQL passou com 740 testes, sem skips. Ruff, formatação, `git diff --check`
e `alembic check` ficaram limpos. A implementação foi retomada pelo Codex na
tarefa 8, com revisão independente e sem push ou merge.

### Achado adiado da revisão independente

O enqueue seleciona até 200 ofertas por score antes de aplicar os filtros por
canal. Com um volume maior de ofertas elegíveis, as primeiras podem continuar
ocupando o lote mesmo quando já foram enfileiradas ou estão bloqueadas por
outra regra. Aumentar o volume exige acompanhar esse cenário e rever a seleção
dos candidatos.

### Demonstração local contra PostgreSQL e Redis do Compose

```text
Primeira descoberta: 64 anúncios, 64 snapshots, 16 produtos, 0 aprovados
Histórico sintético inserido em 21 anúncios (252 snapshots).
Segunda descoberta: 64 anúncios, 380 snapshots, 16 produtos, 17 aprovados
Planejadas=14 erros=0 puladas={}
Fila=14 expiradas=3 erros=0 puladas={}
Envios=14 falhas=0 retries=0 incertas=0 recuperadas=0 puladas={}
Fila=0 expiradas=0 erros=0 puladas={}
Envios=0 falhas=0 retries=0 incertas=0 recuperadas=0 puladas={}
```

A consulta com `preview --sent 1` confirmou a mensagem persistida com
`dry_run=True` e o rodapé obrigatório.
