# Operação na VPS

O deploy usa Docker Compose com Postgres e Redis internos. A API continua em
`127.0.0.1:8000`. Use um túnel SSH para acessar o health check da sua máquina.
O volume do Postgres guarda o catálogo, os preços e a fila. O Redis usa AOF para
preservar as tarefas do broker e o kill switch entre recriações de container.

## Primeiro deploy e atualizações

1. Na VPS, instale Docker Engine com Compose v2.24.4 ou posterior. Use uma conta
   administrativa com SSH por chave. Mantenha os serviços internos fora das
   portas públicas do firewall. [Referência do Compose](https://docs.docker.com/reference/compose-file/merge/)
2. Faça checkout da revisão que passou pela CI. Na raiz, copie `.env.example`
   para `.env` se o arquivo ainda não existir e aplique `chmod 600 .env`.
   Defina `APP_ENV=production`, `MOCK_CONNECTORS=false`, `DRY_RUN=true` e
   `KILL_SWITCH=true`. Use uma senha exclusiva para o Postgres, por exemplo
   gerada com `openssl rand -hex 32`. O DSN do Compose é montado com
   essa senha, então use caracteres seguros para URI. Deixe desligados os
   conectores e gateways cujas credenciais ainda precisam de validação.
3. Execute, na raiz, com os dois arquivos Compose.

   ```bash
   export COMPOSE_FILE=docker-compose.yml:docker-compose.prod.yml
   docker compose config --quiet
   docker compose build
   docker compose up -d --wait postgres redis
   docker compose run --rm --no-deps api alembic upgrade head
   docker compose run --rm --no-deps api python -m app.catalog.seed
   docker compose up -d --wait api worker beat
   curl --fail --silent --show-error http://127.0.0.1:8000/health
   docker compose ps
   ```

Em atualizações, faça backup antes da migration e pare `beat`, `worker` e
`api` com `docker compose stop beat worker api` antes de migrar. Em seguida,
execute a sequência do passo 3. O volume do beat mantém uma única agenda por
instância. Deixe apenas um serviço `beat` ativo.

Para habilitar o *shadow*, mantenha `DRY_RUN=true`, valide os conectores no
ambiente de destino e siga o procedimento da fase 9. O kill switch em
`KILL_SWITCH=true` só muda após recriar worker e beat com a nova configuração.
A flag Redis atende à pausa imediata em operação.

## Backup diário

Para um backup manual, execute na raiz com o mesmo `COMPOSE_FILE` do deploy.

```bash
deploy/backup.sh /var/backups/zapofertas
```

O comando salva um dump lógico comprimido em formato custom e verifica o
índice do arquivo antes de disponibilizá-lo. O diretório deve ser controlado
pela conta do deploy. A retenção local é de 14 dias. Use credenciais do AWS CLI
configuradas para o bucket de backup e, em serviços compatíveis com S3, o
endpoint `AWS_ENDPOINT_URL` do provedor. Defina `BACKUP_S3_URI` com o bucket e
prefixo do ambiente para habilitar a cópia. Configure também uma regra de
expiração de 14 dias nesse prefixo. O script mantém o arquivo local se o upload
falhar. Guarde as configurações e os segredos do ambiente no armazenamento
seguro usado pela equipe. O dump contém apenas o banco PostgreSQL.

Exemplo de crontab para a conta do deploy. Ajuste caminhos, bucket e fuso do
host e confirme os logs após a primeira execução.

```cron
15 3 * * * cd /srv/zapofertas && COMPOSE_FILE=docker-compose.yml:docker-compose.prod.yml BACKUP_S3_URI=s3://SEU-BUCKET/zapofertas/production ./deploy/backup.sh /var/backups/zapofertas >> /var/backups/zapofertas/cron.log 2>&1
```

## Ensaio de restauração

Baixe um backup do bucket para um local acessível à conta do deploy e restaure
em um banco novo com sufixo `_restore`:

```bash
export COMPOSE_FILE=docker-compose.yml:docker-compose.prod.yml
deploy/restore.sh /var/backups/zapofertas/zapofertas-20261129T031500Z.dump zapofertas_20261129_restore
```

Use um dump da própria operação e uma instância Postgres da mesma versão
principal. O script verifica a revisão Alembic e as contagens de anúncios e
publicações. O `createdb` garante que o destino seja novo. O `pg_restore` usa
uma transação única, então uma falha preserva apenas o banco novo, vazio.
[Referência do pg_restore](https://www.postgresql.org/docs/16/app-pgrestore.html)

Para recuperar o serviço após um incidente:

1. Ative o kill switch e pare beat e worker. Em uma VPS substituta,
   inicie o Postgres e o Redis e mantenha `KILL_SWITCH=true`.
2. Restaure em banco novo e confirme revisão, contagens e uma amostra de
   ofertas. Se necessário, aplique migrations da versão que vai subir.
3. No banco restaurado, marque como `unknown` o que poderia estar em envio
   na hora do backup. O dump representa um instante anterior ao incidente.
   Compare com os canais antes de decidir sobre qualquer reenvio.

   ```sql
   UPDATE publication
   SET status = 'unknown', last_error = 'restored_from_backup'
   WHERE status IN ('pending', 'sending', 'failed_retryable');
   ```

4. Aponte `POSTGRES_DB` para o banco novo e suba os serviços com o kill switch
   ligado. Use um volume Redis limpo em uma recuperação completa para que
   tarefas antigas não entrem no ambiente restaurado. Confirme o health check,
   os logs e o relatório de curadoria antes de liberar os ciclos. Preserve o
   banco anterior durante a análise do incidente.

## Incidentes

- **Pausar entregas.** Execute
  `docker compose exec worker python -m app.publishing.killswitch on --reason incidente`.
  Confirme com o subcomando `status` e inspecione a outbox com
  `docker compose exec worker python -m app.publishing.preview --pending`.
- **Falha no health check.** Execute `docker compose ps` e consulte
  `docker compose logs --tail=100 api postgres redis`. O worker registra os
  motivos da fila e da entrega nos logs.
- **Coleta presa.** A manutenção marca execuções abandonadas como `failed`
  depois do maior TTL de coleta configurado mais cinco minutos. O processo
  registra `collection_run_abandoned` em `integration_error`. Os snapshots já
  gravados ficam no histórico.
- **Envio incerto.** Compare a publicação `unknown` com o destino. O
  dispatcher reserva a chave de idempotência e segue com ofertas novas.
