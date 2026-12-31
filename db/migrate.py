"""Migration runner.

    DATABASE_URL=postgres://... python db/migrate.py [--dry-run]

Applies every unapplied file in db/migrations, in filename order, each in its
own transaction. Files are never edited once applied: a change is a new file.
The checksum column exists to make a violation of that rule loud rather than
mysterious.
"""

from __future__ import annotations

import hashlib
import os
import sys
import time
from pathlib import Path

import psycopg

MIGRATIONS = Path(__file__).parent / "migrations"
# Session-scoped and separate from the background worker's advisory lock.
# Hold it before creating/reading the tracking table, through the last commit.
MIGRATION_LOCK = 7_302_118_466

TRACKING_TABLE = """
create table if not exists schema_migration (
    filename    text primary key,
    checksum    char(64) not null,
    applied_at  timestamptz not null default now(),
    duration_ms integer
)
"""


def main() -> int:
    dry_run = "--dry-run" in sys.argv

    url = os.environ.get("DATABASE_URL")
    if not url:
        print("DATABASE_URL is not set.", file=sys.stderr)
        return 1

    applied_count = 0

    # autocommit so each migration owns its own transaction rather than
    # inheriting one that spans the whole run.
    with psycopg.connect(url, autocommit=True) as conn:
        # Multiple replicas may start together. The second runner must read
        # migration history only after the first has finished applying it.
        # Closing the connection releases this lock on success or failure.
        conn.execute("select pg_advisory_lock(%s)", (MIGRATION_LOCK,))
        conn.execute(TRACKING_TABLE)

        applied = {
            row[0]: row[1]
            for row in conn.execute("select filename, checksum from schema_migration")
        }

        for path in sorted(MIGRATIONS.glob("*.sql")):
            sql = path.read_text(encoding="utf-8")
            checksum = hashlib.sha256(sql.encode("utf-8")).hexdigest()
            seen = applied.get(path.name)

            if seen is not None:
                if seen != checksum:
                    print(
                        f"\n{path.name} has changed since it was applied.\n"
                        "An applied migration is history. Add a new file instead "
                        "of editing this one.",
                        file=sys.stderr,
                    )
                    return 1
                continue

            if dry_run:
                print(f"would apply  {path.name}")
                applied_count += 1
                continue

            started = time.monotonic()
            try:
                with conn.transaction():
                    conn.execute(sql)
                    conn.execute(
                        "insert into schema_migration (filename, checksum, duration_ms)"
                        " values (%s, %s, %s)",
                        (path.name, checksum, int((time.monotonic() - started) * 1000)),
                    )
            except psycopg.Error as exc:
                print(f"\nfailed   {path.name}\n{exc}", file=sys.stderr)
                return 1

            elapsed = int((time.monotonic() - started) * 1000)
            print(f"applied  {path.name}  ({elapsed}ms)")
            applied_count += 1

    if applied_count == 0:
        print("up to date")
    else:
        word = "pending" if dry_run else "applied"
        print(f"\n{applied_count} migration(s) {word}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
