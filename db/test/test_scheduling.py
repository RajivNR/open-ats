"""Candidate self-scheduling: working out times, issuing links, and booking from them."""

from __future__ import annotations

import datetime as dt
import uuid

import pytest
from test_http import PASSWORD, add_member, apply, login
from test_http import http as http

from ats.core.scheduling import Interval, WeeklyHours, expand, open_slots

UTC = dt.UTC
EVERY_DAY = [{"weekday": d, "start": "09:00", "end": "17:00"} for d in range(1, 8)]


def at(text: str) -> dt.datetime:
    return dt.datetime.fromisoformat(text)


# ---------------------------------------------------------------------------
# Working out times, without a database
# ---------------------------------------------------------------------------


def test_weekly_hours_keep_their_wall_clock_time_across_daylight_saving():
    hours = [WeeklyHours(7, dt.time(9), dt.time(10), "Europe/London")]
    # 2026-10-25 is the Sunday British Summer Time ends.
    stretches = expand(hours, at("2026-10-18T00:00:00+00:00"), at("2026-10-26T00:00:00+00:00"))
    assert stretches == [
        Interval(at("2026-10-18T08:00:00+00:00"), at("2026-10-18T09:00:00+00:00")),
        Interval(at("2026-10-25T09:00:00+00:00"), at("2026-10-25T10:00:00+00:00")),
    ]


def test_a_time_is_offered_only_when_the_whole_panel_is_free():
    ada, bo = uuid.uuid4(), uuid.uuid4()
    monday = at("2026-10-05T00:00:00+00:00")
    slots = open_slots(
        hours={
            ada: [WeeklyHours(1, dt.time(9), dt.time(12), "UTC")],
            bo: [WeeklyHours(1, dt.time(10), dt.time(13), "UTC")],
        },
        busy={bo: [Interval(at("2026-10-05T11:00:00+00:00"), at("2026-10-05T11:30:00+00:00"))]},
        window=Interval(monday, monday + dt.timedelta(days=1)),
        duration=dt.timedelta(minutes=30),
    )
    assert [s.start.strftime("%H:%M") for s in slots] == ["10:00", "10:30", "11:30"]


def test_buffer_keeps_time_clear_around_other_interviews():
    ada = uuid.uuid4()
    monday = at("2026-10-05T00:00:00+00:00")
    slots = open_slots(
        hours={ada: [WeeklyHours(1, dt.time(9), dt.time(12), "UTC")]},
        busy={ada: [Interval(at("2026-10-05T10:00:00+00:00"), at("2026-10-05T10:30:00+00:00"))]},
        window=Interval(monday, monday + dt.timedelta(days=1)),
        duration=dt.timedelta(minutes=30),
        buffer=dt.timedelta(minutes=15),
    )
    assert [s.start.strftime("%H:%M") for s in slots] == ["09:00", "11:00", "11:30"]


def test_start_times_are_whole_steps_where_they_are_read():
    ada = uuid.uuid4()
    day = at("2026-10-05T00:00:00+00:00")
    slots = open_slots(
        # 09:15 in India is 03:45 UTC: a UTC hour count would give :15 and :45 locally.
        hours={ada: [WeeklyHours(1, dt.time(9, 15), dt.time(11), "Asia/Kolkata")]},
        busy={},
        window=Interval(day, day + dt.timedelta(days=1)),
        duration=dt.timedelta(minutes=60),
        timezone="Asia/Kolkata",
    )
    local = [s.start.astimezone(dt.timezone(dt.timedelta(hours=5, minutes=30))) for s in slots]
    assert [t.strftime("%H:%M") for t in local] == ["09:30", "10:00"]


def test_an_interviewer_with_no_hours_is_never_free():
    ada, bo = uuid.uuid4(), uuid.uuid4()
    monday = at("2026-10-05T00:00:00+00:00")
    assert (
        open_slots(
            hours={ada: [WeeklyHours(1, dt.time(9), dt.time(17), "UTC")], bo: []},
            busy={},
            window=Interval(monday, monday + dt.timedelta(days=1)),
            duration=dt.timedelta(minutes=30),
        )
        == []
    )


