"""How a job is doing: days open, a fill-by date, and what needs attention (0092)."""

from __future__ import annotations

import datetime as dt

from test_http import add_member, apply, login
from test_http import http as http
from test_requisition_approvals import sign_in_as


def summary(client, job):
    [row] = [j for j in client.get("/api/jobs").json() if j["job_id"] == str(job)]
    return row


def kinds(row):
    return [a["kind"] for a in row["attention"]]


def backdate(db, sql, params):
    """Projections refuse direct changes (0004); a test may step around them."""
    with db.transaction():
        db.execute("set local session_replication_role = replica")
        db.execute(sql, params)


def interview_ended(db, data, application, days_ago):
    interview = db.execute(
        "insert into interview (org_id, application_id, kind, title, status, scheduled_start,"
        " scheduled_end, timezone) values (%s, %s, 'technical', 'Technical', 'completed',"
        " now() - make_interval(days => %s, hours => 1), now() - make_interval(days => %s),"
        " 'Europe/London') returning id",
        (data["org"], application, days_ago, days_ago),
    ).fetchone()["id"]
    db.execute(
        "insert into interview_participant (org_id, interview_id, user_id, role)"
        " values (%s, %s, %s, 'interviewer')",
        (data["org"], interview, data["user"]),
    )
    return interview


def test_an_open_job_says_what_needs_attention(http):
    client, db, data = http
    job = data["job"]
    application = apply(client, data)
    # The test organization keeps UTC's calendar, whatever this machine's is.
    soon = dt.datetime.now(dt.UTC).date() + dt.timedelta(days=3)
    db.execute(
        "update job set opened_at = now() - interval '40 days', target_filled_by = %s"
        " where id = %s",
        (soon, job),
    )
    login(client, data)

    fresh = summary(client, job)
    assert fresh["days_open"] == 40 and fresh["hires"] == 0
    assert fresh["target_filled_by"] == soon.isoformat()
    assert fresh["attention"] == [
        {"kind": "target_soon", "label": "Fill-by date in 3 days, 1 hire to make"}
    ]

    # Quiet for three weeks, stuck in a stage, and an interviewer owing feedback.
    backdate(db, "update application set applied_at = now() - interval '20 days' where id = %s",
             (application,))
    backdate(db, "update application_stage_entry set entered_at = now() - interval '20 days'"
             " where application_id = %s and exited_at is null", (application,))
    interview_ended(db, data, application, 3)
    worried = summary(client, job)
    assert [a["label"] for a in worried["attention"]] == [
        "No new applicants in 14 days",
        "1 person in one stage over 14 days",
        "1 scorecard overdue by over 2 days",
        "Fill-by date in 3 days, 1 hire to make",
    ]
    assert worried["last_applied_at"] is not None

    # Past the date, and then hired: nothing is left to make but to close it, and a
    # quiet posting no longer matters.
    db.execute(
        "update job set target_filled_by = (now() at time zone 'UTC')::date - 1 where id = %s",
        (job,),
    )
    assert "past_target" in kinds(summary(client, job))
    backdate(db, "update application set status = 'hired' where id = %s", (application,))
    hired = summary(client, job)
    assert hired["hires"] == 1 and hired["attention"] == [
        {"kind": "filled", "label": "Every opening is filled"}
    ]

    # A closed job needs no chasing, and stops counting days.
    db.execute(
        "update job set status = 'filled', closed_at = now() - interval '10 days' where id = %s",
        (job,),
    )
    closed = summary(client, job)
    assert closed["attention"] == [] and closed["days_open"] == 30
    assert closed["closed_at"] is not None


def test_a_draft_never_opened_has_no_days_and_no_flags(http):
    client, db, data = http
    login(client, data)
    created = client.post(
        "/api/jobs",
        json={"reference": "NEW-1", "title": "Designer", "target_filled_by": "2020-01-01"},
    )
    assert created.status_code == 201, created.text
    draft = created.json()
    assert draft["target_filled_by"] == "2020-01-01"
    assert draft["days_open"] is None and draft["attention"] == []

    # A fill-by date is changed and cleared like any other field.
    moved = client.patch(f"/api/jobs/{draft['job_id']}", json={"target_filled_by": "2031-06-30"})
    assert moved.json()["target_filled_by"] == "2031-06-30"
    untouched = client.patch(f"/api/jobs/{draft['job_id']}", json={"title": "Product Designer"})
    assert untouched.json()["target_filled_by"] == "2031-06-30"
    cleared = client.patch(f"/api/jobs/{draft['job_id']}", json={"target_filled_by": None})
    assert cleared.json()["target_filled_by"] is None


