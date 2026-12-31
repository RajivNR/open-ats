"""Setting up email in the app: the account, the test email, background work (0081)."""

from __future__ import annotations

import smtplib

import psycopg
import pytest
from test_http import PASSWORD, add_member, apply, login, server_mail
from test_http import http as http

from ats.config import settings
from ats.core.email_config import remember_site_address, site_address

GMAIL_LIKE = {
    "smtp_host": "smtp.example.test",
    "smtp_port": 587,
    "smtp_security": "starttls",
    "smtp_username": "jobs@example.test",
    "smtp_password": "app-password-1234",
    "from_address": "jobs@example.test",
    "from_name": "Test Recruiting",
}


class FakeSmtp:
    """A mail server that records each session, for smtplib.SMTP and SMTP_SSL."""

    sessions: list[dict] = []
    refuse_login = False

    def __init__(self, host, port, timeout=None, context=None):
        self.session = {"host": host, "port": port, "starttls": False, "login": None, "sent": None}
        FakeSmtp.sessions.append(self.session)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def ehlo(self):
        pass

    def starttls(self, context=None):
        self.session["starttls"] = True

    def login(self, username, password):
        if FakeSmtp.refuse_login:
            raise smtplib.SMTPAuthenticationError(535, b"5.7.8 Username and Password not accepted")
        self.session["login"] = (username, password)

    def send_message(self, message):
        self.session["sent"] = message
        return {}


@pytest.fixture
def smtp(monkeypatch):
    FakeSmtp.sessions = []
    FakeSmtp.refuse_login = False
    monkeypatch.setattr(smtplib, "SMTP", FakeSmtp)
    monkeypatch.setattr(smtplib, "SMTP_SSL", FakeSmtp)
    # The fake server has a name nothing resolves; the private-network check
    # has a test of its own.
    monkeypatch.setenv("MAIL_ALLOW_PRIVATE_SERVERS", "true")
    # Stated, not assumed: a developer's .env may name a server account.
    monkeypatch.setenv("EMAIL_BACKEND", "disabled")
    settings.cache_clear()
    return FakeSmtp


def sign_in(client, email):
    client.post("/api/auth/logout")
    client.cookies.clear()
    response = client.post("/api/auth/login", json={"email": email, "password": PASSWORD})
    assert response.status_code == 200, response.text


def save(client, **changes):
    return client.put("/api/integrations/email", json={**GMAIL_LIKE, **changes})


def test_only_administrators_set_up_email(http):
    client, db, data = http
    add_member(db, data["org"], "recruiter", "rec-" + data["email"])
    sign_in(client, "rec-" + data["email"])
    assert client.get("/api/integrations/email").status_code == 403
    assert save(client).status_code == 403
    assert client.delete("/api/integrations/email").status_code == 403
    assert client.post("/api/integrations/email/test").status_code == 403
    site = client.put("/api/integrations/site-address", json={"address": "https://a.example"})
    assert site.status_code == 403
    # Everyone can still ask whether email leaves, which says nothing about the account.
    assert client.get("/api/email-status").json()["ready"] is False


def test_the_password_is_sealed_and_never_shown(http, http_dsn, smtp):
    client, db, data = http
    login(client, data)
    response = save(client)
    assert response.status_code == 200, response.text
    account = response.json()["account"]
    assert account["password_saved"] is True and "smtp_password" not in account
    assert account["smtp_host"] == "smtp.example.test" and account["enabled"] is True
    assert "app-password-1234" not in response.text
    assert "app-password-1234" not in client.get("/api/integrations/email").text

    stored = db.execute(
        "select smtp_password_sealed from email_setting where org_id = %s", (data["org"],)
    ).fetchone()["smtp_password_sealed"]
    assert stored and "app-password-1234" not in stored
    # The application's role cannot read it back, even with a forgotten WHERE.
    with psycopg.connect(http_dsn) as raw:
        raw.execute("set role ats_app")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            raw.execute("select smtp_password_sealed from email_setting")
    # Nor can a member who is not an administrator, through the function that can.
    with psycopg.connect(http_dsn) as raw:
        recruiter = add_member(db, data["org"], "recruiter", "r2-" + data["email"])
        raw.execute("set role ats_app")
        raw.execute(
            "select set_config('ats.org_id', %s, false), set_config('ats.user_id', %s, false)",
            (str(data["org"]), str(recruiter)),
        )
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            raw.execute("select * from email_sending_config(%s)", (data["org"],))
    # The audit log says the password changed, never what to.
    audit = db.execute(
        "select after::text as after from audit_log where entity_type = 'email_setting'"
        " and org_id = %s",
        (data["org"],),
    ).fetchall()
    assert audit and all(stored not in row["after"] for row in audit)


