"""API keys and webhooks over HTTP, with a real local receiver for deliveries."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from test_http import PASSWORD, add_member, apply, login
from test_http import http as http

from ats.config import settings
from ats.core.webhooks import UnsafeWebhookUrl, check_destination, deliver_webhooks


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


def issue(client, name, access="read_write"):
    response = client.post("/api/integrations/api-keys", json={"name": name, "access": access})
    assert response.status_code == 201, response.text
    return response.json()


# ---------------------------------------------------------------------------
# API keys
# ---------------------------------------------------------------------------


def test_an_api_key_reads_and_acts_on_hiring_data_and_is_attributed(http):
    client, db, data = http
    application = apply(client, data)
    login(client, data)
    key = issue(client, "HRIS sync")
    assert key["token"].startswith("atsk_") and key["token"].startswith(key["prefix"])
    listed = client.get("/api/integrations/api-keys").json()
    assert [k["name"] for k in listed] == ["HRIS sync"] and "token" not in listed[0]
    client.cookies.clear()

    me = client.get("/api/auth/me", headers=bearer(key["token"]))
    assert me.status_code == 200 and me.json()["full_name"] == "API key: HRIS sync"
    jobs = client.get("/api/jobs", headers=bearer(key["token"]))
    assert jobs.status_code == 200 and [j["title"] for j in jobs.json()] == ["Engineer"]

    stage = db.execute(
        "select id from job_stage where job_id=%s order by position offset 1 limit 1",
        (data["job"],),
    ).fetchone()["id"]
    moved = client.post(
        f"/api/applications/{application}/advance",
        json={"to_stage_id": str(stage)},
        headers=bearer(key["token"]),
    )
    assert moved.status_code == 200, moved.text
    actor = db.execute(
        "select u.full_name, u.is_service from decision d join app_user u on u.id = d.actor_user_id"
        " where d.application_id = %s order by d.occurred_at desc limit 1",
        (application,),
    ).fetchone()
    assert actor == {"full_name": "API key: HRIS sync", "is_service": True}
    assert db.execute("select last_used_at from api_key where id=%s", (key["id"],)).fetchone()[
        "last_used_at"
    ]


def test_api_keys_stay_out_of_administration_and_respect_read_only(http):
    client, db, data = http
    application = apply(client, data)
    login(client, data)
    reader = issue(client, "Dashboard", access="read_only")
    writer = issue(client, "Writer")
    client.cookies.clear()

    assert client.get("/api/candidates/search", headers=bearer(reader["token"])).status_code == 200
    refused = client.post(
        f"/api/applications/{application}/reject", json={}, headers=bearer(reader["token"])
    )
    assert refused.status_code == 403 and "read-only" in refused.json()["detail"]

    for path in (
        "/api/settings",
        "/api/team",
        "/api/privacy/requests",
        "/api/reports/data-requests",
        "/api/integrations/api-keys",
        "/api/ai/models",
        "/api/automation/rules",
    ):
        response = client.get(path, headers=bearer(writer["token"]))
        assert response.status_code == 403, (path, response.status_code)


def test_revoked_and_expired_keys_stop_working_and_keys_are_not_team_members(http):
    client, db, data = http
    login(client, data)
    key = issue(client, "Temporary")
    other = issue(client, "Old")
    members = client.get("/api/members").json()
    assert all(not m["full_name"].startswith("API key") for m in members)
    team = client.get("/api/team").json()["members"]
    assert all(not m["full_name"].startswith("API key") for m in team)
    service = db.execute(
        "select service_user_id from api_key where id=%s", (key["id"],)
    ).fetchone()["service_user_id"]
    assert (
        client.put(
            f"/api/team/members/{service}", json={"role": "recruiter", "is_active": True}
        ).status_code
        == 404
    )
    assert client.post("/api/integrations/api-keys", json={"name": "Old"}).status_code == 409

    revoked = client.post(f"/api/integrations/api-keys/{key['id']}/revoke")
    assert revoked.status_code == 200 and revoked.json()["status"] == "revoked"
    db.execute(
        "update api_key set expires_at = now() - interval '1 day' where id=%s", (other["id"],)
    )
    client.cookies.clear()
    assert client.get("/api/jobs", headers=bearer(key["token"])).status_code == 401
    assert client.get("/api/jobs", headers=bearer(other["token"])).status_code == 401
    assert client.get("/api/jobs", headers=bearer("atsk_not-a-real-key")).status_code == 401

    recruiter = "keys-recruiter@" + data["slug"] + ".test"
    add_member(db, data["org"], "recruiter", recruiter)
    client.post("/api/auth/login", json={"email": recruiter, "password": PASSWORD})
    assert client.post("/api/integrations/api-keys", json={"name": "Mine"}).status_code == 403


# ---------------------------------------------------------------------------
# Webhooks
# ---------------------------------------------------------------------------


class Receiver:
    """A real HTTP server on localhost that records what it is sent."""

    def __init__(self, status=200):
        self.status = status
        self.requests: list[tuple[dict[str, str], bytes]] = []
        receiver = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                receiver.requests.append((dict(self.headers), body))
                self.send_response(receiver.status)
                self.end_headers()

            def log_message(self, *args):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}/hooks"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def receiver(monkeypatch):
    monkeypatch.setenv("WEBHOOK_ALLOW_PRIVATE_ADDRESSES", "true")
    settings.cache_clear()
    server = Receiver()
    yield server
    server.close()
    settings.cache_clear()


@pytest.mark.parametrize(
    "url",
    [
        "https://127.0.0.1/hook",
        "https://10.1.2.3/hook",
        "https://169.254.169.254/latest/meta-data",
        "https://[::1]/hook",
        "http://93.184.215.14/hook",
        "https://user:pass@93.184.215.14/hook",
        "ftp://93.184.215.14/hook",
    ],
)
def test_webhooks_refuse_internal_addresses_plain_http_and_credentials(url):
    settings.cache_clear()
    with pytest.raises(UnsafeWebhookUrl):
        asyncio.run(check_destination(url))


def test_a_public_https_address_is_accepted():
    settings.cache_clear()
    asyncio.run(check_destination("https://93.184.215.14/hook"))


def test_events_are_signed_carry_no_personal_data_and_are_delivered(http, receiver):
    client, db, data = http
    login(client, data)
    created = client.post(
        "/api/integrations/webhooks",
        json={"url": receiver.url, "events": ["application.created", "candidate.erased"]},
    )
    assert created.status_code == 201, created.text
    hook = created.json()
    assert hook["secret"].startswith("whsec_") and hook["secret"].startswith(hook["secret_prefix"])
    assert "secret" not in client.get("/api/integrations/webhooks").json()[0]

    application = apply(client, data)
    [delivery] = client.get(f"/api/integrations/webhooks/{hook['id']}/deliveries").json()
    assert delivery["event_type"] == "application.created" and delivery["status"] == "pending"

    assert client.portal.call(deliver_webhooks) >= 1
    headers, body = receiver.requests[-1]
    event = json.loads(body)
    assert event["type"] == "application.created"
    assert event["data"]["application_id"] == str(application)
    assert event["data"]["to_stage"]["kind"] == "applied"
    assert b"Ada" not in body and b"example.test" not in body
    timestamp, signature = (part.split("=", 1)[1] for part in headers["ATS-Signature"].split(","))
    expected = hmac.new(
        hook["secret"].encode(), f"{timestamp}.".encode() + body, hashlib.sha256
    ).hexdigest()
    assert hmac.compare_digest(signature, expected)
    assert headers["ATS-Event-Id"] == event["id"]
    [done] = client.get(f"/api/integrations/webhooks/{hook['id']}/deliveries").json()
    assert done["status"] == "delivered" and done["last_status_code"] == 200

    candidate = db.execute(
        "select candidate_id from application where id=%s", (application,)
    ).fetchone()["candidate_id"]
    db.execute("select erase_candidate_internal(%s, 'retention', null, null)", (candidate,))
    types = [
        d["event_type"]
        for d in client.get(f"/api/integrations/webhooks/{hook['id']}/deliveries").json()
    ]
    assert "candidate.erased" in types


def test_failures_back_off_then_fail_and_can_be_retried(http, receiver):
    client, db, data = http
    receiver.status = 500
    login(client, data)
    hook = client.post(
        "/api/integrations/webhooks", json={"url": receiver.url, "events": ["application.created"]}
    ).json()
    assert client.post(f"/api/integrations/webhooks/{hook['id']}/test").status_code == 200
    client.portal.call(deliver_webhooks)
    [ping] = client.get(f"/api/integrations/webhooks/{hook['id']}/deliveries").json()
    assert ping["event_type"] == "ping" and ping["status"] == "pending"
    assert ping["attempts"] == 1 and ping["last_status_code"] == 500
    # The first retry waits a minute from when the failure was recorded.
    waiting = db.execute(
        "select extract(epoch from next_attempt_at - now()) as seconds"
        " from webhook_delivery where id=%s",
        (ping["id"],),
    ).fetchone()["seconds"]
    assert 0 < waiting <= 60

    db.execute(
        "update webhook_delivery set attempts = 7, next_attempt_at = now() where id=%s",
        (ping["id"],),
    )
    client.portal.call(deliver_webhooks)
    [failed] = client.get(f"/api/integrations/webhooks/{hook['id']}/deliveries").json()
    assert failed["status"] == "failed" and failed["attempts"] == 8

    receiver.status = 204
    retried = client.post(f"/api/integrations/deliveries/{failed['id']}/retry")
    assert retried.status_code == 200 and retried.json()["status"] == "pending"
    client.portal.call(deliver_webhooks)
    [ok] = client.get(f"/api/integrations/webhooks/{hook['id']}/deliveries").json()
    assert ok["status"] == "delivered"
    assert client.post(f"/api/integrations/deliveries/{ok['id']}/retry").status_code == 409

    rotated = client.post(f"/api/integrations/webhooks/{hook['id']}/rotate-secret").json()
    assert rotated["secret"] != hook["secret"]


def test_inactive_endpoints_receive_nothing_and_webhooks_are_for_administrators(http, receiver):
    client, db, data = http
    login(client, data)
    hook = client.post(
        "/api/integrations/webhooks",
        json={"url": receiver.url, "events": ["application.created"], "is_active": False},
    ).json()
    apply(client, data)
    assert client.get(f"/api/integrations/webhooks/{hook['id']}/deliveries").json() == []
    bad = client.post(
        "/api/integrations/webhooks", json={"url": receiver.url, "events": ["made.up"]}
    )
    assert bad.status_code == 422

    recruiter = "hooks-recruiter@" + data["slug"] + ".test"
    add_member(db, data["org"], "recruiter", recruiter)
    client.post("/api/auth/login", json={"email": recruiter, "password": PASSWORD})
    assert client.get("/api/integrations/webhooks").status_code == 403
