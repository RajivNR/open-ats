"""Connected calendars: the OAuth round trip, tokens at rest, and busy time in scheduling.

Google and Microsoft are replaced by a fake behind the HTTP client, which
answers the requests openATS makes as each provider documents them. Nothing here
proves a live provider accepts them; that is a deployment check.
"""

from __future__ import annotations

import datetime as dt
import json
import uuid
from urllib.parse import parse_qs, urlparse

import httpx
import psycopg
import pytest
from cryptography.fernet import Fernet
from test_http import PASSWORD, add_member, apply, login
from test_http import http as http

from ats.config import settings
from ats.core import calendar_sync

EVERY_DAY = [{"weekday": d, "start": "09:00", "end": "17:00"} for d in range(1, 8)]


def soon(days: int, hour: int) -> dt.datetime:
    base = dt.datetime.now(dt.UTC).replace(minute=0, second=0, microsecond=0)
    return (base + dt.timedelta(days=days)).replace(hour=hour)


def iso(value: dt.datetime) -> str:
    return value.isoformat().replace("+00:00", "Z")


class FakeProviders:
    """Google and Microsoft, as far as openATS talks to them."""

    def __init__(self) -> None:
        self.google_busy: list[tuple[dt.datetime, dt.datetime]] = []
        self.outlook_events: list[dict] = []
        self.dead_refresh: set[str] = set()
        self.calls: list[str] = []
        self.revoked: list[str] = []
        self.written: dict[str, dict] = {}
        self.write_status: int | None = None
        self.issued = 0
        self.grant_scope = {
            "google": calendar_sync.GOOGLE_READ_SCOPES,
            "microsoft": "https://graph.microsoft.com/Calendars.ReadBasic User.Read openid email",
        }

    def _token(self, provider: str, form: dict[str, str]) -> httpx.Response:
        if form["grant_type"] == "refresh_token":
            if form["refresh_token"] in self.dead_refresh:
                return httpx.Response(
                    400, json={"error": "invalid_grant", "error_description": "secret"}
                )
            self.issued += 1
            body = {"access_token": f"{provider}-access-{self.issued}", "expires_in": 3600}
            if provider == "microsoft":
                body["refresh_token"] = f"microsoft-refresh-{self.issued}"
            return httpx.Response(200, json=body)
        assert form["code_verifier"] and form["client_secret"]
        assert form["redirect_uri"] == f"https://ats.example.test/api/calendar/callback/{provider}"
        if form["code"] == "no-refresh":
            return httpx.Response(
                200,
                json={"access_token": "x", "expires_in": 3600, "scope": self.grant_scope[provider]},
            )
        self.issued += 1
        return httpx.Response(
            200,
            json={
                "access_token": f"{provider}-access-{self.issued}",
                "refresh_token": f"{provider}-refresh-{self.issued}",
                "expires_in": 3600,
                "scope": "openid email"
                if form["code"] == "declined"
                else self.grant_scope[provider],
            },
        )

    def handle(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        self.calls.append(f"{request.method} {url.split('?')[0]}")
        form = (
            {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
            if request.method == "POST"
            else {}
        )
        if url == calendar_sync.GOOGLE_TOKEN:
            return self._token("google", form)
        if url == "https://login.microsoftonline.com/common/oauth2/v2.0/token":
            return self._token("microsoft", form)
        if url == calendar_sync.GOOGLE_REVOKE:
            self.revoked.append(form["token"])
            return httpx.Response(200)
        if url == calendar_sync.GOOGLE_USERINFO:
            return httpx.Response(200, json={"email": "ivy@gmail.test"})
        if url.startswith(f"{calendar_sync.GRAPH}/me?"):
            return httpx.Response(200, json={"mail": None, "userPrincipalName": "ivy@outlook.test"})
        if url == calendar_sync.GOOGLE_FREEBUSY:
            assert request.headers["authorization"].startswith("Bearer google-access-")
            body = json.loads(request.content)
            assert body["items"] == [{"id": "primary"}]
            return httpx.Response(
                200,
                json={
                    "calendars": {
                        "primary": {
                            "busy": [
                                {"start": iso(start), "end": iso(end)}
                                for start, end in self.google_busy
                            ]
                        }
                    }
                },
            )
        google_events = "https://www.googleapis.com/calendar/v3/calendars/primary/events"
        if url.startswith(google_events):
            if self.write_status:
                return httpx.Response(self.write_status)
            event_id = url.split("/events/", 1)[1].split("?", 1)[0] if "/events/" in url else ""
            if request.method == "POST":
                body = json.loads(request.content)
                event_id = body["id"]
                if event_id in self.written:
                    return httpx.Response(409)
                self.written[event_id] = body
                return httpx.Response(200, json={"id": event_id})
            if request.method == "PUT":
                self.written[event_id] = json.loads(request.content)
                return httpx.Response(200, json={"id": event_id})
            if request.method == "DELETE":
                existed = self.written.pop(event_id, None)
                return httpx.Response(204 if existed else 404)
        if url == f"{calendar_sync.GRAPH}/me/calendar/events" and request.method == "POST":
            body = json.loads(request.content)
            event_id = f"outlook-{body['transactionId']}"
            self.written[event_id] = body
            return httpx.Response(201, json={"id": event_id})
        if url.startswith(f"{calendar_sync.GRAPH}/me/events/"):
            event_id = url.rsplit("/", 1)[-1]
            if request.method == "PATCH":
                self.written[event_id] = json.loads(request.content)
                return httpx.Response(200, json={"id": event_id})
            if request.method == "DELETE":
                existed = self.written.pop(event_id, None)
                return httpx.Response(204 if existed else 404)
        if url.startswith(f"{calendar_sync.GRAPH}/me/calendarView"):
            assert request.headers["prefer"] == 'outlook.timezone="UTC"'
            if "page=2" in url:
                return httpx.Response(200, json={"value": self.outlook_events[1:]})
            return httpx.Response(
                200,
                json={
                    "value": self.outlook_events[:1],
                    "@odata.nextLink": f"{calendar_sync.GRAPH}/me/calendarView?page=2",
                },
            )
        return httpx.Response(404)


@pytest.fixture
def calendars(http, monkeypatch):
    client, db, data = http
    monkeypatch.setenv("CALENDAR_TOKEN_KEYS", Fernet.generate_key().decode())
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://ats.example.test")
    for prefix in ("GOOGLE", "MICROSOFT"):
        monkeypatch.setenv(f"{prefix}_CALENDAR_CLIENT_ID", f"{prefix.lower()}-client")
        monkeypatch.setenv(f"{prefix}_CALENDAR_CLIENT_SECRET", f"{prefix.lower()}-secret")
    settings.cache_clear()
    fake = FakeProviders()
    monkeypatch.setattr(
        calendar_sync,
        "http_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(fake.handle)),
    )
    return client, db, data, fake


def member(db, data, name="Ivy Interviewer"):
    email = f"ivy-{uuid.uuid4().hex[:8]}@example.test"
    return add_member(db, data["org"], "interviewer", email, name), email


def sign_in(client, email):
    client.cookies.clear()
    response = client.post("/api/auth/login", json={"email": email, "password": PASSWORD})
    assert response.status_code == 200, response.text


def connect(client, provider="google", code="good-code", can_write=False):
    started = client.post(f"/api/calendar/connect/{provider}", json={"can_write": can_write})
    assert started.status_code == 200, started.text
    query = parse_qs(urlparse(started.json()["url"]).query)
    back = client.get(
        f"/api/calendar/callback/{provider}",
        params={"state": query["state"][0], "code": code},
        follow_redirects=False,
    )
    assert back.status_code == 303
    return query, parse_qs(urlparse(back.headers["location"]).query)


def test_tokens_are_sealed_and_a_rotated_key_still_opens_them(monkeypatch):
    old, new = Fernet.generate_key().decode(), Fernet.generate_key().decode()
    monkeypatch.setenv("CALENDAR_TOKEN_KEYS", old)
    settings.cache_clear()
    sealed = calendar_sync.seal("refresh-me")
    assert "refresh-me" not in sealed
    monkeypatch.setenv("CALENDAR_TOKEN_KEYS", f"{new},{old}")
    settings.cache_clear()
    assert calendar_sync.unseal(sealed) == "refresh-me"
    monkeypatch.setenv("CALENDAR_TOKEN_KEYS", new)
    settings.cache_clear()
    with pytest.raises(calendar_sync.ConnectionRevoked):
        calendar_sync.unseal(sealed)
    settings.cache_clear()


def test_a_member_connects_google_and_nothing_readable_is_stored(calendars):
    client, db, data, fake = calendars
    ivy, email = member(db, data)
    sign_in(client, email)
    query, outcome = connect(client)
    assert query["scope"] == [calendar_sync.GOOGLE_READ_SCOPES]
    assert query["access_type"] == ["offline"] and query["code_challenge_method"] == ["S256"]
    assert query["redirect_uri"] == ["https://ats.example.test/api/calendar/callback/google"]
    assert outcome == {"calendar": ["connected"], "message": ["ivy@gmail.test"]}

    mine = client.get("/api/calendar/me").json()
    assert mine["connection"]["provider"] == "google"
    assert mine["connection"]["account_email"] == "ivy@gmail.test"
    assert (mine["connection"]["status"], mine["connection"]["can_write"]) == ("active", False)
    assert [p["available"] for p in mine["providers"]] == [True, True]

    stored = db.execute(
        "select refresh_token_ct, access_token_ct from calendar_connection where user_id = %s",
        (ivy,),
    ).fetchone()
    assert "google-refresh" not in stored["refresh_token_ct"]
    assert calendar_sync.unseal(stored["refresh_token_ct"]).startswith("google-refresh-")
    # The application role cannot read the token columns, even for its own row.
    db.execute("set role ats_app")
    try:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with db.transaction():
                db.execute("select refresh_token_ct from calendar_connection")
    finally:
        db.execute("reset role")


def test_a_callback_is_single_use_and_bound_to_the_member_who_started_it(calendars):
    client, db, data, _ = calendars
    _, ivy_email = member(db, data)
    _, bo_email = member(db, data, "Bo Other")
    sign_in(client, ivy_email)
    started = client.post("/api/calendar/connect/google", json={})
    state = parse_qs(urlparse(started.json()["url"]).query)["state"][0]

    sign_in(client, bo_email)
    stolen = client.get(
        "/api/calendar/callback/google",
        params={"state": state, "code": "good-code"},
        follow_redirects=False,
    )
    assert parse_qs(urlparse(stolen.headers["location"]).query)["calendar"] == ["error"]
    assert client.get("/api/calendar/me").json()["connection"] is None

    sign_in(client, ivy_email)
    first = client.get(
        "/api/calendar/callback/google",
        params={"state": state, "code": "good-code"},
        follow_redirects=False,
    )
    assert parse_qs(urlparse(first.headers["location"]).query)["calendar"] == ["connected"]
    again = client.get(
        "/api/calendar/callback/google",
        params={"state": state, "code": "good-code"},
        follow_redirects=False,
    )
    assert "already used" in parse_qs(urlparse(again.headers["location"]).query)["message"][0]

    client.cookies.clear()
    signed_out = client.get(
        "/api/calendar/callback/google",
        params={"state": state, "code": "good-code"},
        follow_redirects=False,
    )
    assert "Sign in" in parse_qs(urlparse(signed_out.headers["location"]).query)["message"][0]


@pytest.mark.parametrize(
    ("code", "error", "expected"),
    [
        ("declined", "", "Calendar access was not granted"),
        ("no-refresh", "", "did not grant ongoing access"),
        ("", "access_denied", "cancelled"),
    ],
)
def test_a_connection_without_calendar_access_is_refused(calendars, code, error, expected):
    client, db, data, _ = calendars
    _, email = member(db, data)
    sign_in(client, email)
    started = client.post("/api/calendar/connect/google", json={})
    state = parse_qs(urlparse(started.json()["url"]).query)["state"][0]
    back = client.get(
        "/api/calendar/callback/google",
        params={"state": state, "code": code, "error": error},
        follow_redirects=False,
    )
    outcome = parse_qs(urlparse(back.headers["location"]).query)
    assert outcome["calendar"] == ["error"] and expected in outcome["message"][0]
    assert client.get("/api/calendar/me").json()["connection"] is None


def test_google_busy_time_keeps_clashing_times_off_the_candidates_page(calendars):
    client, db, data, fake = calendars
    ivy, email = member(db, data, "Ivy Google")
    sign_in(client, email)
    assert (
        client.put("/api/availability/me", json={"timezone": "UTC", "hours": EVERY_DAY}).status_code
        == 200
    )
    connect(client)
    day = soon(3, 0)
    fake.google_busy = [(day.replace(hour=10), day.replace(hour=11, minute=30))]

    login(client, data)
    application = apply(client, data)
    window = {"window_start": iso(day), "window_end": iso(day + dt.timedelta(days=1))}
    base = {
        "kind": "technical",
        "title": "Design",
        "duration_minutes": 60,
        "timezone": "UTC",
        "min_notice_minutes": 0,
        "participant_user_ids": [str(ivy)],
    }
    preview = client.post(
        f"/api/applications/{application}/scheduling-requests/preview",
        json={**base, "mode": "availability", **window},
    ).json()
    starts = [s["start"][11:16] for s in preview["slots"]]
    assert "09:00" in starts and "10:00" not in starts and "11:00" not in starts
    assert "11:30" in starts and preview["unreadable_calendars"] == []

    offered = client.post(
        f"/api/applications/{application}/scheduling-requests/preview",
        json={
            **base,
            "mode": "offered_times",
            "offered_starts": [iso(day.replace(hour=10)), iso(day.replace(hour=14))],
        },
    ).json()
    assert [s["busy"] for s in offered["slots"]] == [["Ivy Google"], []]
    last_read = db.execute(
        "select last_read_at from calendar_connection where user_id = %s", (ivy,)
    ).fetchone()["last_read_at"]
    assert last_read is not None

    # Booked at 14:00, the interview shows in Google too. Moving it to 14:30 is
    # not a clash with itself.
    created = client.post(
        f"/api/applications/{application}/scheduling-requests",
        json={**base, "mode": "availability", "email_candidate": False, **window},
    )
    token = created.json()["link"].rsplit("/", 1)[-1]
    client.cookies.clear()
    assert (
        client.post(
            f"/api/scheduling/{token}/book", json={"start": iso(day.replace(hour=14))}
        ).status_code
        == 200
    )
    fake.google_busy.append((day.replace(hour=14), day.replace(hour=15)))
    moved = client.post(
        f"/api/scheduling/{token}/book", json={"start": iso(day.replace(hour=14, minute=30))}
    )
    assert moved.status_code == 200, moved.text


def test_expired_access_is_refreshed_and_a_revoked_grant_is_reported_not_guessed(calendars):
    client, db, data, fake = calendars
    ivy, email = member(db, data, "Ivy Lapsed")
    sign_in(client, email)
    client.put("/api/availability/me", json={"timezone": "UTC", "hours": EVERY_DAY})
    connect(client)
    db.execute(
        "update calendar_connection set access_expires_at = now() - interval '1 minute'"
        " where user_id = %s",
        (ivy,),
    )
    login(client, data)
    application = apply(client, data)
    day = soon(3, 0)
    body = {
        "kind": "technical",
        "title": "Design",
        "duration_minutes": 60,
        "timezone": "UTC",
        "min_notice_minutes": 0,
        "participant_user_ids": [str(ivy)],
        "mode": "availability",
        "window_start": iso(day),
        "window_end": iso(day + dt.timedelta(days=1)),
    }
    url = f"/api/applications/{application}/scheduling-requests/preview"
    assert client.post(url, json=body).json()["unreadable_calendars"] == []
    assert fake.calls.count(f"POST {calendar_sync.GOOGLE_TOKEN}") == 2  # connect, then refresh
    fresh = db.execute(
        "select access_token_ct, access_expires_at from calendar_connection where user_id = %s",
        (ivy,),
    ).fetchone()
    assert calendar_sync.unseal(fresh["access_token_ct"]) == f"google-access-{fake.issued}"
    assert fresh["access_expires_at"] > dt.datetime.now(dt.UTC)

    stored = db.execute(
        "select refresh_token_ct from calendar_connection where user_id = %s", (ivy,)
    ).fetchone()
    fake.dead_refresh.add(calendar_sync.unseal(stored["refresh_token_ct"]))
    db.execute(
        "update calendar_connection set access_expires_at = now() - interval '1 minute'"
        " where user_id = %s",
        (ivy,),
    )
    lapsed = client.post(url, json=body).json()
    assert lapsed["unreadable_calendars"] == [
        "Ivy Lapsed: The calendar provider no longer accepts this connection."
    ]
    # Times are still offered as they would be without a connection.
    assert lapsed["slots"]
    row = db.execute(
        "select status::text as status, last_error from calendar_connection where user_id = %s",
        (ivy,),
    ).fetchone()
    assert row["status"] == "revoked" and "no longer accepts" in row["last_error"]
    # A revoked connection is not tried again until the member reconnects.
    calls = len(fake.calls)
    assert client.post(url, json=body).json()["unreadable_calendars"] == []
    assert len(fake.calls) == calls


def test_outlook_busy_time_reads_every_page_and_only_what_blocks_time(calendars):
    client, db, data, fake = calendars
    ivy, email = member(db, data, "Ivy Outlook")
    sign_in(client, email)
    client.put("/api/availability/me", json={"timezone": "UTC", "hours": EVERY_DAY})
    query, outcome = connect(client, "microsoft")
    assert query["scope"] == [calendar_sync.MICROSOFT_READ_SCOPES]
    assert outcome["message"] == ["ivy@outlook.test"]
    day = soon(3, 0)

    def stamp(hour):
        return {
            "dateTime": day.replace(hour=hour).strftime("%Y-%m-%dT%H:%M:%S.0000000"),
            "timeZone": "UTC",
        }

    def event(hour, show_as, cancelled=False):
        return {
            "start": stamp(hour),
            "end": stamp(hour + 1),
            "showAs": show_as,
            "isCancelled": cancelled,
        }

    fake.outlook_events = [
        event(9, "busy"),
        event(11, "free"),
        event(12, "tentative"),
        event(13, "oof", cancelled=True),
        event(15, "oof"),
    ]
    login(client, data)
    application = apply(client, data)
    preview = client.post(
        f"/api/applications/{application}/scheduling-requests/preview",
        json={
            "kind": "technical",
            "title": "Design",
            "duration_minutes": 60,
            "timezone": "UTC",
            "min_notice_minutes": 0,
            "participant_user_ids": [str(ivy)],
            "mode": "availability",
            "window_start": iso(day),
            "window_end": iso(day + dt.timedelta(days=1)),
        },
    ).json()
    starts = [s["start"][11:16] for s in preview["slots"]]
    # Free 10-12, 13-15 and 16-17: tentative and out of office block time;
    # free and cancelled events do not.
    assert starts == ["10:00", "10:30", "11:00", "13:00", "13:30", "14:00", "16:00"]


def test_disconnecting_removes_the_connection_and_revokes_the_google_grant(calendars):
    client, db, data, fake = calendars
    ivy, email = member(db, data)
    sign_in(client, email)
    connect(client)
    assert client.delete("/api/calendar/me").status_code == 204
    assert client.get("/api/calendar/me").json()["connection"] is None
    assert fake.revoked and fake.revoked[0].startswith("google-refresh-")
    assert client.delete("/api/calendar/me").status_code == 404
    assert (
        db.execute(
            "select count(*) as n from calendar_connection where user_id = %s", (ivy,)
        ).fetchone()["n"]
        == 0
    )


@pytest.mark.parametrize("provider", ["google", "microsoft"])
def test_opted_in_interviews_are_created_updated_and_removed_idempotently(calendars, provider):
    client, db, data, fake = calendars
    ivy, email = member(db, data, f"Ivy {provider.title()}")
    fake.grant_scope[provider] = (
        calendar_sync.GOOGLE_WRITE_SCOPES
        if provider == "google"
        else calendar_sync.MICROSOFT_WRITE_SCOPES
    )
    sign_in(client, email)
    query, _ = connect(client, provider, can_write=True)
    expected_scope = (
        calendar_sync.GOOGLE_WRITE_SCOPES
        if provider == "google"
        else calendar_sync.MICROSOFT_WRITE_SCOPES
    )
    assert query["scope"] == [expected_scope]

    login(client, data)
    application = apply(client, data)
    start = soon(3, 14)
    scheduled = client.post(
        f"/api/applications/{application}/interviews",
        json={
            "kind": "technical",
            "title": "Architecture interview",
            "scheduled_start": iso(start),
            "scheduled_end": iso(start + dt.timedelta(hours=1)),
            "timezone": "UTC",
            "video_url": "https://meet.example.test/room",
            "participant_user_ids": [str(ivy)],
        },
    )
    assert scheduled.status_code == 201, scheduled.text
    [interview] = scheduled.json()
    assert interview["calendar_events"][0]["status"] == "pending"
    sign_in(client, email)
    mine = client.get("/api/calendar/me").json()["connection"]
    assert mine["pending_writes"] == 1 and mine["failed_writes"] == 0
    login(client, data)

    # Model a provider create that succeeded just before the worker crashed.
    # Google then answers 409; the stable id lets the retry update that event.
    if provider == "google":
        ids = db.execute(
            "select s.interview_id, s.connection_id from calendar_event_sync s"
            " where s.interview_id=%s",
            (interview["id"],),
        ).fetchone()
        retry_id = f"ats{ids['interview_id'].hex}{ids['connection_id'].hex}"
        fake.written[retry_id] = {"summary": "stale"}

    assert client.portal.call(calendar_sync.sync_calendar_events) == 1
    assert len(fake.written) == 1
    event_id, event = next(iter(fake.written.items()))
    summary_key = "summary" if provider == "google" else "subject"
    assert event[summary_key].startswith("Architecture interview")
    assert "attendees" not in event

    changed = client.patch(
        f"/api/applications/{application}/interviews/{interview['id']}",
        json={"location_text": "Room 12"},
    )
    assert changed.status_code == 200, changed.text
    assert client.portal.call(calendar_sync.sync_calendar_events) == 1
    assert len(fake.written) == 1 and event_id in fake.written
    location = fake.written[event_id]["location"]
    assert location == "Room 12" if provider == "google" else location["displayName"] == "Room 12"
    if provider == "microsoft":
        assert "transactionId" not in fake.written[event_id]

    cancelled = client.patch(
        f"/api/applications/{application}/interviews/{interview['id']}",
        json={"status": "cancelled", "cancelled_reason": "Plans changed"},
    )
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()[0]["calendar_events"][0]["action"] == "delete"
    assert client.portal.call(calendar_sync.sync_calendar_events) == 1
    assert fake.written == {}
    assert db.execute(
        "select count(*) as n from calendar_event_sync where interview_id=%s",
        (interview["id"],),
    ).fetchone()["n"] == 0


def test_a_provider_that_withdraws_write_access_stops_retries_and_asks_for_reconnect(calendars):
    client, db, data, fake = calendars
    ivy, email = member(db, data, "Ivy Revoked Writer")
    fake.grant_scope["google"] = calendar_sync.GOOGLE_WRITE_SCOPES
    sign_in(client, email)
    connect(client, "google", can_write=True)
    login(client, data)
    application = apply(client, data)
    start = soon(3, 14)
    [interview] = client.post(
        f"/api/applications/{application}/interviews",
        json={
            "kind": "technical", "title": "Design", "scheduled_start": iso(start),
            "scheduled_end": iso(start + dt.timedelta(hours=1)), "timezone": "UTC",
            "participant_user_ids": [str(ivy)],
        },
    ).json()
    fake.write_status = 403
    assert client.portal.call(calendar_sync.sync_calendar_events) == 1
    state = db.execute(
        "select c.status::text as connection_status, s.status::text as sync_status, s.last_error"
        " from calendar_connection c join calendar_event_sync s on s.connection_id=c.id"
        " where s.interview_id=%s",
        (interview["id"],),
    ).fetchone()
    assert (state["connection_status"], state["sync_status"]) == ("revoked", "failed")
    assert "permission" in state["last_error"]
    assert client.portal.call(calendar_sync.sync_calendar_events) == 0


def test_without_configuration_connecting_says_what_to_set(http, monkeypatch):
    client, db, data = http
    # Empty rather than unset, so a developer's .env cannot supply them.
    monkeypatch.setenv("CALENDAR_TOKEN_KEYS", "")
    monkeypatch.setenv("PUBLIC_BASE_URL", "")
    settings.cache_clear()
    login(client, data)
    options = client.get("/api/calendar/me").json()["providers"]
    assert [o["available"] for o in options] == [False, False]
    # No encryption key to set any more: openATS keeps one of its own.
    assert "site address" in options[0]["reason"]
    assert "CALENDAR_TOKEN_KEYS" not in options[0]["reason"]
    refused = client.post("/api/calendar/connect/google", json={})
    assert refused.status_code == 409 and "site address" in refused.json()["detail"]
    assert client.post("/api/calendar/connect/yahoo", json={}).status_code == 404
