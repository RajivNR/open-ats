"""Demo mode: a public, read-only openATS that rebuilds itself every night.

Set DEMO_MODE=true on an installation that holds nothing but demo data. Then:

- every request that would change something is refused with a plain message,
  apart from signing in and out (DemoReadOnlyMiddleware);
- the sign-in page offers the demo people, whose password is public;
- wrong passwords never lock a demo account (ats.core.auth);
- `python -m ats.demo reset` drops everything, migrates afresh and loads the
  seed data, and `python -m ats.demo schedule` does that every night at
  DEMO_RESET_HOUR_UTC, which is what deploy/demo.compose.yml runs.

Never set it on an installation with real data: the reset deletes everything.
"""

from __future__ import annotations

import datetime as dt
import logging
import os
import subprocess
import sys
import time
from pathlib import Path

import psycopg
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from ats.config import settings

log = logging.getLogger("ats.demo")

# The accounts db/seed_dev.py creates (a test keeps the two lists in step).
PASSWORD = "development-password"
PERSONAS = [
    (
        "recruiter@example.test",
        "Riley Recruiter",
        "recruiter",
        "Runs jobs: pipelines, candidates, interviews and offers.",
    ),
    (
        "hiring.manager@example.test",
        "Harper Hiring Manager",
        "hiring_manager",
        "Reviews candidates and gives feedback on their own jobs.",
    ),
    (
        "interviewer@example.test",
        "Ivy Interviewer",
        "interviewer",
        "Sees assigned interviews and writes scorecards.",
    ),
    ("dev@example.test", "Dev Recruiter", "admin", "Everything, including settings and reports."),
]

# Signing in and out are the only writes a visitor needs.
ALLOWED_WRITES = ("/api/auth/login", "/api/auth/logout")
READ_ONLY = (
    "This is a read-only demo, so changes are switched off. "
    "It resets every night; install openATS to try changing things."
)


class DemoReadOnlyMiddleware:
    """Refuse every change while DEMO_MODE is on."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (
            scope["type"] == "http"
            and settings().demo_mode
            and scope["method"] not in ("GET", "HEAD", "OPTIONS")
            and scope["path"] not in ALLOWED_WRITES
        ):
            await JSONResponse({"detail": READ_ONLY}, status_code=403)(scope, receive, send)
            return
        await self.app(scope, receive, send)


def next_reset(now: dt.datetime, hour: int) -> dt.datetime:
    at = now.replace(hour=hour, minute=0, second=0, microsecond=0)
    return at if at > now else at + dt.timedelta(days=1)


def _db_dir() -> Path:
    """db/ in a checkout; /app/db in the image (beside the migrations)."""
    configured = settings().migrations_dir
    if configured:
        return Path(configured).parent
    return Path(__file__).resolve().parents[2] / "db"


def reset(database_url: str | None = None) -> None:
    """Drop every table, migrate afresh and load the demo data. Deletes everything."""
    url = database_url or settings().database_url
    db = _db_dir()
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute("drop schema public cascade")
        conn.execute("create schema public")
    env = {**os.environ, "DATABASE_URL": url}
    for script in ("migrate.py", "seed_dev.py", "seed_demo_people.py"):
        subprocess.run([sys.executable, str(db / script)], env=env, check=True)
    with psycopg.connect(url, autocommit=True) as conn:
        # Nobody reads a demo account's mail: no sign-in alerts from it.
        conn.execute(
            "insert into security_setting (org_id, sign_in_alerts)"
            " select id, false from organization"
            " on conflict (org_id) do update set sign_in_alerts = false"
        )
    log.info("Demo data reset.")


def has_organization(url: str) -> bool:
    """False on a fresh database, migrated or not: the first start loads the demo."""
    with psycopg.connect(url) as conn:
        if conn.execute("select to_regclass('public.organization') is null").fetchone() != (False,):
            return False
        row = conn.execute("select exists (select 1 from organization)").fetchone()
    return bool(row and row[0])


def schedule() -> None:
    """Reset now if there is no organization yet, then every night at DEMO_RESET_HOUR_UTC."""
    hour = settings().demo_reset_hour_utc
    if not has_organization(settings().database_url):
        reset()
    while True:
        now = dt.datetime.now(dt.UTC)
        at = next_reset(now, hour)
        log.info("Next demo reset at %s.", at.isoformat())
        time.sleep((at - now).total_seconds())
        try:
            reset()
        except (psycopg.Error, subprocess.CalledProcessError):
            log.exception("The demo reset failed; trying again tomorrow.")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    command = sys.argv[1] if len(sys.argv) > 1 else ""
    if command == "reset":
        reset()
    elif command == "schedule":
        schedule()
    else:
        sys.exit("Usage: python -m ats.demo reset|schedule")
