"""Google Meet and Teams links made through a panel member's connected calendar (0107)."""

from __future__ import annotations

import datetime as dt
import json

import httpx
import pytest
from test_calendar_sync import FakeProviders, connect, iso, member, sign_in, soon
from test_calendar_sync import calendars as calendars
from test_http import apply, login
from test_http import http as http

from ats.core import calendar_sync

MEET_LINK = "https://meet.google.com/abc-defg-hij"
TEAMS_LINK = "https://teams.microsoft.com/l/meetup-join/19%3ameeting_abc"


class MeetingProviders(FakeProviders):
    """The same fake providers, now answering meeting requests as Google and Graph do."""

    def __init__(self) -> None:
        super().__init__()
        self.urls: list[str] = []
        self.meet_requests: list[str] = []
        self.teams_for_business = True

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.urls.append(str(request.url))
        response = super().handle(request)
        writes_event = "/calendars/primary/events" in str(request.url) or "/events" in str(
            request.url
        ).replace(calendar_sync.GRAPH, "", 1)
        if (
            request.method not in ("POST", "PUT", "PATCH")
            or response.status_code not in (200, 201)
            or not writes_event
            or str(request.url).startswith(calendar_sync.GOOGLE_TOKEN)
        ):
            return response
        body = json.loads(request.content) if request.content else {}
        saved = response.json() if response.content else {}
        create = (body.get("conferenceData") or {}).get("createRequest")
        if create and "conferenceDataVersion=1" in str(request.url):
            self.meet_requests.append(create["requestId"])
            saved["hangoutLink"] = MEET_LINK
            saved["conferenceData"] = {
                "createRequest": {**create, "status": {"statusCode": "success"}},
                "entryPoints": [{"entryPointType": "video", "uri": MEET_LINK}],
            }
        if body.get("isOnlineMeeting") and self.teams_for_business:
            saved["onlineMeeting"] = {"joinUrl": TEAMS_LINK}
        return httpx.Response(response.status_code, json=saved)


@pytest.fixture
def meetings(calendars, monkeypatch):
    client, db, data, _ = calendars
    fake = MeetingProviders()
    monkeypatch.setattr(
        calendar_sync,
        "http_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(fake.handle)),
    )
    return client, db, data, fake


def interviewer_with_calendar(client, db, data, fake, provider):
    ivy, email = member(db, data, f"Ivy {provider}")
    fake.grant_scope[provider] = (
        calendar_sync.GOOGLE_WRITE_SCOPES
        if provider == "google"
        else calendar_sync.MICROSOFT_WRITE_SCOPES
    )
    sign_in(client, email)
    connect(client, provider, can_write=True)
    login(client, data)
    return ivy


def schedule(client, application, ivy, **fields):
    start = soon(3, 14)
    return client.post(
        f"/api/applications/{application}/interviews",
        json={
            "kind": "technical",
            "title": "Systems interview",
            "scheduled_start": iso(start),
            "scheduled_end": iso(start + dt.timedelta(hours=1)),
            "timezone": "UTC",
            "participant_user_ids": [str(ivy)],
            **fields,
        },
    )


def waiting_invites(db, interview_id):
    return db.execute(
        "select count(*) as n from sendable_interview_invites(true, 100) s"
        " join interview_invite i on i.id = s.id where i.interview_id = %s",
        (interview_id,),
    ).fetchone()["n"]


def test_a_google_meet_link_is_made_once_and_the_invitations_wait_for_it(meetings):
    client, db, data, fake = meetings
    ivy = interviewer_with_calendar(client, db, data, fake, "google")
    application = apply(client, data)
    scheduled = schedule(client, application, ivy, meeting="google_meet", send_invites=True)
    assert scheduled.status_code == 201, scheduled.text
    [interview] = scheduled.json()
    assert interview["meeting_provider"] == "google_meet" and interview["video_url"] is None
    assert db.execute(
        "select count(*) as n from interview_invite where interview_id=%s", (interview["id"],)
    ).fetchone()["n"] >= 1
    assert waiting_invites(db, interview["id"]) == 0  # held until the link exists

    client.portal.call(calendar_sync.sync_calendar_events)
    assert any("conferenceDataVersion=1" in url for url in fake.urls)
    [row] = client.get(f"/api/applications/{application}/interviews").json()
    assert row["video_url"] == MEET_LINK and row["meeting_error"] is None
    assert waiting_invites(db, interview["id"]) >= 1

    # Saving the link re-saves the host's event, with the same request id, so
    # Google keeps the one meeting rather than making another.
    client.portal.call(calendar_sync.sync_calendar_events)
    assert set(fake.meet_requests) == {f"ats-{interview['id'].replace('-', '')}"}
    [again] = client.get(f"/api/applications/{application}/interviews").json()
    assert again["video_url"] == MEET_LINK


