"""First start on a cloud host: the owner from the environment, once (deploy/cloud)."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import psycopg
from conftest import scratch_database

BOOTSTRAP = Path(__file__).parents[1] / "bootstrap.py"


def _run(dsn: str, email: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "DATABASE_URL": dsn, "ATS_OWNER_PASSWORD": "a long enough password"}
    return subprocess.run(
        [sys.executable, str(BOOTSTRAP), "--if-empty", "--name", "Acme", "--slug", "acme",
         "--email", email, "--full-name", "Owner"],
        env=env, capture_output=True, text=True, check=True,
    )


def test_first_start_creates_the_owner_once():
    with scratch_database() as dsn:
        first = _run(dsn, "owner@example.test")
        assert "Created acme" in first.stdout
        again = _run(dsn, "someone-else@example.test")
        assert "skipped" in again.stdout
        with psycopg.connect(dsn) as db:
            assert db.execute("select count(*) from organization").fetchone()[0] == 1
            assert db.execute(
                "select count(*) from app_user where email = 'someone-else@example.test'"
            ).fetchone()[0] == 0