# ---------------------------------------------------------------------------
# Over HTTP
# ---------------------------------------------------------------------------


def soon(days: int, hour: int) -> dt.datetime:
    base = dt.datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
    return (base + dt.timedelta(days=days)).replace(hour=hour)


def iso(value: dt.datetime) -> str:
    return value.isoformat().replace("+00:00", "Z")


def interviewer(db, data, name="Ivy Interviewer"):
    email = f"ivy-{uuid.uuid4().hex[:8]}@example.test"
    return add_member(db, data["org"], "interviewer", email, name), email


def set_hours(client, email, hours=EVERY_DAY, timezone="UTC"):
    client.post("/api/auth/login", json={"email": email, "password": PASSWORD})
    response = client.put("/api/availability/me", json={"timezone": timezone, "hours": hours})
    assert response.status_code == 200, response.text
    return response.json()


def request_body(**extra):
    return {
        "kind": "technical",
        "title": "Systems design",
        "duration_minutes": 60,
        "timezone": "UTC",
        "min_notice_minutes": 0,
        "video_url": "https://meet.example.test/abc",
        "email_candidate": False,
        **extra,
    }


def create(client, application, **extra):
    response = client.post(
        f"/api/applications/{application}/scheduling-requests", json=request_body(**extra)
    )
    assert response.status_code == 201, response.text
    issued = response.json()
    return issued, issued["link"].rsplit("/", 1)[-1]


def invites(db, interview_id):
    return db.execute(
        "select recipient_kind::text as kind, method::text as method from interview_invite"
        " where interview_id = %s order by created_at, email",
        (interview_id,),
    ).fetchall()


def test_candidate_books_moves_and_cancels_an_offered_time(http):
    client, db, data = http
    application = apply(client, data)
    ivy, _ = interviewer(db, data)
    login(client, data)
    times = [soon(3, 9), soon(3, 11), soon(4, 14)]
    issued, token = create(
        client,
        application,
        mode="offered_times",
        offered_starts=[iso(t) for t in times],
        participant_user_ids=[str(ivy)],
    )
    assert issued["request"]["state"] == "awaiting_candidate"
    assert issued["link"].endswith(f"/schedule/{token}") and not issued["emailed"]
    interview_id = issued["request"]["interview_id"]

    client.cookies.clear()  # The candidate has no session.
    page = client.get(f"/api/scheduling/{token}")
    assert page.status_code == 200, page.text
    view = page.json()
    assert (view["state"], view["organization"], view["job_title"]) == ("open", "Test", "Engineer")
    assert view["candidate_first_name"] == "Ada"
    assert [at(s["start"]) for s in view["slots"]] == times
    # The call link is for someone with a time.
    assert view["video_url"] is None

    booked = client.post(f"/api/scheduling/{token}/book", json={"start": iso(times[1])})
    assert booked.status_code == 200, booked.text
    view = booked.json()
    assert view["state"] == "booked" and at(view["scheduled_start"]) == times[1]
    assert view["video_url"] == "https://meet.example.test/abc"
    assert view["can_change"] and times[1] not in [at(s["start"]) for s in view["slots"]]
    row = db.execute(
        "select status::text as status, scheduled_start, scheduled_end from interview where id=%s",
        (interview_id,),
    ).fetchone()
    assert (row["status"], row["scheduled_start"]) == ("scheduled", times[1])
    assert row["scheduled_end"] == times[1] + dt.timedelta(hours=1)
    assert sorted((r["kind"], r["method"]) for r in invites(db, interview_id)) == [
        ("candidate", "request"),
        ("interviewer", "request"),
    ]

    moved = client.post(f"/api/scheduling/{token}/book", json={"start": iso(times[2])})
    assert moved.status_code == 200, moved.text
    row = db.execute(
        "select i.status::text as status, r.candidate_changes from interview i"
        " join scheduling_request r on r.interview_id = i.id where i.id = %s",
        (interview_id,),
    ).fetchone()
    assert (row["status"], row["candidate_changes"]) == ("rescheduled", 1)
    assert len(invites(db, interview_id)) == 4

    cancelled = client.post(
        f"/api/scheduling/{token}/cancel", json={"reason": "Accepted elsewhere"}
    )
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["state"] == "cancelled" and cancelled.json()["slots"] == []
    row = db.execute(
        "select status::text as status, cancelled_reason from interview where id = %s",
        (interview_id,),
    ).fetchone()
    assert row["status"] == "cancelled" and row["cancelled_reason"].endswith("Accepted elsewhere")
    assert [r["method"] for r in invites(db, interview_id)][-2:] == ["cancel", "cancel"]
    task = db.execute(
        "select assignee_id, title from follow_up_task where interview_id = %s", (interview_id,)
    ).fetchone()
    assert task["assignee_id"] == data["user"] and task["title"] == "Ada cancelled Systems design"
    again = client.post(f"/api/scheduling/{token}/book", json={"start": iso(times[0])})
    assert again.status_code == 410

    login(client, data)
    [listed] = client.get(f"/api/applications/{application}/scheduling-requests").json()
    assert listed["state"] == "cancelled" and len(listed["offered_times"]) == 3


