"""The site address, set in the app, and the outbox organization by organization (0081).

The site address is one per installation, so these tests need a database of
their own: this module's first test runs with a single organization on it, and
the second adds another.
"""

from __future__ import annotations

from test_http import http as http
from test_http import login

from ats.config import settings
from ats.core.email_config import site_address


def no_server_address(monkeypatch):
    # Empty rather than unset, so a developer's .env cannot supply one.
    monkeypatch.setenv("PUBLIC_BASE_URL", "")
    settings.cache_clear()


def test_the_only_organization_sets_the_address_its_links_are_built_on(http, monkeypatch):
    client, db, data = http
    assert db.execute("select count(*) as n from organization").fetchone()["n"] == 1
    no_server_address(monkeypatch)
    login(client, data)
    setup = client.get("/api/integrations/email").json()
    assert setup["site_address"] == {"address": None, "source": None, "locked": None}

    for wrong in ("ats.example.test", "ftp://ats.example.test", "https://u:p@ats.example.test"):
        refused = client.put("/api/integrations/site-address", json={"address": wrong})
        assert refused.status_code == 422, wrong
    saved = client.put(
        "/api/integrations/site-address", json={"address": " https://ats.example.test/ "}
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["site_address"] == {
        "address": "https://ats.example.test", "source": "app", "locked": None,
    }
    assert site_address() == "https://ats.example.test"
    # A team invitation's emailed link is built on it at once.
    invited = client.post(
        "/api/team/invitations", json={"email": "new@example.test", "role": "recruiter"}
    )
    assert invited.status_code == 201, invited.text
    assert invited.json()["email_status"] == "queued"
    assert invited.json()["url"].startswith("https://ats.example.test/accept-invitation#")

    # The server's PUBLIC_BASE_URL, when set, decides instead, and says so.
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://server.example.test")
    settings.cache_clear()
    fixed = client.get("/api/integrations/email").json()["site_address"]
    assert fixed["address"] == "https://server.example.test" and fixed["source"] == "server"
    assert "PUBLIC_BASE_URL" in fixed["locked"]
    refused = client.put("/api/integrations/site-address", json={"address": "https://a.example"})
    assert refused.status_code == 409


def test_one_organization_does_not_decide_where_anothers_links_lead(http, monkeypatch):
    client, db, data = http
    assert db.execute("select count(*) as n from organization").fetchone()["n"] > 1
    no_server_address(monkeypatch)
    login(client, data)
    locked = client.get("/api/integrations/email").json()["site_address"]["locked"]
    assert "more than one organization" in locked
    refused = client.put(
        "/api/integrations/site-address", json={"address": "https://elsewhere.example.test"}
    )
    assert refused.status_code == 403 and "PUBLIC_BASE_URL" in refused.json()["detail"]


def test_an_organization_that_cannot_send_does_not_hold_up_another(http):
    _, db, data = http
    other = db.execute(
        "insert into organization (name, slug) values ('Other', 'other-' || %s) returning id",
        (data["slug"],),
    ).fetchone()["id"]
    queued = {}
    for org in (data["org"], other):
        queued[org] = db.execute(
            "insert into system_email (org_id, purpose, to_address, subject, body_text,"
            " send_before) values (%s, 'test', 'a@example.test', 'Hi', 'Hello',"
            " now() + interval '1 hour') returning id",
            (org,),
        ).fetchone()["id"]
    db.execute(
        "insert into email_setting (org_id, enabled, smtp_host, from_address)"
        " values (%s, true, 'smtp.example.test', 'jobs@example.test')",
        (other,),
    )

    def sendable(server_account):
        rows = db.execute(
            "select id from sendable_system_emails(%s, 1000)", (server_account,)
        ).fetchall()
        return {row["id"] for row in rows} & set(queued.values())

    # Only what can go is asked for, however old the rest of the queue is.
    assert sendable(False) == {queued[other]}
    # With an account of the server's own, every organization can send.
    assert sendable(True) == set(queued.values())
    db.execute("delete from system_email where id = any(%s)", (list(queued.values()),))
    db.execute("delete from email_setting where org_id = %s", (other,))
