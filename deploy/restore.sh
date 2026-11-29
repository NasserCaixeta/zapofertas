#!/usr/bin/env bash
# Restauração em banco novo e validação contra o schema da aplicação.
set -euo pipefail

if [[ $# != 2 || ! -r $1 || ! -s $1 || ! $2 =~ ^[a-z][a-z0-9_]*_restore$ || ${#2} -gt 63 ]]; then
  echo "Uso: $0 ARQUIVO.dump NOME_NOVO_RESTORE (ex. zapofertas_20261129_restore)" >&2
  exit 2
fi

archive=$1
target=$2
docker compose exec -T postgres pg_restore --list < "$archive" > /dev/null
docker compose exec -T postgres sh -ec '
  if [ "$1" = "$POSTGRES_DB" ]; then
    echo "O destino coincide com o banco ativo." >&2
    exit 2
  fi
  # createdb falha se o destino existe. Nenhum banco preexistente é modificado.
  exec createdb --no-password --username "$POSTGRES_USER" --template template0 -- "$1"
' restore "$target"

docker compose exec -T postgres sh -ec '
  exec pg_restore --no-password --username "$POSTGRES_USER" --dbname "$1" \
    --exit-on-error --single-transaction --no-owner --no-privileges
' restore "$target" < "$archive"

docker compose exec -T postgres sh -ec '
  exec psql --no-password --username "$POSTGRES_USER" --dbname "$1" --no-psqlrc \
    --set ON_ERROR_STOP=1 \
    --command "SELECT version_num FROM alembic_version" \
    --command "SELECT count(*) AS listings FROM listing" \
    --command "SELECT count(*) AS publications FROM publication"
' restore "$target"
printf 'Restauração validada em %s\n' "$target"
