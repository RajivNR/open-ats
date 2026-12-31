#!/bin/sh
# Put an installation back to a backup made by deploy/backup.sh.
#
#   deploy/restore.sh deploy/backups/ats-20261025T020000Z [--yes]
#
# Everything now in the database and the stored files is replaced by the
# backup. openATS is stopped while it happens and started again afterwards, which
# applies any migrations newer than the backup.
set -eu

cd "$(dirname "$0")"
backup=${1:?Name the backup folder to restore, for example deploy/backups/ats-20261025T020000Z}
# The folder may be given from the repository root or from deploy/.
[ -d "$backup" ] || backup=${backup#deploy/}
[ -d "$backup" ] || { echo "No backup folder at $1." >&2; exit 1; }

(cd "$backup" \
  && [ -f database.dump ] && [ -f files.tar.gz ] && [ -f SHA256SUMS ] \
  && awk '
    NF != 2 || length($1) != 64 || $1 ~ /[^[:xdigit:]]/ { bad = 1 }
    $2 != "database.dump" && $2 != "files.tar.gz" { bad = 1 }
    { seen[$2]++ }
    END { exit (bad || NR != 2 || seen["database.dump"] != 1 || seen["files.tar.gz"] != 1) }
  ' SHA256SUMS \
  && sha256sum -c --quiet SHA256SUMS) || {
  echo "The backup's checksums do not match. It is damaged or incomplete; nothing was changed." >&2
  exit 1
}

if [ "${2:-}" != "--yes" ]; then
  printf 'This replaces every record and file in openATS with the backup in %s. Type restore to go on: ' "$backup"
  read -r answer
  [ "$answer" = "restore" ] || { echo "Nothing was changed."; exit 1; }
fi

docker compose up -d --wait db
docker compose stop app

psql() { docker compose exec -T db psql -U ats -v ON_ERROR_STOP=1 -q "$@"; }
psql -d postgres -c "drop database if exists ats with (force)"
psql -d postgres -c "create database ats owner ats"
# The role the application works as is not part of a database dump, and the
# dump's grants name it, so a new server needs it first.
psql -d postgres -c "do \$\$ begin
  if not exists (select from pg_roles where rolname = 'ats_app') then
    create role ats_app nologin;
  end if;
end \$\$"
docker compose exec -T db pg_restore -U ats -d ats --exit-on-error < "$backup/database.dump"

docker compose run --rm --no-deps -T app sh -c \
  'find /data -mindepth 1 -delete && tar -C /data -xzf -' < "$backup/files.tar.gz"

docker compose up -d app
echo "Restored $backup. openATS is starting again."
