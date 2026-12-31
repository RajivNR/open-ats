"""Reports, continued (0098): the hiring plan and forecast, team activity, and
the weekly summary email."""

from __future__ import annotations

import datetime as dt

from test_http import add_member, apply, login, switch_user
from test_http import http as http

from ats.api.routers.hiring_reports import project

TODAY = dt.date(2026, 10, 18)
BENCH = {"applied": (20.0, 5), "interview": (6.0, 5), "offer": (2.0, 1), "opened": (30.0, 5)}


def job(openings=1, hires=0, target=None, opened_days_ago=10):
    opened = dt.datetime(2026, 10, 18, tzinfo=dt.UTC) - dt.timedelta(days=opened_days_ago)
    return {"openings": openings, "hires": hires, "target_filled_by": target, "opened_at": opened}


def test_the_forecast_reads_from_the_furthest_candidate():
    furthest, projected, outlook, why = project(
        job(target=dt.date(2026, 11, 30)), {"applied": 4, "interview": 1}, BENCH, 30.0, TODAY
    )
    assert (furthest, projected, outlook) == ("interview", dt.date(2026, 10, 24), "on_track")
    assert "about 6 days" in why and "5 hires" in why
    # A target sooner than the forecast is at risk.
    assert project(job(target=dt.date(2026, 10, 20)), {"interview": 1}, BENCH, 30.0, TODAY)[2] == (
        "at_risk"
    )
    # Past the target is late, whatever the pipeline.
    assert project(job(target=dt.date(2026, 10, 1)), {"interview": 1}, BENCH, 30.0, TODAY)[2] == (
        "late"
    )


def test_the_forecast_says_when_it_cannot_tell():
    assert project(job(openings=2, hires=2), {"applied": 3}, BENCH, 30.0, TODAY)[2] == "filled"
    furthest, projected, outlook, why = project(job(), {}, BENCH, 30.0, TODAY)
    assert (furthest, projected, outlook) == (None, None, "no_pipeline")
    assert "Nobody is in the running" in why
    # Too few past hires from the offer stage: the usual time to fill from opening.
    furthest, projected, outlook, why = project(
        job(opened_days_ago=10), {"offer": 1}, BENCH, 30.0, TODAY
    )
    assert projected == dt.date(2026, 11, 7) and "usual 30 days" in why
    # No history at all.
    assert project(job(), {"offer": 1}, {}, None, TODAY)[1:3] == (None, "unknown")


def hired_history(db, data, days_ago):
    """Past hires on the test job, as the forecast reads them: each entered the applied
    stage `days` ago and was hired today. Written past the guards on stage history."""
    with db.transaction():
        db.execute("set local session_replication_role = replica")
        db.execute(
            "update job set opened_at = now() - interval '30 days' where id = %s", (data["job"],)
        )
        for days in days_ago:
            application = db.execute(
                "insert into application (org_id, candidate_id, job_id, status, current_stage_id)"
                " select %s, c.id, %s, 'hired', s.id from candidate c, job_stage s"
                " where c.org_id = %s and s.job_id = %s and s.kind = 'applied'"
                " order by c.created_at limit 1 returning id, current_stage_id",
                (data["org"], data["job"], data["org"], data["job"]),
            ).fetchone()
            db.execute(
                "insert into application_stage_entry (org_id, application_id, job_stage_id,"
                " entered_at, exited_at)"
                " values (%s, %s, %s, now() - make_interval(days => %s), now())",
                (data["org"], application["id"], application["current_stage_id"], days),
            )
            db.execute(
                "insert into decision (org_id, application_id, decision_type, actor_kind,"
                " actor_user_id, occurred_at) values (%s, %s, 'hire', 'user', %s, now())",
                (data["org"], application["id"], data["user"]),
            )


def test_the_hiring_plan_forecasts_open_jobs_from_past_hires(http):
    client, db, data = http
    apply(client, data)
    hired_history(db, data, [10, 12, 14])
    db.execute(
        "update job set openings = 5, target_filled_by = current_date + 5 where id = %s",
        (data["job"],),
    )
    login(client, data)
    plan = client.get("/api/reports/hiring-plan")
    assert plan.status_code == 200, plan.text
    found = plan.json()
    steps = {b["step"]: (b["median_days"], b["samples"]) for b in found["benchmarks"]}
    assert steps["applied"] == (12.0, 3) and steps["opened"] == (30.0, 3)
    [row] = found["jobs"]
    assert row["pipeline"] == {"applied": 1} and row["furthest"] == "applied"
    assert row["projected"] == (dt.date.today() + dt.timedelta(days=12)).isoformat()
    assert row["outlook"] == "at_risk" and row["hires"] == 3 and row["to_hire"] == 2
    assert found["at_risk"] == 1 and found["to_hire"] == 2
    assert found["departments"] == [
        {
            "department": "No department",
            "open_jobs": 1,
            "openings": 5,
            "hires": 3,
            "to_hire": 2,
            "at_risk": 1,
        }
    ]


def test_team_activity_counts_what_each_person_did_for_administrators_only(http):
    client, db, data = http
    application = apply(client, data)
    login(client, data)
    stage = db.execute(
        "select id from job_stage where job_id = %s and kind = 'review'", (data["job"],)
    ).fetchone()["id"]
    moved = client.post(
        f"/api/applications/{application}/advance", json={"to_stage_id": str(stage)}
    )
    assert moved.status_code == 200, moved.text
    report = client.get("/api/reports/team-activity", params={"days": 30})
    assert report.status_code == 200, report.text
    me = next(m for m in report.json()["members"] if m["user_id"] == str(data["user"]))
    assert (me["advanced"], me["rejected"], me["role"]) == (1, 0, "admin")
    assert me["feedback_hours"] is None and me["replies_waiting"] == 0

    add_member(db, data["org"], "recruiter", f"rec-{data['slug']}@example.test")
    switch_user(client, f"rec-{data['slug']}@example.test")
    assert client.get("/api/reports/team-activity").status_code == 403


def test_the_weekly_summary_is_asked_for_and_counts_what_the_person_sees(http):
    client, db, data = http
    login(client, data)
    empty = client.get("/api/reports/weekly-summary").json()
    assert empty == {"subscribed": False, "preview_subject": None, "preview_body": None}
    apply(client, data)
    on = client.put("/api/reports/weekly-summary", json={"subscribed": True}).json()
    assert on["subscribed"] is True
    assert on["preview_subject"] == "Your hiring week: 1 new applicant"
    assert "- 1 new applicant" in on["preview_body"]
    assert "- Engineer: 1" in on["preview_body"]
    assert "/reports" in on["preview_body"]

    db.execute("select weekly_summary_sent(%s, %s, 'Subject', 'Body')", (data["org"], data["user"]))
    sent = db.execute(
        "select s.last_sent_at, e.to_address::text as to_address from report_subscription s,"
        " system_email e where s.user_id = %s and e.org_id = %s and e.purpose = 'weekly_summary'",
        (data["user"], data["org"]),
    ).fetchone()
    assert sent["last_sent_at"] and sent["to_address"] == data["email"]
    # Just sent: not due again this week, whatever the day.
    due = db.execute(
        "select user_id from weekly_summaries_due(1000) where org_id = %s", (data["org"],)
    ).fetchall()
    assert due == []

    off = client.put("/api/reports/weekly-summary", json={"subscribed": False}).json()
    assert off["subscribed"] is False
