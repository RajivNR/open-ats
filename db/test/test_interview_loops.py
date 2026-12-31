"""Interview days: sessions back to back, found and scheduled as one (0094)."""

from __future__ import annotations

import datetime as dt

from test_http import apply, login
from test_http import http as http
from test_invites import rows
from test_scheduling import interviewer, set_hours

from ats.core.scheduling import Interval, day_starts

UTC = dt.UTC


def at(day: int, hour: int, minute: int = 0) -> dt.datetime:
    return dt.datetime(2026, 11, day, hour, minute, tzinfo=UTC)


def test_sessions_fit_in_order_each_in_its_own_panels_free_time():
    free = [
        [Interval(at(2, 9), at(2, 11))],
        [Interval(at(2, 10), at(2, 12)), Interval(at(2, 14), at(2, 16))],
    ]
    found = day_starts(
        free=free,
        durations=[dt.timedelta(minutes=60), dt.timedelta(minutes=60)],
        gap=dt.timedelta(minutes=15),
        window=Interval(at(2, 8), at(2, 18)),
    )
    # 09:00 then 10:15; nothing later fits the first panel and a second after it.
    assert found == [[Interval(at(2, 9), at(2, 10)), Interval(at(2, 10, 15), at(2, 11, 15))]]
    assert (
        day_starts(
            free=free,
            durations=[dt.timedelta(hours=3), dt.timedelta(hours=1)],
            gap=dt.timedelta(0),
            window=Interval(at(2, 8), at(2, 18)),
        )
        == []
    )


def test_a_day_is_found_scheduled_and_the_candidate_gets_one_itinerary(http):
    client, db, data = http
    application = apply(client, data)
    ivy, ivy_email = interviewer(db, data, "Ivy Interviewer")
    ian, ian_email = interviewer(db, data, "Ian Interviewer")
    set_hours(client, ivy_email)
    set_hours(client, ian_email)
    login(client, data)
    start = (dt.datetime.now(UTC) + dt.timedelta(days=3)).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    sessions = [
        {"duration_minutes": 60, "participant_user_ids": [str(ivy)]},
        {"duration_minutes": 45, "participant_user_ids": [str(ian)]},
    ]
    suggested = client.post(
        f"/api/applications/{application}/interview-days/suggest",
        json={
            "window_start": start.isoformat(),
            "window_end": (start + dt.timedelta(days=1)).isoformat(),
            "timezone": "UTC",
            "break_minutes": 15,
            "sessions": sessions,
        },
    )
    assert suggested.status_code == 200, suggested.text
    options = suggested.json()["options"]
    first = options[0]
    assert first["start"].startswith(start.date().isoformat() + "T09:00")
    assert [(s["start"][11:16], s["end"][11:16]) for s in first["sessions"]] == [
        ("09:00", "10:00"),
        ("10:15", "11:00"),
    ]

    made = client.post(
        f"/api/applications/{application}/interview-days",
        json={
            "title": "Onsite day",
            "start": first["start"],
            "timezone": "UTC",
            "break_minutes": 15,
            "location_text": "Office, 2nd floor",
            "prep_notes": "Ask for Rita at reception.",
            "sessions": [
                {**sessions[0], "title": "Systems design", "kind": "technical"},
                {**sessions[1], "title": "Values", "kind": "culture"},
            ],
        },
    )
    assert made.status_code == 201, made.text
    day = [i for i in made.json() if i["loop_title"] == "Onsite day"]
    assert [(i["title"], i["loop_position"]) for i in day] == [("Systems design", 1), ("Values", 2)]
    first_start = dt.datetime.fromisoformat(first["start"])
    assert dt.datetime.fromisoformat(day[1]["scheduled_start"]) == first_start + dt.timedelta(
        minutes=75
    )

    # Interviewers hold their own session; the candidate holds the day, once.
    systems, values = (rows(db, i["id"]) for i in day)
    assert sorted(r["kind"] for r in systems) == ["candidate", "interviewer"]
    assert [r["kind"] for r in values] == ["interviewer"]
    itinerary = next(r for r in systems if r["kind"] == "candidate")
    assert itinerary["subject"] == "Invitation: Interview day with Test: Engineer"
    assert "Systems design, with Ivy Interviewer" in itinerary["body_text"]
    assert "Values, with Ian Interviewer" in itinerary["body_text"]
    assert "To prepare: Ask for Rita at reception." in itinerary["body_text"]
    assert "10:00" in itinerary["body_text"] and "11:00" in itinerary["body_text"]

    # Moving the second session revises the candidate's itinerary, on the first.
    later = dt.datetime.fromisoformat(day[1]["scheduled_start"]) + dt.timedelta(hours=1)
    moved = client.patch(
        f"/api/applications/{application}/interviews/{day[1]['id']}",
        json={
            "scheduled_start": later.isoformat(),
            "scheduled_end": (later + dt.timedelta(minutes=45)).isoformat(),
        },
    )
    assert moved.status_code == 200, moved.text
    revised = [r for r in rows(db, day[0]["id"]) if r["kind"] == "candidate"]
    assert len(revised) == 2 and "12:00" in revised[-1]["body_text"]

    # Nobody with no weekly hours can be fitted round.
    _, nobody_email = interviewer(db, data, "Nora Nohours")
    nora = db.execute("select id from app_user where email = %s", (nobody_email,)).fetchone()["id"]
    missing = client.post(
        f"/api/applications/{application}/interview-days/suggest",
        json={
            "window_start": start.isoformat(),
            "window_end": (start + dt.timedelta(days=1)).isoformat(),
            "timezone": "UTC",
            "sessions": [
                sessions[0],
                {"duration_minutes": 30, "participant_user_ids": [str(nora)]},
            ],
        },
    ).json()
    assert missing["options"] == [] and missing["missing_hours"] == ["Nora Nohours"]