def test_availability_offers_the_panels_free_time_and_one_booking_takes_it(http):
    client, db, data = http
    ivy, ivy_email = interviewer(db, data)
    set_hours(client, ivy_email)
    login(client, data)
    first = apply(client, data)
    second = client.post(
        f"/api/careers/{data['slug']}/jobs/{data['job']}/apply",
        json={
            "first_name": "Grace",
            "last_name": "Hopper",
            "email": f"grace-{uuid.uuid4().hex[:6]}@example.test",
            "consent_to_processing": True,
        },
    ).json()["application_id"]

    # Ivy is already interviewing at 10:00 on day 3, for a job nobody here needs to see.
    day = soon(3, 0)
    existing = client.post(
        f"/api/applications/{first}/interviews",
        json={
            "kind": "phone_screen",
            "title": "Elsewhere",
            "scheduled_start": iso(day.replace(hour=10)),
            "scheduled_end": iso(day.replace(hour=11)),
            "participant_user_ids": [str(ivy)],
        },
    )
    assert existing.status_code == 201, existing.text
    window = {"window_start": iso(day), "window_end": iso(day + dt.timedelta(days=1))}

    preview = client.post(
        f"/api/applications/{first}/scheduling-requests/preview",
        json={**request_body(mode="availability", participant_user_ids=[str(ivy)], **window)},
    )
    assert preview.status_code == 200, preview.text
    starts = [at(s["start"]).strftime("%H:%M") for s in preview.json()["slots"]]
    # An hour long, on the half hour, inside 09:00-17:00, and never over 10:00-11:00.
    assert starts == ["09:00"] + [f"{h:02d}:{m:02d}" for h in range(11, 17) for m in (0, 30)][:-1]

    _, token_a = create(
        client, first, mode="availability", participant_user_ids=[str(ivy)], **window
    )
    _, token_b = create(
        client, second, mode="availability", participant_user_ids=[str(ivy)], **window
    )
    client.cookies.clear()
    taken = day.replace(hour=14)
    first_booking = client.post(f"/api/scheduling/{token_a}/book", json={"start": iso(taken)})
    assert first_booking.status_code == 200, first_booking.text
    # Grace's page no longer offers the hour Ada took, and asking for it anyway is refused.
    offered_b = [at(s["start"]) for s in client.get(f"/api/scheduling/{token_b}").json()["slots"]]
    assert taken not in offered_b and taken - dt.timedelta(minutes=30) not in offered_b
    clash = client.post(f"/api/scheduling/{token_b}/book", json={"start": iso(taken)})
    assert clash.status_code == 409 and "no longer available" in clash.json()["detail"]
    # A time nobody offered is refused the same way.
    odd = client.post(f"/api/scheduling/{token_b}/book", json={"start": iso(day.replace(hour=20))})
    assert odd.status_code == 409


