# Entrega real em canais privados

A fase 6 usa a Telegram Bot API para canais e WAHA com GOWS para grupos
WhatsApp. Os dois adaptadores precisam de destinos explícitos no `.env`
e de registros autorizados no banco. O padrão é `DRY_RUN=true`, com os
destinos vazios. [Telegram Bot API](https://core.telegram.org/bots/api)
· [WAHA, grupos e permissões](https://waha.devlike.pro/docs/how-to/groups/)

## Preparar os destinos

1. No Telegram, crie um canal privado de teste e adicione o bot como
   administrador com permissão de publicar. Configure `TELEGRAM_BOT_TOKEN`
   e `TELEGRAM_CHANNEL_IDS` com uma lista JSON de IDs numéricos em strings.
2. No WhatsApp, use uma conta dedicada, conecte a sessão WAHA e torne essa
   conta administradora do grupo privado de teste. Configure `WAHA_API_KEY`,
   `WAHA_URL`, `WAHA_SESSION` e os IDs `@g.us` em `WAHA_GROUP_IDS`.
   O publisher verifica a sessão e o papel no grupo antes do envio.
3. Registre somente esses destinos. Substitua os IDs abaixo pelos privados.

   ```bash
   uv run python -m app.publishing.channels register telegram_channel -- -10012345 'Teste Telegram'
   uv run python -m app.publishing.channels register whatsapp_group '12345@g.us' 'Teste WhatsApp'
   ```

O cadastro usa limite de 10 envios por destino e intervalo de 300 segundos
por padrão. Os canais compartilham o limite diário de `config/publishing.yaml`.
Use um destino de teste separado do destino futuro de produção. A mesma
chave de idempotência vale para dry-run e entrega real no canal cadastrado.

Para incluir o WAHA no Compose, adicione `docker-compose.waha.yml` ao
`COMPOSE_FILE` do [runbook](RUNBOOK.md), configure `WAHA_IMAGE` com uma
versão GOWS apropriada à arquitetura e use `WAHA_URL=http://waha:3000` dentro
do Compose. Para WAHA em outro host, use HTTPS. Mantenha a porta 3000 em
loopback para a instalação local e configure a sessão pelo
túnel SSH. A credencial da API fica no `.env`, e a sessão autenticada fica
no volume `waha_sessions`. [Instalação do WAHA](https://waha.devlike.pro/docs/how-to/install/)
· [Engines e imagens](https://waha.devlike.pro/docs/how-to/engines/)
· [Sessões](https://waha.devlike.pro/docs/how-to/sessions/)

## Validar entrega

Na instância de teste, mantenha `LIVE_TEST_ONLY=true`. Examine uma oferta
real recém-aprovada e os seus dados, confirme que só há destinos privados
habilitados e faça um ciclo de envio com `SHADOW_MODE=false`,
`DRY_RUN=false` e o kill switch inativo. O adaptador prefixa a mensagem
com `[TESTE]`. Compare o identificador de entrega e a mensagem em
`preview --sent 1` com o conteúdo recebido. Rode o ciclo outra vez para
verificar a idempotência.

O teste depende de uma oferta real cuja disponibilidade, preço e link
tenham sido verificados. As respostas de afiliados usadas na fase 7
ainda não comprovam disponibilidade por variação. Veja
[MARKETPLACES.md](MARKETPLACES.md).

A aplicação faz HEAD no link de afiliado no momento do envio. Se um
redirecionamento sair da allowlist do marketplace ou o destino não puder
ser confirmado, a publicação falha. Erros transitórios de rede podem ser
repetidos antes de qualquer chamada de envio. Confirme o comportamento durante
o primeiro teste autenticado antes de ajustar a allowlist. Imagens são
opcionais. Configure `PUBLISHING_IMAGE_HOSTS` com os CDNs verificados.
O download fixa o IP público resolvido com verificação de TLS e limita
tamanho e tipo. Quando não há imagem elegível, o gateway usa texto.

O destino de operação em `TELEGRAM_ALERT_CHAT_ID` é separado das ofertas.
Quando configurado, o Celery verifica erros recentes de integração,
sessão do WAHA e kill switch a cada cinco minutos e limita cada categoria
de alerta a uma janela de 15 minutos. Alertas operacionais ficam ativos
em shadow quando há um destino admin configurado.
