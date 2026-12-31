"""Shared fixtures.

Each run builds a scratch database, applies every migration to it, and drops it
afterwards. Individual tests run inside a transaction that is always rolled
back, so they see a clean schema without paying to rebuild it.
"""

from __future__ import annotations

import os
import uuid
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlparse, urlunparse

import psycopg
import pytest
from psycopg.rows import dict_row

MIGRATIONS = Path(__file__).parents[1] / "migrations"


def _with_database(url: str, name: str) -> str:
    return urlunparse(urlparse(url)._replace(path=f"/{name}"))


@contextmanager
def scratch_database():
    base = os.environ.get("DATABASE_URL")
    if not base:
        pytest.skip("DATABASE_URL is not set")

    name = f"ats_test_{os.getpid()}_{uuid.uuid4().hex[:8]}"
    with psycopg.connect(base, autocommit=True) as admin:
        admin.execute(f'create database "{name}"')

    target = _with_database(base, name)
    try:
        with psycopg.connect(target, autocommit=True) as conn:
            for path in sorted(MIGRATIONS.glob("*.sql")):
                conn.execute(path.read_text(encoding="utf-8"))
        yield target
    finally:
        with psycopg.connect(base, autocommit=True) as admin:
            admin.execute(f'drop database if exists "{name}" with (force)')


@pytest.fixture(scope="session")
def dsn():
    with scratch_database() as target:
        yield target


@pytest.fixture(scope="module")
def http_dsn():
    # HTTP requests commit; keep their records out of transaction-based tests.
    with scratch_database() as target:
        yield target


@pytest.fixture(autouse=True)
def _fresh_reports():
    # Tests change data and read the dashboard again within seconds; a cached
    # answer from an earlier test or step would hide what they check.
    from ats.api.routers.analytics import reports

    reports.clear()
    yield
    reports.clear()


@pytest.fixture
def conn(dsn: str):
    with psycopg.connect(dsn, row_factory=dict_row) as c:
        with c.transaction(force_rollback=True):
            yield c


def one(conn, sql: str, params: tuple = ()) -> dict:
    return conn.execute(sql, params).fetchone()


@pytest.fixture
def org(conn) -> dict:
    """An organization with defaults installed, one open job and one candidate."""
    o = one(conn, "insert into organization (name, slug) values ('Acme','acme') returning id")
    u = one(
        conn,
        "insert into app_user (email, full_name) values ('rec@acme.test','Recruiter')"
        " returning id",
    )
    conn.execute(
        "insert into membership (org_id, user_id, role) values (%s,%s,'recruiter')",
        (o["id"], u["id"]),
    )
    conn.execute("select install_org_defaults(%s)", (o["id"],))

    job = one(
        conn,
        "insert into job (org_id, reference, title, status, created_by, opened_at)"
        " values (%s,'ENG-001','Backend Engineer','open',%s, now()) returning id",
        (o["id"], u["id"]),
    )
    # No manual stage copy: migration 0018 does it on insert, so a job created
    # anywhere gets a working pipeline. Copying here as well would double them.
    stages = conn.execute(
        "select id, name from job_stage where job_id = %s order by position", (job["id"],)
    ).fetchall()

    cand = one(
        conn,
        "insert into candidate (org_id, first_name, last_name) values (%s,'Ada','Lovelace')"
        " returning id",
        (o["id"],),
    )
    app = one(
        conn,
        "insert into application (org_id, candidate_id, job_id) values (%s,%s,%s) returning id",
        (o["id"], cand["id"], job["id"]),
    )
    return {
        "org": o["id"],
        "user": u["id"],
        "job": job["id"],
        "stages": stages,
        "candidate": cand["id"],
        "application": app["id"],
    }


@pytest.fixture
def app_conn(dsn: str):
    """A connection that has dropped to ats_app, exactly as the API does.

    The other fixtures connect as the owner and so bypass row-level security.
    That is convenient for testing business rules and useless for testing
    access control, which is why this exists.
    """
    with psycopg.connect(dsn, row_factory=dict_row) as c:
        c.execute('set role "ats_app"')
        c.commit()
        with c.transaction(force_rollback=True):
            yield c