def test_availability_needs_every_interviewer_to_have_set_hours(http):
    client, db, data = http
    application = apply(client, data)
    ivy, _ = interviewer(db, data, "Ivy Nohours")
    login(client, data)
    response = client.post(
        f"/api/applications/{application}/scheduling-requests",
        json=request_body(
            mode="availability",
            participant_user_ids=[str(ivy)],
            window_start=iso(soon(1, 0)),
            window_end=iso(soon(5, 0)),
        ),
    )
    assert response.status_code == 422 and "Ivy Nohours" in response.json()["detail"]
    preview = client.post(
        f"/api/applications/{application}/scheduling-requests/preview",
        json=request_body(
            mode="availability",
            participant_user_ids=[str(ivy)],
            window_start=iso(soon(1, 0)),
            window_end=iso(soon(5, 0)),
        ),
    )
    assert preview.json() == {
        "slots": [],
        "without_hours": ["Ivy Nohours"],
        "unreadable_calendars": [],
    }
    # Nothing half-made is left behind.
    assert (
        db.execute(
            "select count(*) as n from interview where application_id = %s", (application,)
        ).fetchone()["n"]
        == 0
    )


def test_offered_times_show_clashes_to_the_recruiter_and_hide_them_from_the_candidate(http):
    client, db, data = http
    application = apply(client, data)
    ivy, _ = interviewer(db, data, "Ivy Busy")
    login(client, data)
    busy_at = soon(2, 9)
    client.post(
        f"/api/applications/{application}/interviews",
        json={
            "kind": "phone_screen",
            "title": "Earlier",
            "scheduled_start": iso(busy_at),
            "scheduled_end": iso(busy_at + dt.timedelta(hours=1)),
            "participant_user_ids": [str(ivy)],
        },
    )
    options = request_body(
        mode="offered_times",
        offered_starts=[iso(busy_at), iso(soon(2, 13))],
        participant_user_ids=[str(ivy)],
    )
    preview = client.post(
        f"/api/applications/{application}/scheduling-requests/preview", json=options
    ).json()
    assert [s["busy"] for s in preview["slots"]] == [["Ivy Busy"], []]
    _, token = create(
        client,
        application,
        mode="offered_times",
        offered_starts=options["offered_starts"],
        participant_user_ids=[str(ivy)],
    )
    client.cookies.clear()
    assert [at(s["start"]) for s in client.get(f"/api/scheduling/{token}").json()["slots"]] == [
        soon(2, 13)
    ]

    login(client, data)
    everything_busy = client.post(
        f"/api/applications/{application}/scheduling-requests",
        json=request_body(
            mode="offered_times", offered_starts=[iso(busy_at)], participant_user_ids=[str(ivy)]
        ),
    )
    assert everything_busy.status_code == 422
    past = client.post(
        f"/api/applications/{application}/scheduling-requests",
        json=request_body(mode="offered_times", offered_starts=["2020-01-01T09:00:00Z"]),
    )
    assert past.status_code == 422


def test_notice_period_closes_changes_from_the_link(http):
    client, db, data = http
    application = apply(client, data)
    login(client, data)
    start = dt.datetime.now(UTC).replace(microsecond=0) + dt.timedelta(hours=30)
    issued, token = create(
        client,
        application,
        mode="offered_times",
        offered_starts=[iso(start), iso(start + dt.timedelta(hours=2))],
        min_notice_minutes=24 * 60,
    )
    client.cookies.clear()
    view = client.post(f"/api/scheduling/{token}/book", json={"start": iso(start)}).json()
    assert view["can_change"] and at(view["change_deadline"]) == start - dt.timedelta(days=1)
    db.execute(
        "update interview set scheduled_start = now() + interval '2 hours',"
        " scheduled_end = now() + interval '3 hours'"
        " where id = %s",
        (issued["request"]["interview_id"],),
    )
    view = client.get(f"/api/scheduling/{token}").json()
    assert not view["can_change"] and view["slots"] == []
    later = iso(start + dt.timedelta(hours=2))
    moved = client.post(f"/api/scheduling/{token}/book", json={"start": later})
    assert moved.status_code == 409


