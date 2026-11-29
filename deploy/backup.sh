#!/usr/bin/env bash
# Backup online do Postgres. Rode a partir da raiz do repositório.
set -euo pipefail
umask 077

if [[ $# != 1 || -z $1 ]]; then
  echo "Uso: $0 DIRETORIO_BACKUP" >&2
  exit 2
fi

backup_dir=$1
mkdir -p -- "$backup_dir"
archive="$backup_dir/zapofertas-$(date -u +%Y%m%dT%H%M%SZ).dump"
tmp=$(mktemp "$backup_dir/.zapofertas-XXXXXXXX")
trap 'rm -f -- "$tmp"' EXIT

docker compose exec -T postgres sh -ec '
  exec pg_dump --no-password --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
    --format=custom --compress=6
' > "$tmp"
docker compose exec -T postgres pg_restore --list < "$tmp" > /dev/null

# Publica o arquivo completo de uma vez, recusando sobrescrever um backup concorrente.
ln -- "$tmp" "$archive"
if [[ -n ${BACKUP_S3_URI:-} ]]; then
  case "$BACKUP_S3_URI" in
    s3://?*) aws s3 cp "$archive" "${BACKUP_S3_URI%/}/${archive##*/}" --only-show-errors ;;
    *) echo "BACKUP_S3_URI precisa começar por s3:// e conter o bucket." >&2; exit 2 ;;
  esac
fi

find "$backup_dir" -maxdepth 1 -type f -name 'zapofertas-????????T??????Z.dump' -mtime +13 -delete
printf 'Backup verificado: %s\n' "$archive"
