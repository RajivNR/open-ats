"""Integrations → Calendar: an administrator's own Google Workspace and Microsoft 365 setup.

The provider fake from test_calendar_sync stands in for Google and Microsoft.
The server's environment configures both providers too, so every test here
also shows that a workspace's own setup takes precedence over it.
"""

from __future__ import annotations

from urllib.parse import parse_qs, urlparse

import psycopg
import pytest
from cryptography.fernet import Fernet
from test_calendar_sync import calendars as calendars
from test_calendar_sync import connect, member, sign_in
from test_http import http as http
from test_http import login

from ats.config import settings
from ats.core import calendar_sync

GOOGLE_ID = "123456-abc.apps.googleusercontent.com"
MICROSOFT_ID = "1a2b3c4d-0000-4000-8000-00000000abcd"


def set_up(client, provider="google", **fields):
    body = {"client_id": GOOGLE_ID if provider == "google" else MICROSOFT_ID, **fields}
    return client.put(f"/api/integrations/calendar/{provider}", json=body)


def provider_view(response, provider="google"):
    return next(p for p in response.json()["providers"] if p["provider"] == provider)


def test_the_workspace_setup_replaces_the_servers_and_its_secret_never_comes_back(calendars):
    client, db, data, fake = calendars
    login(client, data)
    before = provider_view(client.get("/api/integrations/calendar"))
    assert (before["source"], before["client_id"], before["secret_saved"]) == (
        "server",
        "google-client",
        False,
    )
    assert before["redirect_uri"] == "https://ats.example.test/api/calendar/callback/google"

    saved = set_up(client, client_secret="  workspace-secret \n")
    assert saved.status_code == 200, saved.text
    view = provider_view(saved)
    assert (view["source"], view["client_id"], view["secret_saved"]) == (
        "workspace",
        GOOGLE_ID,
        True,
    )
    assert view["is_enabled"] and view["problem"] is None
    assert "workspace-secret" not in saved.text

    stored = db.execute(
        "select client_secret_ct from calendar_provider_setting where org_id = %s",
        (data["org"],),
    ).fetchone()["client_secret_ct"]
    assert "workspace-secret" not in stored
    assert calendar_sync.unseal(stored) == "workspace-secret"
    # The application role cannot read the secret back, even for an administrator.
    db.execute("set role ats_app")
    try:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with db.transaction():
                db.execute("select client_secret_ct from calendar_provider_setting")
    finally:
        db.execute("reset role")

    # The change is audited by field name, never by value.
    audit = db.execute(
        "select after from audit_log where org_id = %s"
        " and entity_type = 'calendar_provider_setting'",
        (data["org"],),
    ).fetchall()
    assert audit and "workspace-secret" not in str(audit)

    # A member now connects through the workspace's application, not the server's.
    forms: list[dict[str, str]] = []
    token = fake._token
    fake._token = lambda provider, form: (forms.append(form), token(provider, form))[1]
    _, email = member(db, data)
    sign_in(client, email)
    query, outcome = connect(client)
    assert query["client_id"] == [GOOGLE_ID]
    assert outcome["calendar"] == ["connected"]
    assert forms and forms[0]["client_id"] == GOOGLE_ID
    assert forms[0]["client_secret"] == "workspace-secret"

    login(client, data)
    assert provider_view(client.get("/api/integrations/calendar"))["connected_members"] == 1


def test_the_provider_returns_people_to_integrations(calendars):
    client, db, data, _ = calendars
    _, email = member(db, data)
    sign_in(client, email)
    started = client.post("/api/calendar/connect/google", json={})
    state = parse_qs(urlparse(started.json()["url"]).query)["state"][0]
    back = client.get(
        "/api/calendar/callback/google",
        params={"state": state, "code": "good-code"},
        follow_redirects=False,
    )
    assert urlparse(back.headers["location"]).path == "/integrations/calendar"


def test_microsoft_uses_the_workspace_directory(calendars):
    client, db, data, _ = calendars
    login(client, data)
    saved = set_up(client, "microsoft", client_secret="ms-secret", tenant="contoso.onmicrosoft.com")
    assert saved.status_code == 200, saved.text
    assert provider_view(saved, "microsoft")["tenant"] == "contoso.onmicrosoft.com"
    # Left blank, the directory is any work or school account.
    assert set_up(client, "microsoft", tenant="").json()["providers"][1]["tenant"] == (
        "organizations"
    )
    set_up(client, "microsoft", tenant="contoso.onmicrosoft.com")

    _, email = member(db, data)
    sign_in(client, email)
    started = client.post("/api/calendar/connect/microsoft", json={})
    assert started.status_code == 200, started.text
    url = urlparse(started.json()["url"])
    assert url.netloc == "login.microsoftonline.com"
    assert url.path == "/contoso.onmicrosoft.com/oauth2/v2.0/authorize"
    assert parse_qs(url.query)["client_id"] == [MICROSOFT_ID]


@pytest.mark.parametrize(
    ("provider", "fields", "expected"),
    [
        ("google", {"client_id": "not-a-google-id", "client_secret": "s"}, "googleusercontent"),
        ("microsoft", {"client_id": "contoso", "client_secret": "s"}, "GUID"),
        ("google", {}, "Paste the client secret"),
        ("microsoft", {"client_secret": "s", "tenant": "../evil"}, "tenant"),
    ],
)
def test_a_setup_that_cannot_work_is_refused(calendars, provider, fields, expected):
    client, _, data, _ = calendars
    login(client, data)
    refused = set_up(client, provider, **fields)
    assert refused.status_code == 422 and expected in refused.json()["detail"]


