# ZapOfertas — fases 6–9 Implementation Plan

> **For agentic workers:** use superpowers:subagent-driven-development or superpowers:executing-plans.

**Goal:** Implementar a entrega real, os conectores do MVP, o deploy recuperável e a observação anterior à ativação.

**Architecture:** Os adaptadores entram pelo contrato Publisher e pelo registry de conectores. A configuração mantém dry-run como padrão. Shadow coleta e avalia com publicação bloqueada. Backup e restauração operam sobre PostgreSQL e storage compatível com S3.

**Tech Stack:** FastAPI, Celery, PostgreSQL, Redis, HTTPX, WAHA, Telegram Bot API, Docker Compose.

**Spec:** [Design aprovado](../specs/2026-11-27-zapofertas-design.md).

- [x] Fase 6. Implementar Telegram Bot API, WAHA, alertas, limite global e HEAD seguro.
- [ ] Confirmar entrega em destinos privados autorizados, com oferta real verificada.
- [x] Fase 7. Implementar Shopee e AliExpress por feature flag e testar os contratos localmente.
- [ ] Confirmar schema autenticado em shadow e identificar uma fonte que comprove disponibilidade, frete e preço da variação.
- [x] Fase 8. Preparar Compose, CI, recuperação de coleta interrompida, backup e runbook. Testar restauração local.
- [ ] Aplicar em VPS autorizado, enviar backup ao bucket e restaurar no ambiente de destino.
- [x] Fase 9. Implementar relatório por janelas completas e roteiro de calibração.
- [ ] Medir 1–2 semanas reais, calibrar com evidências e obter decisão de ativação.

## Review Focus

- Uma resposta ambígua do gateway vira unknown sem reenvio.
- Shadow impede enqueue e dispatch, inclusive com DRY_RUN=false.
- Mocks e destinos de produção continuam segregados.
- As credenciais ficam fora do repositório e dos logs.
- O restore valida integridade antes da substituição de qualquer ambiente.


## Evidências operacionais

A suíte integrada passou com 773 testes no Postgres real. Ruff, formatação,
`git diff --check` e `alembic check` passaram. A revisão independente conferiu
os adaptadores, os limites da confirmação de estoque e o isolamento de rede.

O ensaio local de restauração via Compose confirmou a revisão `0007` e os 64
anúncios do banco original em um banco novo. Uma nova tentativa sobre o mesmo
destino foi recusada. A aplicação do Compose foi inspecionada com o serviço
WAHA opcional configurado para loopback. Um Compose de produção isolado
rodou com imagem-base em cache e o código atual. A migration chegou a
`0007`, o seed criou 27 registros, a API respondeu com banco e Redis
saudáveis, e o worker respondeu ao ping do Celery com o beat no ar.
Envio aos provedores, upload ao S3,
deploy externo e observação de produção dependem da configuração real.

A verificação HEAD transitória pode ser repetida antes do envio. Respostas
ambíguas após a chamada de entrega ficam como `unknown`, sem reenvio. Sem
imagem de CDN aprovada, o publisher usa texto. As respostas documentadas de
afiliados não comprovam estoque por variação. Os conectores deixam essas
ofertas indisponíveis para aprovação automática até essa validação.
