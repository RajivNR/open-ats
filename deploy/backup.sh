#!/bin/sh
# Back up an installation run with deploy/compose.yml, while it keeps running.
#
#   deploy/backup.sh [directory]        (default: deploy/backups)
#
# Each backup is a folder holding the database (database.dump), the stored
# files and openATS's own key (files.tar.gz), and checksums of both. The key
# decrypts saved mail passwords, calendar connections and two-factor secrets:
# a database restored without it loses all three. Backups hold candidates'
# personal data, so keep them as private as the server, and copy them off it.
# The newest BACKUP_KEEP (default 14) are kept and older ones deleted.
#
# Documents kept in S3 (STORAGE_BACKEND=s3) are not in files.tar.gz; back the
# bucket up with the provider's own tools.
set -eu

cd "$(dirname "$0")"
if [ -f .env ]; then
  keep=$(sed -n 's/^BACKUP_KEEP=//p' .env | tail -n 1)
fi
keep=${BACKUP_KEEP:-${keep:-14}}
root=${1:-backups}
stamp=$(date -u +%Y%m%dT%H%M%SZ)
dir="$root/ats-$stamp"

umask 077
mkdir -p "$dir"

# The database first, then the files. A document stored in between is then in
# the files but not the database, which is harmless; the other order could
# leave the database naming a file the backup does not have.
docker compose exec -T db pg_dump -U ats -d ats --format=custom > "$dir/database.dump"
docker compose exec -T app tar -C /data -czf - . > "$dir/files.tar.gz"

# A dump that cannot be listed cannot be restored.
docker compose exec -T db pg_restore --list < "$dir/database.dump" > /dev/null
(cd "$dir" && sha256sum database.dump files.tar.gz > SHA256SUMS)

echo "Backed up to $dir ($(du -sh "$dir" | cut -f1))."

# Oldest first, by the timestamp in the name.
count=$(find "$root" -mindepth 1 -maxdepth 1 -type d -name 'ats-*' | wc -l)
if [ "$count" -gt "$keep" ]; then
  find "$root" -mindepth 1 -maxdepth 1 -type d -name 'ats-*' | sort \
    | head -n "$((count - keep))" | while read -r old; do
      rm -rf "$old"
      echo "Deleted the older backup $old."
    done
fi
