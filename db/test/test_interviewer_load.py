"""Interviewers' load, how fast feedback comes back, and late feedback escalated (0094)."""

from __future__ import annotations

import datetime as dt

from test_http import add_member, apply, login
from test_http import http as http
from test_requisition_approvals import sign_in_as


def seat(db, data, application, user, start, *, scorecard_after_hours=None):
    interview = db.execute(
        "insert into interview (org_id, application_id, kind, title, status, scheduled_start,"
        " scheduled_end, timezone) values (%s, %s, 'technical', 'Systems', 'scheduled', %s, %s,"
        " 'UTC') returning id",
        (data["org"], application, start, start + dt.timedelta(hours=1)),
    ).fetchone()["id"]
    db.execute(
        "insert into interview_participant (org_id, interview_id, user_id, role)"
        " values (%s, %s, %s, 'interviewer')",
        (data["org"], interview, user),
    )
    if scorecard_after_hours is not None:
        db.execute(
            "insert into scorecard (org_id, application_id, interview_id, template_id,"
            " submitted_by, overall, submitted_at) select %s, %s, %s, t.id, %s, 'yes', %s"
            " from scorecard_template t where t.org_id = %s limit 1",
            (
                data["org"],
                application,
                interview,
                user,
                start + dt.timedelta(hours=1 + scorecard_after_hours),
                data["org"],
            ),
        )
    return interview


def monday():
    today = dt.datetime.now(dt.UTC).date()
    return dt.datetime.combine(today - dt.timedelta(days=today.weekday()), dt.time(), tzinfo=dt.UTC)


def test_each_persons_load_and_feedback_speed(http):
    client, db, data = http
    application = apply(client, data)
    ivy_email = f"ivy-{data['slug']}@example.test"
    ivy = add_member(db, data["org"], "interviewer", ivy_email, "Ivy Interviewer")
    week = monday()
    login(client, data)
    assert client.put(f"/api/interviewer-limits/{ivy}", json={"weekly_limit": 2}).status_code == 200
    for hour in (9, 11, 14):
        seat(db, data, application, ivy, week + dt.timedelta(hours=hour))
    seat(db, data, application, ivy, week + dt.timedelta(days=8, hours=9))
    # Before this week: one sent in 4 hours, one in 30, and one never sent.
    seat(db, data, application, ivy, week - dt.timedelta(days=10), scorecard_after_hours=4)
    seat(db, data, application, ivy, week - dt.timedelta(days=8), scorecard_after_hours=30)
    seat(db, data, application, ivy, week - dt.timedelta(days=5))

    load = client.get("/api/interviewer-load", params={"week_start": week.date().isoformat()})
    assert load.status_code == 200, load.text
    body = load.json()
    assert body["everyone"] and body["feedback_days"] == 2
    [row] = [p for p in body["people"] if p["name"] == "Ivy Interviewer"]
    # This week's three count from Monday; this week's past ones are also owed.
    assert row["weekly_limit"] == 2 and row["this_week"] >= 3 and row["over_limit"]
    assert row["next_week"] == 1
    assert row["sent_90_days"] == 2 and row["median_hours_to_feedback"] == 17.0
    assert row["overdue"] >= 1 and row["owed"] >= row["overdue"]

    # Booking a fourth that week is flagged; another week is not.
    check = client.get(
        "/api/interviewer-load/check",
        params={"user_ids": [str(ivy)], "at": (week + dt.timedelta(days=1)).isoformat()},
    )
    assert check.json() == [
        {
            "user_id": str(ivy),
            "name": "Ivy Interviewer",
            "that_week": 3,
            "weekly_limit": 2,
            "over": True,
            "clash": False,
        }
    ]
    later = client.get(
        "/api/interviewer-load/check",
        params={"user_ids": [str(ivy)], "at": (week + dt.timedelta(days=21)).isoformat()},
    ).json()
    assert later[0]["that_week"] == 0 and not later[0]["over"]

    # Anyone else sees only their own line.
    sign_in_as(client, ivy_email)
    own = client.get("/api/interviewer-load").json()
    assert not own["everyone"] and [p["name"] for p in own["people"]] == ["Ivy Interviewer"]


def test_late_feedback_is_escalated_to_the_recruiter_once(http):
    client, db, data = http
    application = apply(client, data)
    ivy = add_member(
        db, data["org"], "interviewer", f"ivy-{data['slug']}@example.test", "Ivy Interviewer"
    )
    rita = add_member(
        db, data["org"], "recruiter", f"rita-{data['slug']}@example.test", "Rita Recruiter"
    )
    db.execute(
        "insert into job_team_member (org_id, job_id, user_id, role)"
        " values (%s, %s, %s, 'recruiter')",
        (data["org"], data["job"], rita),
    )
    now = dt.datetime.now(dt.UTC)
    seat(db, data, application, ivy, now - dt.timedelta(days=4))
    seat(db, data, application, ivy, now - dt.timedelta(hours=5))  # not late yet

    def run():
        from ats.core.email_config import site_address
        from ats.db import unscoped_tx

        async def go():
            async with unscoped_tx() as conn:
                row = await (
                    await conn.execute(
                        "select escalate_late_feedback(%s, 50) as n", (site_address(),)
                    )
                ).fetchone()
            return row["n"]

        return client.portal.call(go)

    login(client, data)
    # Every organization's late feedback is checked; this one's once.
    assert run() >= 1 and run() == 0
    told = db.execute(
        "select to_address::text as to_address, subject, body_text from system_email"
        " where org_id = %s and purpose = 'feedback_escalation'",
        (data["org"],),
    ).fetchall()
    assert sorted(t["to_address"] for t in told) == sorted([f"rita-{data['slug']}@example.test"])
    assert told[0]["subject"] == "Feedback late: Ivy Interviewer on Ada Lovelace"
    assert "?tab=interviews" in told[0]["body_text"]


def test_booking_someone_already_in_an_interview_is_flagged(http):
    client, db, data = http
    application = apply(client, data)
    ivy_email = f"ivy-{data['slug']}@example.test"
    ivy = add_member(db, data["org"], "interviewer", ivy_email, "Ivy Interviewer")
    nine = monday() + dt.timedelta(days=15, hours=9)
    booked = seat(db, data, application, ivy, nine)
    login(client, data)

    def clash(start, minutes=60, **more):
        found = client.get("/api/interviewer-load/check", params={
            "user_ids": [str(ivy)], "at": start.isoformat(),
            "until": (start + dt.timedelta(minutes=minutes)).isoformat(), **more})
        assert found.status_code == 200, found.text
        return found.json()[0]["clash"]

    assert clash(nine + dt.timedelta(minutes=10))
    assert not clash(nine + dt.timedelta(hours=1))  # Straight after is free.
    assert not clash(nine, ignore_interview=str(booked))  # Moving that one itself.

    # Someone who books no interviews learns nothing about a colleague's day.
    sign_in_as(client, ivy_email)
    assert not clash(nine + dt.timedelta(minutes=10))
