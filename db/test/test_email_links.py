"""Links openATS emails: team invitations, portal links, and none sent that would not open."""

from __future__ import annotations

import re

from test_http import http as http
from test_http import login
from test_offer_letters import applicant, approved_offer, template


def outbox(db, org, purpose):
    return db.execute(
        "select to_address::text as to_address, subject, body_text, status from system_email"
        " where org_id = %s and purpose = %s order by created_at",
        (org, purpose),
    ).fetchall()


def no_site_address(monkeypatch):
    from ats.config import settings

    monkeypatch.setenv("PUBLIC_BASE_URL", "")
    settings.cache_clear()


def test_an_invitation_is_emailed_and_revoking_it_takes_the_email_back(http):
    client, db, data = http
    login(client, data)
    invited = client.post(
        "/api/team/invitations", json={"email": "rae@example.test", "role": "recruiter"}
    )
    assert invited.status_code == 201, invited.text
    body = invited.json()
    assert body["email_status"] == "queued"
    assert body["url"].startswith("https://ats.example.test/accept-invitation#")

    [email] = outbox(db, data["org"], "team_invitation")
    assert email["to_address"] == "rae@example.test"
    assert email["subject"].endswith("invited you to join Test on openATS")
    assert "as a recruiter" in email["body_text"] and body["url"] in email["body_text"]
    [listed] = client.get("/api/team").json()["invitations"]
    assert listed["email_status"] == "queued"

    assert client.delete(f"/api/team/invitations/{body['id']}").status_code == 200
    [email] = outbox(db, data["org"], "team_invitation")
    assert (email["status"], email["body_text"]) == ("expired", None)


def test_without_the_site_address_an_invitation_is_handed_over_but_not_emailed(http, monkeypatch):
    client, db, data = http
    no_site_address(monkeypatch)
    login(client, data)
    invited = client.post(
        "/api/team/invitations", json={"email": "rae@example.test", "role": "recruiter"}
    )
    assert invited.status_code == 201, invited.text
    assert invited.json()["email_status"] is None
    assert outbox(db, data["org"], "team_invitation") == []


def test_the_team_emails_a_candidate_their_portal_link(http):
    client, db, data = http
    login(client, data)
    application = applicant(client, data, "ada@example.test")
    candidate = db.execute(
        "select candidate_id from application where id = %s", (application,)
    ).fetchone()["candidate_id"]

    emailed = client.post(f"/api/candidates/{candidate}/portal-link/email")
    assert emailed.status_code == 200, emailed.text
    assert emailed.json()["email"] == "ada@example.test"
    [email] = outbox(db, data["org"], "portal_link")
    assert email["to_address"] == "ada@example.test"
    assert f"/careers/{data['slug']}/portal" in email["body_text"]

    token = re.search(r"/portal/sign-in#(\S+)", email["body_text"]).group(1)
    client.post("/api/auth/logout")
    client.cookies.clear()
    assert client.post("/api/portal/session", json={"token": token}).status_code == 200


def test_nothing_with_a_link_is_written_while_the_link_would_not_open(http, monkeypatch):
    client, db, data = http
    login(client, data)
    template_id = template(client)
    application = applicant(client, data, "ada@example.test")
    candidate = db.execute(
        "select candidate_id from application where id = %s", (application,)
    ).fetchone()["candidate_id"]
    _, base = approved_offer(client, db, data, application)
    client.post(f"{base}/letter", json={"template_id": template_id})
    no_site_address(monkeypatch)

    # A portal link can still be copied, but not emailed.
    refused = client.post(f"/api/candidates/{candidate}/portal-link/email")
    assert refused.status_code == 409 and "address is not set" in refused.json()["detail"]
    assert outbox(db, data["org"], "portal_link") == []

    # The letter still goes out, with its link to copy, but no email is written.
    sent = client.post(f"{base}/letter/send")
    assert sent.status_code == 200, sent.text
    assert sent.json()["emailed_to"] is None
    assert db.execute(
        "select count(*) as n from message m join conversation c on c.id = m.conversation_id"
        " where c.candidate_id = %s and m.subject like 'Your offer%%'",
        (candidate,),
    ).fetchone()["n"] == 0

    # And a candidate asking for a sign-in link is told it cannot be emailed.
    client.post("/api/auth/logout")
    client.cookies.clear()
    asked = client.post(
        f"/api/portal/org/{data['slug']}/sign-in", json={"email": "ada@example.test"}
    )
    assert asked.status_code == 503
    assert db.execute(
        "select count(*) as n from system_email where org_id = %s and purpose = 'portal_sign_in'",
        (data["org"],),
    ).fetchone()["n"] == 0