def test_a_link_stops_working_when_replaced_withdrawn_expired_or_its_issuer_leaves(http):
    client, db, data = http
    application = apply(client, data)
    login(client, data)
    offered = {"mode": "offered_times", "offered_starts": [iso(soon(3, 9))]}
    issued, token = create(client, application, **offered)
    request_id = issued["request"]["id"]
    url = f"/api/applications/{application}/scheduling-requests/{request_id}"

    replaced = client.post(f"{url}/link", json={"email_candidate": False})
    assert replaced.status_code == 200, replaced.text
    new_token = replaced.json()["link"].rsplit("/", 1)[-1]
    assert client.get(f"/api/scheduling/{token}").status_code == 404
    assert client.get(f"/api/scheduling/{new_token}").status_code == 200

    db.execute(
        "update scheduling_request set expires_at = now() - interval '1 minute' where id = %s",
        (request_id,),
    )
    assert client.get(f"/api/scheduling/{new_token}").json()["state"] == "expired"
    first_time = {"start": offered["offered_starts"][0]}
    assert client.post(f"/api/scheduling/{new_token}/book", json=first_time).status_code == 410

    issued, third = create(client, application, **offered)
    withdrawn = client.post(
        f"/api/applications/{application}/scheduling-requests/{issued['request']['id']}/cancel"
    )
    assert withdrawn.status_code == 200
    # The page still opens, to say so; it offers nothing and books nothing.
    view = client.get(f"/api/scheduling/{third}").json()
    assert view["state"] == "cancelled" and view["slots"] == []
    assert client.post(f"/api/scheduling/{third}/book", json=first_time).status_code == 410
    assert (
        db.execute(
            "select status::text as status from interview where id = %s",
            (issued["request"]["interview_id"],),
        ).fetchone()["status"]
        == "cancelled"
    )

    _, fourth = create(client, application, **offered)
    candidate = db.execute(
        "select candidate_id from application where id = %s", (application,)
    ).fetchone()["candidate_id"]
    db.execute(
        "insert into consent_record (org_id, candidate_id, purpose, granted, captured_via)"
        " values (%s,%s,'application_processing',false,'staff')",
        (data["org"], candidate),
    )
    assert client.get(f"/api/scheduling/{fourth}").status_code == 410
    assert client.get("/api/scheduling/not-a-real-token").status_code == 404

    # Last, because it ends the administrator's access: the link goes with it.
    grace = client.post(
        f"/api/careers/{data['slug']}/jobs/{data['job']}/apply",
        json={
            "first_name": "Grace",
            "last_name": "Hopper",
            "email": f"grace-{uuid.uuid4().hex[:6]}@example.test",
            "consent_to_processing": True,
        },
    ).json()["application_id"]
    _, fifth = create(client, grace, **offered)
    assert client.get(f"/api/scheduling/{fifth}").status_code == 200
    db.execute("update membership set is_active = false where user_id = %s", (data["user"],))
    try:
        assert client.get(f"/api/scheduling/{fifth}").status_code == 410
    finally:
        db.execute("update membership set is_active = true where user_id = %s", (data["user"],))


def test_candidate_who_cannot_make_any_time_says_so(http):
    client, db, data = http
    application = apply(client, data)
    login(client, data)
    issued, token = create(
        client, application, mode="offered_times", offered_starts=[iso(soon(3, 9))]
    )
    client.cookies.clear()
    response = client.post(f"/api/scheduling/{token}/cancel", json={})
    assert response.status_code == 200 and response.json()["state"] == "cancelled"
    task = db.execute(
        "select title from follow_up_task where interview_id = %s",
        (issued["request"]["interview_id"],),
    ).fetchone()
    assert task["title"] == "Ada could not make any time for Systems design"


