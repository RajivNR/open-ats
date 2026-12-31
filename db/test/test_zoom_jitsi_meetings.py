"""Zoom meetings made through the organization's Zoom app, and Jitsi rooms (0117)."""

from __future__ import annotations

import datetime as dt
import json
import uuid

import httpx
import pytest
from test_calendar_sync import iso, member, soon
from test_http import apply, login
from test_http import http as http

from ats.core import zoom_meetings

JOIN = "https://us06web.zoom.us/j/81234567890?pwd=abc"
REAL_CLIENT = httpx.AsyncClient


class FakeZoom:
    """Zoom's token and meetings endpoints, as far as openATS uses them."""

    def __init__(self) -> None:
        self.meetings: dict[str, dict] = {}
        self.deleted: list[str] = []
        self.accept_credentials = True
        self.next_id = 81234567890

    def handle(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url.startswith(zoom_meetings.TOKEN_URL):
            if not self.accept_credentials:
                return httpx.Response(400, json={"reason": "Invalid client_id or client_secret"})
            return httpx.Response(200, json={"access_token": "tok", "expires_in": 3600})
        assert request.headers["authorization"] == "Bearer tok"
        if request.method == "POST" and url.endswith("/users/me/meetings"):
            meeting_id = str(self.next_id)
            self.next_id += 1
            self.meetings[meeting_id] = json.loads(request.content)
            return httpx.Response(201, json={"id": int(meeting_id), "join_url": JOIN})
        meeting_id = url.rsplit("/", 1)[-1]
        if request.method == "PATCH":
            if meeting_id not in self.meetings:
                return httpx.Response(404, json={"message": "Meeting does not exist"})
            self.meetings[meeting_id].update(json.loads(request.content))
            return httpx.Response(204)
        if request.method == "DELETE":
            self.deleted.append(meeting_id)
            self.meetings.pop(meeting_id, None)
            return httpx.Response(204)
        return httpx.Response(500)


@pytest.fixture
def zoom(http, monkeypatch):
    client, db, data = http
    login(client, data)
    fake = FakeZoom()

    def make(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(fake.handle)
        return REAL_CLIENT(*args, **kwargs)

    monkeypatch.setattr(zoom_meetings.httpx, "AsyncClient", make)
    zoom_meetings._tokens.clear()
    return client, db, data, fake


def set_up_zoom(client, **extra):
    return client.put("/api/integrations/video-meetings", json={
        "zoom_account_id": "acct-1", "zoom_client_id": "client-1",
        "zoom_client_secret": "s3cret", **extra,
    })


def schedule(client, db, data, **fields):
    ivy, _ = member(db, data)
    application = apply(client, data)
    start = soon(3, 14)
    # Applying again with the same email reuses the application, so each
    # interview gets a title of its own to be found by.
    title = f"Systems interview {uuid.uuid4().hex[:6]}"
    response = client.post(f"/api/applications/{application}/interviews", json={
        "kind": "technical", "title": title,
        "scheduled_start": iso(start), "scheduled_end": iso(start + dt.timedelta(minutes=45)),
        "timezone": "Asia/Kolkata", "participant_user_ids": [str(ivy)], **fields,
    })
    assert response.status_code == 201, response.text
    [made] = [row for row in response.json() if row["title"] == title]
    return application, made


def interview(client, application, interview_id):
    rows = client.get(f"/api/applications/{application}/interviews").json()
    [row] = [row for row in rows if row["id"] == interview_id]
    return row


def test_a_jitsi_room_is_made_at_once_on_the_organizations_server(zoom):
    client, db, data, _ = zoom
    assert client.get("/api/interviews/meeting-options").json() == {
        "zoom": False, "jitsi_base_url": "https://meet.jit.si"}
    application, made = schedule(client, db, data, meeting="jitsi")
    assert made["meeting_provider"] == "jitsi"
    assert made["video_url"].startswith("https://meet.jit.si/interview-")
    assert len(made["video_url"].rsplit("-", 1)[-1]) == 32  # a random UUID, unguessable

    saved = client.put("/api/integrations/video-meetings",
                       json={"jitsi_base_url": "https://jitsi.example.org/"})
    assert saved.status_code == 200 and saved.json()["jitsi_base_url"] == "https://jitsi.example.org"
    _, second = schedule(client, db, data, meeting="jitsi")
    assert second["video_url"].startswith("https://jitsi.example.org/interview-")
    assert second["video_url"] != made["video_url"]

    bad = client.put("/api/integrations/video-meetings", json={"jitsi_base_url": "http://x"})
    assert bad.status_code == 422


def test_zoom_must_be_set_up_and_the_credentials_are_checked_first(zoom):
    client, db, data, fake = zoom
    application = apply(client, data)
    ivy, _ = member(db, data)
    refused = client.post(f"/api/applications/{application}/interviews", json={
        "kind": "technical", "title": "Call", "participant_user_ids": [str(ivy)],
        "scheduled_start": iso(soon(2, 10)), "scheduled_end": iso(soon(2, 11)),
        "timezone": "UTC", "meeting": "zoom",
    })
    assert refused.status_code == 422 and "Zoom is not set up" in refused.text

    fake.accept_credentials = False
    wrong = set_up_zoom(client)
    assert wrong.status_code == 422 and "client secret" in wrong.text
    fake.accept_credentials = True
    saved = set_up_zoom(client)
    assert saved.status_code == 200, saved.text
    assert saved.json()["zoom"] == {"account_id": "acct-1", "client_id": "client-1",
                                    "status": "ok", "last_error": None}
    assert "s3cret" not in saved.text
    sealed = db.execute(
        "select zoom_secret_sealed from video_meeting_setting where org_id = %s", (data["org"],)
    ).fetchone()
    assert "s3cret" not in sealed["zoom_secret_sealed"]
    assert client.get("/api/interviews/meeting-options").json()["zoom"] is True

    # Saving again without the secret keeps it.
    kept = client.put("/api/integrations/video-meetings", json={
        "zoom_account_id": "acct-1", "zoom_client_id": "client-1"})
    assert kept.status_code == 200 and kept.json()["zoom"]["status"] == "ok"
    # A different app needs its own secret.
    other = client.put("/api/integrations/video-meetings", json={
        "zoom_account_id": "acct-2", "zoom_client_id": "client-1"})
    assert other.status_code == 422


def test_a_zoom_meeting_is_made_moved_and_deleted_with_the_interview(zoom):
    client, db, data, fake = zoom
    assert set_up_zoom(client).status_code == 200
    application, made = schedule(client, db, data, meeting="zoom", send_invites=True)
    assert made["meeting_provider"] == "zoom" and made["video_url"] is None

    assert client.portal.call(zoom_meetings.sync_zoom_meetings) == 1
    [(meeting_id, body)] = fake.meetings.items()
    assert body["duration"] == 45 and body["timezone"] == "Asia/Kolkata"
    assert body["start_time"].endswith("Z") and body["settings"]["waiting_room"] is True
    row = interview(client, application, made["id"])
    assert row["video_url"] == JOIN and row["meeting_error"] is None
    assert client.portal.call(zoom_meetings.sync_zoom_meetings) == 0  # nothing changed

    later = soon(4, 9)
    moved = client.patch(f"/api/applications/{application}/interviews/{made['id']}", json={
        "scheduled_start": iso(later), "scheduled_end": iso(later + dt.timedelta(hours=1))})
    assert moved.status_code == 200, moved.text
    assert client.portal.call(zoom_meetings.sync_zoom_meetings) == 1
    assert fake.meetings[meeting_id]["duration"] == 60
    assert len(fake.meetings) == 1  # moved, not made again

    cancelled = client.patch(f"/api/applications/{application}/interviews/{made['id']}",
                             json={"status": "cancelled", "cancelled_reason": "Role paused"})
    assert cancelled.status_code == 200, cancelled.text
    assert client.portal.call(zoom_meetings.sync_zoom_meetings) == 1
    assert fake.deleted == [meeting_id]
    assert interview(client, application, made["id"])["video_url"] is None


def test_a_pasted_link_replacing_zoom_is_kept_and_the_meeting_deleted(zoom):
    client, db, data, fake = zoom
    assert set_up_zoom(client).status_code == 200
    application, made = schedule(client, db, data, meeting="zoom")
    client.portal.call(zoom_meetings.sync_zoom_meetings)
    [meeting_id] = fake.meetings

    pasted = "https://whereby.com/our-room"
    changed = client.patch(f"/api/applications/{application}/interviews/{made['id']}",
                           json={"video_url": pasted})
    assert changed.status_code == 200, changed.text
    row = interview(client, application, made["id"])
    assert row["video_url"] == pasted and row["meeting_provider"] is None
    client.portal.call(zoom_meetings.sync_zoom_meetings)
    assert fake.deleted == [meeting_id]


def test_zoom_failing_says_why_after_a_few_tries(zoom):
    client, db, data, fake = zoom
    assert set_up_zoom(client).status_code == 200
    application, made = schedule(client, db, data, meeting="zoom")
    fake.accept_credentials = False
    zoom_meetings._tokens.clear()
    for _ in range(4):
        db.execute("update interview set zoom_next_attempt_at = now() where id = %s", (made["id"],))
        assert client.portal.call(zoom_meetings.sync_zoom_meetings) == 0
    row = interview(client, application, made["id"])
    assert row["video_url"] is None and "Zoom did not accept" in row["meeting_error"]
    setup = client.get("/api/integrations/video-meetings").json()
    assert setup["zoom"]["status"] == "error"