def test_a_saved_password_only_goes_where_it_was_entered_for(http, smtp):
    client, _, data = http
    login(client, data)
    assert save(client).status_code == 200
    # Another server, or another username, needs the password entered again.
    moved = save(client, smtp_host="smtp.elsewhere.test", smtp_password=None)
    assert moved.status_code == 422 and "password again" in moved.json()["detail"]
    renamed = save(client, smtp_username="someone@example.test", smtp_password=None)
    assert renamed.status_code == 422
    # The same server on another port keeps it.
    kept = save(client, smtp_port=2525, smtp_password=None).json()["account"]
    assert kept["password_saved"] is True and kept["smtp_port"] == 2525
    # A password never travels over a connection without encryption.
    plain = save(client, smtp_security="plain", smtp_password=None)
    assert plain.status_code == 422 and "secure connection" in plain.json()["detail"]
    # An empty password removes it.
    removed = save(client, smtp_password="", smtp_username=None).json()["account"]
    assert removed["password_saved"] is False
    assert save(client, smtp_host="not a host").status_code == 422
    assert save(client, from_address="nobody").status_code == 422
    assert save(client, from_name='Evil <x@y.test>').status_code == 422


def test_a_test_email_goes_through_the_account_to_the_administrator(http, smtp):
    client, _, data = http
    login(client, data)
    assert save(client, enabled=False).status_code == 200
    # Switched off, it can still be tested before anyone relies on it.
    response = client.post("/api/integrations/email/test")
    assert response.status_code == 200, response.text
    outcome = response.json()
    assert outcome["ok"] is True and outcome["sent_to"] == data["email"]
    [session] = smtp.sessions
    assert session["host"] == "smtp.example.test" and session["port"] == 587
    assert session["starttls"] is True
    assert session["login"] == ("jobs@example.test", "app-password-1234")
    message = session["sent"]
    assert message["From"] == "Test Recruiting <jobs@example.test>"
    assert message["To"] == data["email"]
    account = outcome["setup"]["account"]
    assert account["last_test_ok"] is True and account["last_test_at"]

    # Changing how it sends forgets the test, which said nothing about the change.
    changed = save(client, enabled=False, smtp_port=465, smtp_security="tls").json()
    assert changed["account"]["last_test_at"] is None


def test_a_failed_test_says_what_to_do(http, smtp):
    client, _, data = http
    login(client, data)
    save(client)
    smtp.refuse_login = True
    outcome = client.post("/api/integrations/email/test").json()
    assert outcome["ok"] is False and "app password" in outcome["problem"]
    account = outcome["setup"]["account"]
    assert account["last_test_ok"] is False and "app password" in account["last_test_error"]


def test_mail_servers_on_private_networks_are_refused(http, smtp, monkeypatch):
    client, _, data = http
    monkeypatch.setenv("MAIL_ALLOW_PRIVATE_SERVERS", "false")
    settings.cache_clear()
    login(client, data)
    assert save(client, smtp_host="127.0.0.1").status_code == 200
    outcome = client.post("/api/integrations/email/test").json()
    assert outcome["ok"] is False and "private network" in outcome["problem"]
    assert smtp.sessions == []


