"""Demo mode: read-only, public personas, no lockouts, and the nightly reset (ats.demo)."""

from __future__ import annotations

import datetime as dt
import importlib.util
from pathlib import Path

import psycopg
import pytest
from conftest import scratch_database
from test_http import http as http
from test_http import login

from ats import demo
from ats.config import settings


@pytest.fixture
def demo_on(monkeypatch):
    monkeypatch.setenv("DEMO_MODE", "true")
    settings.cache_clear()
    yield
    settings.cache_clear()


def test_off_by_default_the_demo_endpoint_says_nothing(http):
    client, _, _ = http
    assert client.get("/api/demo").json() == {
        "enabled": False, "password": None, "personas": [], "reset_hour_utc": None}


def test_a_demo_refuses_changes_but_lets_people_sign_in(http, demo_on):
    client, db, data = http
    info = client.get("/api/demo").json()
    assert info["enabled"] and info["password"] == demo.PASSWORD
    assert {p["role"] for p in info["personas"]} >= {"recruiter", "hiring_manager", "interviewer"}

    login(client, data)
    assert client.get("/api/jobs").status_code == 200
    refused = client.post("/api/jobs", json={"title": "Anything"})
    assert refused.status_code == 403 and "read-only demo" in refused.json()["detail"]
    assert client.post("/api/auth/logout").status_code in (200, 204)

    for _ in range(settings().max_failed_logins + 2):
        client.post("/api/auth/login", json={"email": data["email"], "password": "wrong"})
    row = db.execute(
        "select failed_attempts, locked_until from user_credential where user_id = %s",
        (data["user"],),
    ).fetchone()
    assert row["locked_until"] is None
    login(client, data)


def test_the_personas_are_the_seeded_accounts():
    path = Path(__file__).parents[1] / "seed_dev.py"
    spec = importlib.util.spec_from_file_location("seed_dev", path)
    assert spec and spec.loader
    seed = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(seed)
    seeded = {(email, name, role) for email, name, role in seed.DEMO_USERS}
    assert {(e, n, r) for e, n, r, _ in demo.PERSONAS} <= seeded
    assert seed.DEV_PASSWORD == demo.PASSWORD


def test_the_next_reset_is_today_or_tomorrow_at_the_hour():
    morning = dt.datetime(2026, 11, 8, 1, 30, tzinfo=dt.UTC)
    assert demo.next_reset(morning, 3) == dt.datetime(2026, 11, 8, 3, tzinfo=dt.UTC)
    later = dt.datetime(2026, 11, 8, 3, 0, tzinfo=dt.UTC)
    assert demo.next_reset(later, 3) == dt.datetime(2026, 11, 9, 3, tzinfo=dt.UTC)


def test_the_reset_rebuilds_the_demo_from_nothing():
    with scratch_database() as dsn:
        with psycopg.connect(dsn, autocommit=True) as conn:
            conn.execute("insert into organization (name, slug) values ('Real', 'real-data')")
        assert demo.has_organization(dsn)
        demo.reset(dsn)
        with psycopg.connect(dsn) as conn:
            slugs = {r[0] for r in conn.execute("select slug from organization")}
            assert "real-data" not in slugs and slugs
            assert conn.execute("select count(*) from candidate").fetchone()[0] > 10
            assert conn.execute(
                "select bool_and(not sign_in_alerts) from security_setting").fetchone()[0]