def test_each_organization_sets_what_needs_attention(http):
    client, db, data = http
    job = data["job"]
    application = apply(client, data)
    db.execute("update job set opened_at = now() - interval '40 days' where id = %s", (job,))
    backdate(db, "update application set applied_at = now() - interval '20 days' where id = %s",
             (application,))
    backdate(db, "update application_stage_entry set entered_at = now() - interval '20 days'"
             " where application_id = %s and exited_at is null", (application,))
    interview_ended(db, data, application, 3)
    login(client, data)
    assert client.get("/api/settings/job-health").json() == {
        "quiet_days": 14, "stuck_days": 14, "feedback_days": 2
    }
    assert kinds(summary(client, job)) == ["quiet", "stuck", "feedback_overdue"]

    saved = client.put(
        "/api/settings/job-health", json={"quiet_days": 30, "stuck_days": 21, "feedback_days": 5}
    )
    assert saved.status_code == 200, saved.text
    assert saved.json() == {"quiet_days": 30, "stuck_days": 21, "feedback_days": 5}
    assert summary(client, job)["attention"] == []
    client.put("/api/settings/job-health",
               json={"quiet_days": 30, "stuck_days": 7, "feedback_days": 1})
    assert [a["label"] for a in summary(client, job)["attention"]] == [
        "1 person in one stage over 7 days",
        "1 scorecard overdue by over 1 day",
    ]
    assert client.put(
        "/api/settings/job-health", json={"quiet_days": 0, "stuck_days": 7, "feedback_days": 1}
    ).status_code == 422

    # Everyone reads it; only administrators change it.
    email = f"recruiter-{data['slug']}@example.test"
    add_member(db, data["org"], "recruiter", email)
    sign_in_as(client, email)
    assert client.get("/api/settings/job-health").json()["stuck_days"] == 7
    refused = client.put(
        "/api/settings/job-health", json={"quiet_days": 9, "stuck_days": 9, "feedback_days": 9}
    )
    assert refused.status_code == 403


def test_the_health_view_shows_the_pipeline_as_a_funnel(http):
    client, db, data = http
    job = data["job"]
    first = apply(client, data)
    second = client.post(
        f"/api/careers/{data['slug']}/jobs/{job}/apply",
        json={"first_name": "Bo", "last_name": "Ng", "email": "bo@example.test",
              "consent_to_processing": True},
    ).json()["application_id"]
    login(client, data)
    stages = db.execute(
        "select id, name from job_stage where job_id = %s order by position", (job,)
    ).fetchall()
    moved = client.post(
        f"/api/applications/{first}/advance", json={"to_stage_id": str(stages[1]["id"])}
    )
    assert moved.status_code == 200, moved.text
    reason = db.execute(
        "select id from reason_code where org_id=%s and code='skills_gap'", (data["org"],)
    ).fetchone()["id"]
    rejected = client.post(
        f"/api/applications/{second}/reject", json={"reason_code_id": str(reason)}
    )
    assert rejected.status_code == 200, rejected.text

    health = client.get(f"/api/jobs/{job}/health")
    assert health.status_code == 200, health.text
    body = health.json()
    funnel = {row["stage_name"]: row for row in body["funnel"]}
    assert [row["stage_name"] for row in body["funnel"]] == [s["name"] for s in stages]
    assert funnel[stages[0]["name"]] == {"stage_name": stages[0]["name"], "now": 0, "reached": 2}
    assert funnel[stages[1]["name"]] == {"stage_name": stages[1]["name"], "now": 1, "reached": 1}
    assert body["applied_last_30_days"] == 2 and body["rejected"] == 1
    assert body["withdrawn"] == 0 and body["time_to_fill_days"] is None
    assert body["thresholds"] == {"quiet_days": 14, "stuck_days": 14, "feedback_days": 2}

    db.execute(
        "update job set status = 'filled', opened_at = now() - interval '25 days',"
        " closed_at = now() where id = %s",
        (job,),
    )
    assert client.get(f"/api/jobs/{job}/health").json()["time_to_fill_days"] == 25

    # Someone who cannot see the job learns nothing about it.
    email = f"outsider-{data['slug']}@example.test"
    add_member(db, data["org"], "recruiter", email)
    sign_in_as(client, email)
    assert client.get(f"/api/jobs/{job}/health").status_code == 404


def test_fill_by_days_count_on_the_organizations_calendar(http):
    client, db, data = http
    # Somewhere already on tomorrow's calendar than UTC, or still on yesterday's.
    zone = "Pacific/Kiritimati" if dt.datetime.now(dt.UTC).hour < 10 else "Pacific/Pago_Pago"
    db.execute("update organization set primary_timezone=%s where id=%s", (zone, data["org"]))
    from zoneinfo import ZoneInfo

    there = dt.datetime.now(ZoneInfo(zone)).date()
    db.execute(
        "update job set target_filled_by = %s where id = %s",
        (there + dt.timedelta(days=2), data["job"]),
    )
    login(client, data)
    assert summary(client, data["job"])["attention"] == [
        {"kind": "target_soon", "label": "Fill-by date in 2 days, 1 hire to make"}
    ]