def test_only_job_managers_issue_links_and_hours_are_each_persons_own(http):
    client, db, data = http
    application = apply(client, data)
    ivy, ivy_email = interviewer(db, data)
    tuesday = [{"weekday": 2, "start": "08:30", "end": "12:00"}]
    saved = set_hours(client, ivy_email, hours=tuesday, timezone="Asia/Kolkata")
    assert saved == {
        "timezone": "Asia/Kolkata",
        "hours": [{"weekday": 2, "start": "08:30:00", "end": "12:00:00"}],
    }
    refused = client.post(
        f"/api/applications/{application}/scheduling-requests",
        json=request_body(mode="offered_times", offered_starts=[iso(soon(3, 9))]),
    )
    assert refused.status_code == 403
    bad = client.put(
        "/api/availability/me",
        json={"timezone": "Mars/Olympus", "hours": []},
    )
    assert bad.status_code == 422
    backwards = client.put(
        "/api/availability/me",
        json={"timezone": "UTC", "hours": [{"weekday": 1, "start": "12:00", "end": "09:00"}]},
    )
    assert backwards.status_code == 422

    login(client, data)
    # An administrator's own week is separate from Ivy's.
    assert client.get("/api/availability/me").json()["hours"] == []
    rows = db.execute(
        "select count(*) as n from interviewer_availability where user_id = %s", (ivy,)
    ).fetchone()
    assert rows["n"] == 1


def test_busy_times_reveal_nothing_but_times_and_nothing_to_a_visitor(http):
    client, db, data = http
    ivy, _ = interviewer(db, data)
    application = apply(client, data)
    login(client, data)
    start = soon(2, 9)
    client.post(
        f"/api/applications/{application}/interviews",
        json={
            "kind": "phone_screen",
            "title": "Private",
            "scheduled_start": iso(start),
            "participant_user_ids": [str(ivy)],
        },
    )
    db.execute("set role ats_app")
    try:
        db.execute("select set_config('ats.org_id', %s, false)", (str(data["org"]),))
        db.execute("select set_config('ats.user_id', '', false)")
        args = ([ivy], start - dt.timedelta(days=1), start + dt.timedelta(days=1))
        visitor = db.execute("select * from member_busy_intervals(%s, %s, %s)", args).fetchall()
        assert visitor == []
        assert db.execute("select * from interviewer_availability").fetchall() == []
        db.execute("select set_config('ats.user_id', %s, false)", (str(data["user"]),))
        [member] = db.execute("select * from member_busy_intervals(%s, %s, %s)", args).fetchall()
        assert set(member) == {"user_id", "busy_start", "busy_end"}
        assert member["busy_end"] == start + dt.timedelta(minutes=30)
    finally:
        db.execute("reset role")
        db.execute(
            "select set_config('ats.org_id', '', false), set_config('ats.user_id', '', false)"
        )


def test_the_link_is_emailed_to_the_candidates_thread_when_the_site_address_is_known(
    http, monkeypatch
):
    from ats.config import settings

    client, db, data = http
    monkeypatch.setenv("PUBLIC_BASE_URL", "")
    settings.cache_clear()
    application = apply(client, data)
    login(client, data)
    offered = {"mode": "offered_times", "offered_starts": [iso(soon(3, 9))]}

    issued, _ = create(client, application, **offered, email_candidate=True)
    assert not issued["emailed"] and "site address" in issued["email_note"]

    monkeypatch.setenv("PUBLIC_BASE_URL", "https://jobs.example.test/")
    settings.cache_clear()
    issued, token = create(
        client, application, **offered, email_candidate=True, note="Bring a laptop."
    )
    assert issued["emailed"] and issued["link"] == f"https://jobs.example.test/schedule/{token}"
    message = db.execute(
        "select m.subject, m.body_text, m.to_addresses from message m"
        " join conversation c on c.id = m.conversation_id"
        " join application a on a.candidate_id = c.candidate_id"
        " where a.id = %s order by m.created_at desc limit 1",
        (application,),
    ).fetchone()
    assert message["subject"] == "Choose a time: Systems design with Test"
    assert issued["link"] in message["body_text"] and "Bring a laptop." in message["body_text"]
    assert message["to_addresses"] == ["ada@example.test"]


@pytest.mark.parametrize(
    "change",
    [
        {"offered_starts": []},
        {"timezone": "Nowhere/Special"},
        {"duration_minutes": 5},
    ],
)
def test_invalid_offers_are_refused(http, change):
    client, _, data = http
    application = apply(client, data)
    login(client, data)
    body = request_body(**{"mode": "offered_times", "offered_starts": [iso(soon(3, 9))], **change})
    response = client.post(f"/api/applications/{application}/scheduling-requests", json=body)
    assert response.status_code == 422
