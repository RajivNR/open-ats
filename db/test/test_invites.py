"""Interview invitations by email: the iTIP content, what is queued, and delivery."""

from __future__ import annotations

import datetime as dt
import uuid

from test_http import PASSWORD, add_member, apply, login, server_mail
from test_http import http as http

from ats.core.calendar import invitation
from ats.core.mail_delivery import compose

START = dt.datetime(2026, 10, 1, 9, 0, tzinfo=dt.UTC)


def test_an_invitation_is_a_well_formed_itip_request():
    ics = invitation(
        interview_id="abc",
        method="REQUEST",
        sequence=3,
        start=START,
        end=START + dt.timedelta(hours=1),
        summary="Interview with Acme, Inc: Engineer",
        description="A long description " * 10,
        location="Room 4; Floor 2",
        organizer_email="jobs@acme.test",
        organizer_name='Acme "Hiring"',
        attendees=[("ada@example.test", "Ada Lovelace")],
        now=START,
    )
    lines = ics.split("\r\n")
    assert ics.endswith("\r\n") and "\n" not in ics.replace("\r\n", "")
    assert all(len(line.encode()) <= 75 for line in lines)
    unfolded = ics.replace("\r\n ", "")
    for expected in (
        "METHOD:REQUEST",
        "UID:abc@ats",
        "SEQUENCE:3",
        "DTSTART:20261001T090000Z",
        "DTEND:20261001T100000Z",
        "SUMMARY:Interview with Acme\\, Inc: Engineer",
        "LOCATION:Room 4\\; Floor 2",
        "ORGANIZER;CN=\"Acme 'Hiring'\":mailto:jobs@acme.test",
        "ATTENDEE;ROLE=REQ-PARTICIPANT;PARTSTAT=NEEDS-ACTION;RSVP=FALSE"
        ';CN="Ada Lovelace":mailto:ada@example.test',
        "STATUS:CONFIRMED",
    ):
        assert expected in unfolded.split("\r\n"), expected


def test_the_email_carries_the_invitation_as_calendar_alternative_and_attachment():
    ics = invitation(
        interview_id="abc",
        method="CANCEL",
        sequence=2,
        start=START,
        end=None,
        summary="S",
        description="D",
        location=None,
        organizer_email="jobs@acme.test",
        organizer_name="Acme",
        attendees=[("ada@example.test", None)],
    )
    message = compose(
        to=["ada@example.test"],
        subject="Cancelled: S",
        body_text="Cancelled.",
        from_address="jobs@acme.test",
        reply_to="jobs@acme.test",
        message_id="<id@acme.test>",
        calendar=("CANCEL", ics),
    )
    parts = {part.get_content_type(): part for part in message.walk()}
    assert parts["text/calendar"].get_param("method") == "CANCEL"
    assert "STATUS:CANCELLED" in parts["text/calendar"].get_content()
    assert parts["application/ics"].get_filename() == "invite.ics"
    assert parts["text/plain"].get_content().strip() == "Cancelled."


def scheduled(client, db, data, **extra):
    application = apply(client, data)
    interviewer = add_member(
        db,
        data["org"],
        "interviewer",
        f"ivy-{uuid.uuid4().hex[:6]}@example.test",
        "Ivy Interviewer",
    )
    login(client, data)
    body = {
        "kind": "technical",
        "title": "Systems design",
        "scheduled_start": "2026-10-01T09:00:00Z",
        "scheduled_end": "2026-10-01T10:00:00Z",
        "timezone": "Europe/London",
        "location_text": "Room 4",
        "participant_user_ids": [str(interviewer)],
        "send_invites": True,
        **extra,
    }
    response = client.post(f"/api/applications/{application}/interviews", json=body)
    assert response.status_code == 201, response.text
    interview = response.json()[0]
    return application, interview, interviewer


def rows(db, interview_id):
    return db.execute(
        "select recipient_kind::text as kind, email::text as email, method::text as method,"
        " sequence, status::text as status, subject, body_text, ics from interview_invite"
        " where interview_id = %s order by created_at, email",
        (interview_id,),
    ).fetchall()


