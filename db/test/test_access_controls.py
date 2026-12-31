"""IP allowlist, trusted email domains and new sign-in alerts (migration 0126)."""

from __future__ import annotations

from test_http import PASSWORD, login
from test_http import http as http

from ats.core import access_rules


def test_an_allowlist_that_would_lock_you_out_is_refused_and_one_that_fits_is_enforced(http):
    client, db, data = http
    login(client, data)
    # The test client calls from 127.0.0.1.
    shut_out = client.put("/api/settings/access", json={"ip_allowlist": ["203.0.113.0/24"]})
    assert shut_out.status_code == 422 and "shut you out" in shut_out.json()["detail"]
    bad = client.put("/api/settings/access", json={"ip_allowlist": ["not an address"]})
    assert bad.status_code == 422

    saved = client.put(
        "/api/settings/access", json={"ip_allowlist": ["127.0.0.0/8", "203.0.113.7"]}
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["ip_allowlist"] == ["127.0.0.0/8", "203.0.113.7/32"]
    assert client.get("/api/auth/me").status_code == 200

    # Elsewhere, every request and every sign-in is refused.
    db.execute(
        "update security_setting set ip_allowlist = '{203.0.113.0/24}' where org_id = %s",
        (data["org"],),
    )
    access_rules.forget(data["org"])
    blocked = client.get("/api/auth/me")
    assert blocked.status_code == 403 and "own networks" in blocked.json()["detail"]
    client.cookies.clear()
    again = client.post("/api/auth/login", json={"email": data["email"], "password": PASSWORD})
    assert again.status_code == 403
    db.execute("update security_setting set ip_allowlist = '{}' where org_id = %s", (data["org"],))
    access_rules.forget(data["org"])


def test_trusted_domains_limit_invitations(http):
    client, db, data = http
    login(client, data)
    assert (
        client.put("/api/settings/access", json={"trusted_domains": ["@Example.com"]}).status_code
        == 200
    )
    outside = client.post(
        "/api/team/invitations", json={"email": "someone@gmail.com", "role": "recruiter"}
    )
    assert outside.status_code == 422 and "example.com" in outside.json()["detail"]
    inside = client.post(
        "/api/team/invitations", json={"email": "new@hr.example.com", "role": "recruiter"}
    )
    assert inside.status_code == 201, inside.text


def test_a_sign_in_from_somewhere_new_is_emailed_and_a_familiar_one_is_not(http):
    client, db, data = http

    def alerts():
        return db.execute(
            "select count(*) as n from system_email where purpose = 'sign_in_alert'"
            " and org_id = %s",
            (data["org"],),
        ).fetchone()["n"]

    login(client, data)
    login(client, data)
    assert alerts() == 0  # first ever, then the same place
    client.cookies.clear()
    client.post(
        "/api/auth/login",
        json={"email": data["email"], "password": PASSWORD},
        headers={"user-agent": "Firefox/140.0 (a new laptop)"},
    )
    assert alerts() == 1
    body = db.execute(
        "select body_text from system_email where purpose = 'sign_in_alert' and org_id = %s",
        (data["org"],),
    ).fetchone()["body_text"]
    assert "not used in the last 90 days" in body and "Firefox" in body

    login(client, data)
    assert client.put("/api/settings/access", json={"sign_in_alerts": False}).status_code == 200
    client.cookies.clear()
    client.post(
        "/api/auth/login",
        json={"email": data["email"], "password": PASSWORD},
        headers={"user-agent": "Safari/19 (a phone)"},
    )
    assert alerts() == 1