def test_a_new_client_id_needs_its_secret_but_switching_off_keeps_the_saved_one(calendars):
    client, db, data, _ = calendars
    login(client, data)
    assert set_up(client, client_secret="first").status_code == 200
    other = "999-other.apps.googleusercontent.com"
    refused = set_up(client, client_id=other)
    assert refused.status_code == 422 and "needs its client secret" in refused.json()["detail"]

    off = set_up(client, is_enabled=False)
    assert off.status_code == 200
    view = provider_view(off)
    assert view["is_enabled"] is False and "turned off" in view["problem"]
    stored = db.execute(
        "select client_secret_ct from calendar_provider_setting where org_id = %s",
        (data["org"],),
    ).fetchone()["client_secret_ct"]
    assert calendar_sync.unseal(stored) == "first"


def test_switching_a_provider_off_stops_connections_but_never_disconnecting(calendars):
    client, db, data, fake = calendars
    login(client, data)
    set_up(client, client_secret="workspace-secret")
    fake.grant_scope["google"] = calendar_sync.GOOGLE_WRITE_SCOPES
    _, email = member(db, data)
    sign_in(client, email)
    connect(client, can_write=True)

    login(client, data)
    set_up(client, is_enabled=False)
    sign_in(client, email)
    mine = client.get("/api/calendar/me").json()
    google = next(p for p in mine["providers"] if p["provider"] == "google")
    assert google["available"] is False and "turned off" in google["reason"]
    # The server still configures Google, but the workspace's choice wins.
    refused = client.post("/api/calendar/connect/google", json={})
    assert refused.status_code == 409 and "turned off" in refused.json()["detail"]
    # openATS cannot reach the calendar to remove its events, yet the member can leave.
    assert client.delete("/api/calendar/me").status_code == 204


def test_removing_the_workspace_setup_falls_back_to_the_server(calendars):
    client, _, data, _ = calendars
    login(client, data)
    set_up(client, client_secret="workspace-secret")
    removed = client.delete("/api/integrations/calendar/google")
    assert removed.status_code == 200
    assert provider_view(removed)["source"] == "server"
    assert client.delete("/api/integrations/calendar/google").status_code == 404


def test_without_any_setup_members_are_pointed_to_integrations(http, monkeypatch):
    client, db, data = http
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://ats.example.test")
    monkeypatch.setenv("CALENDAR_TOKEN_KEYS", Fernet.generate_key().decode())
    for name in ("GOOGLE", "MICROSOFT"):
        monkeypatch.setenv(f"{name}_CALENDAR_CLIENT_ID", "")
        monkeypatch.setenv(f"{name}_CALENDAR_CLIENT_SECRET", "")
    settings.cache_clear()
    login(client, data)
    view = provider_view(client.get("/api/integrations/calendar"))
    assert view["source"] == "none" and "Integrations" in view["problem"]


def test_without_encryption_keys_ats_seals_with_a_key_of_its_own(http, monkeypatch, tmp_path):
    client, db, data = http
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://ats.example.test")
    # Empty rather than unset, so a developer's .env cannot supply them.
    monkeypatch.setenv("CALENDAR_TOKEN_KEYS", "")
    settings.cache_clear()
    login(client, data)
    assert client.get("/api/integrations/calendar").json()["prerequisite"] is None
    saved = set_up(client, client_secret="very-secret")
    assert saved.status_code == 200, saved.text
    assert provider_view(saved)["source"] == "workspace"
    stored = db.execute(
        "select client_secret_ct from calendar_provider_setting where org_id = %s",
        (data["org"],),
    ).fetchone()["client_secret_ct"]
    assert stored and "very-secret" not in stored
    # The key is kept in SECRET_KEY_FILE, which the fixture points away from the checkout.
    assert (tmp_path / "secret.key").exists()


def test_only_administrators_set_up_calendars(calendars):
    client, db, data, _ = calendars
    _, email = member(db, data)
    sign_in(client, email)
    assert client.get("/api/integrations/calendar").status_code == 403
    assert set_up(client, client_secret="s").status_code == 403
    assert client.delete("/api/integrations/calendar/google").status_code == 403
    assert client.get("/api/integrations/status").status_code == 403


def test_the_status_overview_reports_every_integration(calendars, monkeypatch):
    client, _, data, _ = calendars
    # Stated, not assumed: a developer's .env may switch either on.
    monkeypatch.setenv("EMAIL_BACKEND", "disabled")
    monkeypatch.setenv("GOOGLE_INDEXING_CREDENTIALS_FILE", "")
    settings.cache_clear()
    login(client, data)
    response = client.get("/api/integrations/status")
    assert response.status_code == 200, response.text
    status = response.json()
    assert [p["provider"] for p in status["calendar"]["providers"]] == ["google", "microsoft"]
    assert status["email"]["outgoing"] == "disabled" and status["email"]["ready"] is False
    assert status["single_sign_on"] == {"providers": 0, "active": 0, "verified_domains": 0}
    assert status["job_boards"]["careers_path"] == f"/careers/{data['slug']}"
    assert status["job_boards"]["indexing"] == "off"
    assert status["developers"]["active_api_keys"] == 0