def test_scheduling_queues_separate_invitations_and_changes_send_only_the_difference(http):
    client, db, data = http
    application, interview, interviewer = scheduled(client, db, data)
    url = f"/api/applications/{application}/interviews/{interview['id']}"

    first = rows(db, interview["id"])
    assert sorted((r["kind"], r["method"], r["sequence"]) for r in first) == [
        ("candidate", "request", 1),
        ("interviewer", "request", 1),
    ]
    candidate = next(r for r in first if r["kind"] == "candidate")
    staff = next(r for r in first if r["kind"] == "interviewer")
    # The candidate is never shown another attendee's address. They are told
    # whom they will meet, by name, so they can prepare (0094).
    assert "ivy-" not in candidate["ics"] and "ivy-" not in candidate["body_text"]
    assert "You will meet Ivy Interviewer." in candidate["body_text"]
    assert candidate["subject"] == "Invitation: Interview with Test: Engineer"
    assert "Thursday 1 October 2026, 10:00–11:00 (London time, BST)" in candidate["body_text"]
    assert "Ada Lovelace" in staff["ics"].replace("\r\n ", "")
    assert [i["status"] for i in interview["invites"]] == ["queued", "queued"]
    assert [(i["recipient"], i["name"]) for i in interview["invites"]] == [
        ("candidate", "Ada Lovelace"),
        ("interviewer", "Ivy Interviewer"),
    ]

    # Nothing about the event changed, so nothing is sent.
    same = client.patch(url, json={"participant_user_ids": [str(interviewer)]})
    assert same.status_code == 200 and len(rows(db, interview["id"])) == 2

    moved = client.patch(
        url,
        json={"scheduled_start": "2026-10-02T09:00:00Z", "scheduled_end": "2026-10-02T10:00:00Z"},
    )
    assert moved.status_code == 200
    revised = rows(db, interview["id"])[2:]
    assert sorted((r["kind"], r["method"], r["sequence"]) for r in revised) == [
        ("candidate", "request", 2),
        ("interviewer", "request", 2),
    ]

    removed = client.patch(url, json={"participant_user_ids": []})
    assert removed.status_code == 200
    # The interviewer's is cancelled; the candidate's is revised, since whom
    # they will meet has changed.
    after = rows(db, interview["id"])[4:]
    assert sorted((r["kind"], r["method"], r["sequence"]) for r in after) == [
        ("candidate", "request", 3),
        ("interviewer", "cancel", 3),
    ]
    cancel = next(r for r in after if r["kind"] == "interviewer")
    assert "METHOD:CANCEL" in cancel["ics"]
    assert "You will meet" not in next(r for r in after if r["kind"] == "candidate")["body_text"]

    cancelled = client.patch(url, json={"status": "cancelled", "cancelled_reason": "Role paused"})
    assert cancelled.status_code == 200
    [last] = rows(db, interview["id"])[6:]
    assert (last["kind"], last["method"], last["sequence"]) == ("candidate", "cancel", 4)
    latest = {i["recipient"]: i["method"] for i in cancelled.json()[0]["invites"]}
    assert latest == {"candidate": "cancel", "interviewer": "cancel"}


def test_no_invitations_unless_asked_and_none_to_a_candidate_who_withdrew(http):
    client, db, data = http
    _, quiet, _ = scheduled(client, db, data, send_invites=False)
    assert rows(db, quiet["id"]) == []

    candidate = db.execute(
        "select a.candidate_id from interview i join application a on a.id = i.application_id"
        " where i.id = %s",
        (quiet["id"],),
    ).fetchone()["candidate_id"]
    db.execute(
        "insert into consent_record (org_id, candidate_id, purpose, granted, captured_via)"
        " values (%s,%s,'application_processing',false,'staff')",
        (data["org"], candidate),
    )
    application = db.execute(
        "select application_id from interview where id = %s", (quiet["id"],)
    ).fetchone()["application_id"]
    turned_on = client.patch(
        f"/api/applications/{application}/interviews/{quiet['id']}", json={"send_invites": True}
    )
    assert turned_on.status_code == 200
    assert [r["kind"] for r in rows(db, quiet["id"])] == ["interviewer"]


def test_the_worker_sends_invitations_and_records_the_outcome(http, monkeypatch):
    from ats.core.invites import deliver_invites

    client, db, data = http
    _, interview, _ = scheduled(client, db, data)
    sent = []

    class Recorder:
        async def send(
            self, *, to, subject, body_text, from_address, message_id=None, calendar=None
        ):
            sent.append((to, calendar[0]))
            return "<provider-id>"

    server_mail(monkeypatch, Recorder())
    # The module's database is shared, so other tests' queued invitations go too.
    assert client.portal.call(deliver_invites) >= 2
    mine = rows(db, interview["id"])
    assert {r["status"] for r in mine} == {"sent"}
    staff = next(r["email"] for r in mine if r["kind"] == "interviewer")
    assert ([staff], "REQUEST") in sent
    assert client.portal.call(deliver_invites) == 0


def test_erasing_the_candidate_removes_the_invitations(http):
    client, db, data = http
    _, interview, _ = scheduled(client, db, data)
    candidate = db.execute(
        "select a.candidate_id from interview i join application a on a.id = i.application_id"
        " where i.id = %s",
        (interview["id"],),
    ).fetchone()["candidate_id"]
    db.execute("select erase_candidate_internal(%s, 'test', null, null)", (candidate,))
    assert rows(db, interview["id"]) == []


def test_only_people_who_can_see_the_job_see_its_invitations(http):
    client, db, data = http
    application, interview, _ = scheduled(client, db, data)
    outsider = "invites-outsider@" + data["slug"] + ".test"
    add_member(db, data["org"], "recruiter", outsider)
    client.post("/api/auth/login", json={"email": outsider, "password": PASSWORD})
    assert client.get(f"/api/applications/{application}/interviews").status_code == 403


def test_a_time_names_its_zone_as_people_say_it():
    import datetime as dt

    from ats.core.invites import when_label

    start = dt.datetime(2026, 12, 8, 9, 0, tzinfo=dt.UTC)
    # Chrome in India still reports the zone under its retired name.
    assert when_label(start, None, "Asia/Calcutta").endswith("(Kolkata time, IST)")
    assert when_label(start, None, "Asia/Dubai").endswith("(Dubai time, UTC+4)")
    assert when_label(start, None, "Asia/Kathmandu").endswith("(Kathmandu time, UTC+5:45)")
    assert when_label(start, None, None).endswith("(UTC)")
