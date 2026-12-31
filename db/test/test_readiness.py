"""Readiness must refuse traffic when schema state is unknown or the DB is unavailable."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
from psycopg_pool import PoolTimeout
from test_http import http as http


@pytest.mark.parametrize("pending,status", [([], 200), (["0116.sql"], 503), (None, 503)])
def test_readiness_requires_verified_schema(http, monkeypatch, pending, status):
    from ats.api import main

    client, _, _ = http
    monkeypatch.setattr(main, "pending_migrations", AsyncMock(return_value=pending))
    response = client.get("/ready")
    assert response.status_code == status
    assert response.json() == {"status": "ready" if status == 200 else "not_ready"}
    assert response.headers["cache-control"] == "private, no-store"
    assert "postgres" not in response.text and "role" not in response.text


def test_readiness_handles_database_outage(http, monkeypatch):
    from ats.api import main

    client, _, _ = http

    def unavailable():
        raise PoolTimeout("Synthetic database outage")

    monkeypatch.setattr(main, "pool", unavailable)
    response = client.get("/ready")
    assert response.status_code == 503
    assert response.json() == {"status": "not_ready"}
