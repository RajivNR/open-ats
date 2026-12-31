"""REST hooks for Zapier and other connectors."""

from __future__ import annotations

import json

import pytest
from test_http import apply, login
from test_http import http as http
from test_integrations import Receiver, bearer, issue

from ats.config import settings
from ats.core.webhooks import deliver_webhooks


@pytest.fixture
def receiver(monkeypatch):
    monkeypatch.setenv("WEBHOOK_ALLOW_PRIVATE_ADDRESSES", "true")
    settings.cache_clear()
    server = Receiver()
    yield server
    server.close()
    settings.cache_clear()


def test_a_connector_subscribes_with_an_api_key_hears_the_event_and_unsubscribes(http, receiver):
    client, db, data = http
    login(client, data)
    key = issue(client, "Zapier")["token"]
    client.cookies.clear()

    events = client.get("/api/hooks/events", headers=bearer(key))
    assert events.status_code == 200
    assert "application.created" in {e["type"] for e in events.json()}
    [sample] = client.get("/api/hooks/sample/application.hired", headers=bearer(key)).json()
    assert sample["type"] == "application.hired" and sample["data"]["status"] == "hired"

    bad = client.post("/api/hooks", headers=bearer(key),
                      json={"target_url": receiver.url, "event": "no.such"})
    assert bad.status_code == 422
    made = client.post("/api/hooks", headers=bearer(key),
                       json={"target_url": receiver.url, "event": "application.created"})
    assert made.status_code == 201, made.text
    hook = made.json()["id"]

    apply(client, data)
    client.cookies.clear()
    assert client.portal.call(deliver_webhooks) >= 1
    body = json.loads(receiver.requests[-1][1])
    assert body["type"] == "application.created" and body["data"]["application_id"]

    assert client.delete(f"/api/hooks/{hook}", headers=bearer(key)).status_code == 204
    row = db.execute("select is_active from webhook_endpoint where id=%s", (hook,)).fetchone()
    assert row["is_active"] is False


def test_connectors_cannot_touch_webhooks_made_by_people_or_use_a_read_only_key(http, receiver):
    client, db, data = http
    login(client, data)
    made = client.post("/api/integrations/webhooks", json={
        "url": receiver.url, "events": ["application.hired"], "description": "HR system"})
    assert made.status_code == 201, made.text
    read_only = issue(client, "Reader", access="read_only")["token"]
    key = issue(client, "Zapier")["token"]
    client.cookies.clear()
    assert client.delete(f"/api/hooks/{made.json()['id']}", headers=bearer(key)).status_code == 404
    refused = client.post("/api/hooks", headers=bearer(read_only),
                          json={"target_url": receiver.url, "event": "application.hired"})
    assert refused.status_code == 403
    # The webhooks screen itself stays out of reach of keys.
    assert client.get("/api/integrations/webhooks", headers=bearer(key)).status_code == 403
