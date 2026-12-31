#!/bin/sh
# serve          apply pending migrations, then run openATS (the default)
# worker         run only the background work, beside a serve with RUN_WORKER=false
# migrate        apply pending migrations and stop
# create-owner   create an organization and its first owner (see db/bootstrap.py)
# demo-reset     DELETE EVERYTHING and load the demo data (see src/ats/demo.py)
# demo-scheduler run demo-reset now if empty, then nightly
# anything else  run as given, for example `sh`
set -eu

# Cloud hosts (deploy/cloud) hand over the database in parts, and their own
# public address. Turn those into what openATS reads, unless set explicitly.
if [ -z "${DATABASE_URL:-}" ] && [ -n "${PGHOST:-}" ]; then
  # libpq key=value form: quote each value, escaping backslashes and quotes.
  quote() { printf "'%s'" "$(printf '%s' "$1" | sed -e 's/\\/\\\\/g' -e "s/'/\\\\'/g")"; }
  DATABASE_URL="host=$(quote "$PGHOST") port=$(quote "${PGPORT:-5432}") user=$(quote "${PGUSER:-ats}") password=$(quote "${PGPASSWORD:-}") dbname=$(quote "${PGDATABASE:-ats}")"
  export DATABASE_URL
fi
if [ -z "${PUBLIC_BASE_URL:-}" ]; then
  if [ -n "${RENDER_EXTERNAL_URL:-}" ]; then PUBLIC_BASE_URL="$RENDER_EXTERNAL_URL"
  elif [ -n "${RAILWAY_PUBLIC_DOMAIN:-}" ]; then PUBLIC_BASE_URL="https://$RAILWAY_PUBLIC_DOMAIN"
  elif [ -n "${FLY_APP_NAME:-}" ]; then PUBLIC_BASE_URL="https://$FLY_APP_NAME.fly.dev"
  fi
  [ -z "${PUBLIC_BASE_URL:-}" ] || export PUBLIC_BASE_URL
fi

# First start on a cloud host: create the organization and its owner from the
# environment, once. Ignored after any organization exists.
first_owner() {
  if [ -n "${ATS_OWNER_EMAIL:-}" ] && [ -n "${ATS_OWNER_PASSWORD:-}" ]; then
    python /app/db/bootstrap.py --if-empty \
      --name "${ATS_ORG_NAME:-My company}" --slug "${ATS_ORG_SLUG:-my-company}" \
      --email "$ATS_OWNER_EMAIL" --full-name "${ATS_OWNER_NAME:-Owner}"
  fi
}

case "${1:-serve}" in
  serve)
    if [ "${ATS_MIGRATE_ON_START:-true}" = "true" ]; then
      python /app/db/migrate.py
      first_owner
    fi
    exec python -m ats
    ;;
  worker)
    exec python -m ats.worker
    ;;
  migrate)
    exec python /app/db/migrate.py
    ;;
  demo-reset)
    exec python -m ats.demo reset
    ;;
  demo-scheduler)
    exec python -m ats.demo schedule
    ;;
  create-owner)
    shift
    exec python /app/db/bootstrap.py "$@"
    ;;
  *)
    exec "$@"
    ;;
esac