def test_teams_needs_a_work_account_and_says_so(meetings):
    client, db, data, fake = meetings
    fake.teams_for_business = False
    ivy = interviewer_with_calendar(client, db, data, fake, "microsoft")
    application = apply(client, data)
    scheduled = schedule(client, application, ivy, meeting="teams", send_invites=True)
    assert scheduled.status_code == 201, scheduled.text
    [interview] = scheduled.json()
    client.portal.call(calendar_sync.sync_calendar_events)
    [row] = client.get(f"/api/applications/{application}/interviews").json()
    assert row["video_url"] is None
    assert row["meeting_error"] == calendar_sync.TEAMS_UNAVAILABLE
    # With nothing left to wait for, the invitations go.
    assert waiting_invites(db, interview["id"]) >= 1

    fake.teams_for_business = True
    changed = client.patch(
        f"/api/applications/{application}/interviews/{interview['id']}",
        json={"location_text": "Online"},
    )
    assert changed.status_code == 200, changed.text
    client.portal.call(calendar_sync.sync_calendar_events)
    [fixed] = client.get(f"/api/applications/{application}/interviews").json()
    assert fixed["video_url"] == TEAMS_LINK and fixed["meeting_error"] is None


def test_a_meeting_needs_a_host_on_the_panel(meetings):
    client, db, data, fake = meetings
    ivy = interviewer_with_calendar(client, db, data, fake, "google")
    application = apply(client, data)
    refused = schedule(client, application, ivy, meeting="teams")
    assert refused.status_code == 422
    assert "Microsoft 365 calendar" in refused.json()["detail"]
    both = schedule(client, application, ivy, meeting="google_meet", video_url="https://x.test/r")
    assert both.status_code == 422 and "not both" in both.json()["detail"]


def test_pasting_a_link_stops_the_meeting(meetings):
    client, db, data, fake = meetings
    ivy = interviewer_with_calendar(client, db, data, fake, "google")
    application = apply(client, data)
    [interview] = schedule(client, application, ivy, meeting="google_meet").json()
    pasted = client.patch(
        f"/api/applications/{application}/interviews/{interview['id']}",
        json={"video_url": "https://zoom.example.test/j/123"},
    )
    assert pasted.status_code == 200, pasted.text
    [row] = pasted.json()
    assert row["meeting_provider"] is None and row["video_url"] == "https://zoom.example.test/j/123"
    client.portal.call(calendar_sync.sync_calendar_events)
    assert fake.meet_requests == []


def test_a_self_scheduled_interview_gets_its_link_when_the_candidate_books(meetings):
    client, db, data, fake = meetings
    ivy = interviewer_with_calendar(client, db, data, fake, "google")
    application = apply(client, data)
    [interview] = schedule(
        client, application, ivy, meeting="google_meet", scheduled_start=None, scheduled_end=None
    ).json()
    # Asked for days ago, not booked until now.
    db.execute(
        "update interview set meeting_requested_at = now() - interval '3 days' where id=%s",
        (interview["id"],),
    )
    assert client.portal.call(calendar_sync.sync_calendar_events) == 0  # no time, no event
    start = soon(4, 10)
    db.execute(
        "update interview set scheduled_start=%s, scheduled_end=%s, status='scheduled'"
        " where id=%s",
        (start, start + dt.timedelta(hours=1), interview["id"]),
    )
    waited = db.execute(
        "select meeting_requested_at > now() - interval '1 minute' as fresh from interview"
        " where id=%s",
        (interview["id"],),
    ).fetchone()
    assert waited["fresh"]
    client.portal.call(calendar_sync.sync_calendar_events)
    [row] = client.get(f"/api/applications/{application}/interviews").json()
    assert row["video_url"] == MEET_LINK