def test_the_organizations_own_account_sends_its_email(http, smtp, monkeypatch):
    client, db, data = http
    login(client, data)
    status = client.get("/api/email-status").json()
    assert status["ready"] is False and "Integrations → Email" in status["problem"]
    save(client)
    assert client.get("/api/email-status").json() == {
        "backend": "smtp", "incoming": "disabled", "ready": True, "problem": None,
    }
    application = apply(client, data)
    candidate = db.execute(
        "select candidate_id from application where id = %s", (application,)
    ).fetchone()["candidate_id"]
    sent = client.post(
        f"/api/candidates/{candidate}/messages",
        json={"to": ["ada@example.test"], "subject": "Hello", "body_text": "Can you meet?"},
    )
    assert sent.status_code == 201 and sent.json()["status"] == "sent", sent.text
    message = smtp.sessions[-1]["sent"]
    assert message["From"] == "Test Recruiting <jobs@example.test>"
    # Replies reach the person who wrote, without a reply mailbox to read them back.
    assert message["Reply-To"] == data["email"]

    # Switched off, the server's own account sends instead, when it has one.
    save(client, enabled=False)
    status = client.get("/api/integrations/status").json()["email"]
    assert status["source"] is None and status["outgoing"] == "disabled"
    server_mail(monkeypatch)
    monkeypatch.setenv("MAIL_ALLOW_PRIVATE_SERVERS", "true")
    settings.cache_clear()
    status = client.get("/api/integrations/status").json()["email"]
    assert status["source"] == "server" and status["from_address"] == "jobs@example.test"
    again = client.post(
        f"/api/candidates/{candidate}/messages",
        json={"to": ["ada@example.test"], "subject": "Hello", "body_text": "Still on?"},
    )
    assert again.json()["status"] == "sent"
    assert smtp.sessions[-1]["sent"]["From"] == "jobs@example.test"
    assert smtp.sessions[-1]["login"] is None

    # Removing the account forgets its password too.
    assert client.delete("/api/integrations/email").json()["account"] is None
    assert db.execute(
        "select count(*) as n from email_setting where org_id = %s", (data["org"],)
    ).fetchone()["n"] == 0


def test_a_password_reset_goes_through_the_members_organization(http, smtp):
    client, _, data = http
    login(client, data)
    save(client)
    client.post("/api/auth/logout")
    client.cookies.clear()
    response = client.post("/api/auth/forgot-password", json={"email": data["email"]})
    assert response.status_code == 202
    message = smtp.sessions[-1]["sent"]
    assert message["To"] == data["email"]
    assert "https://ats.example.test/reset-password#" in message.get_content()


def test_background_work_says_when_it_last_ran(http):
    from ats.worker import Clock, run_pass

    client, _, data = http
    login(client, data)
    before = client.get("/api/integrations/email").json()["background"]
    assert before["in_app"] is False
    client.portal.call(lambda: run_pass(Clock(), once=True))
    after = client.get("/api/integrations/email").json()["background"]
    assert after["running"] is True and after["last_ran_at"]
    assert client.get("/api/integrations/status").json()["email"]["background_running"] is True


def test_one_process_at_a_time_does_the_background_work(http):
    from ats.worker import take_lock

    client, _, _ = http

    async def contend():
        first = await take_lock()
        second = await take_lock()
        assert first is not None and second is None
        await first.close()
        third = await take_lock()
        assert third is not None
        await third.close()

    client.portal.call(contend)


def test_the_site_address_comes_from_the_server_or_the_app(monkeypatch):
    monkeypatch.setenv("PUBLIC_BASE_URL", "")
    settings.cache_clear()
    try:
        remember_site_address("https://saved.example.test/")
        assert site_address() == "https://saved.example.test"
        monkeypatch.setenv("PUBLIC_BASE_URL", "https://server.example.test/")
        settings.cache_clear()
        assert site_address() == "https://server.example.test"
    finally:
        remember_site_address("")
        settings.cache_clear()
