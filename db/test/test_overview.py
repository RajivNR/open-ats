"""The Overview: this week's numbers, upcoming interviews, feedback owed, and who waits."""

from __future__ import annotations

from test_http import PASSWORD, add_member, login
from test_http import http as http


def apply_as(client, data, first, email):
    response = client.post(
        f"/api/careers/{data['slug']}/jobs/{data['job']}/apply",
        json={"first_name": first, "last_name": "Tester", "email": email,
              "consent_to_processing": True},
    )
    assert response.status_code == 200, response.text
    return response.json()["application_id"]


def book(db, data, application, user, *, when, status="scheduled", role="interviewer"):
    interview = db.execute(
        "insert into interview (org_id, application_id, kind, title, status,"
        " scheduled_start, scheduled_end)"
        " values (%s,%s,'technical','Technical interview',%s, now() + %s::interval,"
        " now() + %s::interval + interval '1 hour') returning id",
        (data["org"], application, status, when, when),
    ).fetchone()["id"]
    if user:
        db.execute(
            "insert into interview_participant (org_id, interview_id, user_id, role)"
            " values (%s,%s,%s,%s)",
            (data["org"], interview, user, role),
        )
    return interview


def test_the_overview_shows_what_needs_the_caller(http):
    client, db, data = http
    upcoming = apply_as(client, data, "Una", "una.overview@example.test")
    owed = apply_as(client, data, "Owen", "owen.overview@example.test")
    # Wes applied ten days ago and is still in the first stage.
    wes = db.execute(
        "insert into candidate (org_id, first_name, last_name) values (%s,'Wes','Tester')"
        " returning id",
        (data["org"],),
    ).fetchone()["id"]
    waiting = db.execute(
        "insert into application (org_id, candidate_id, job_id, applied_at)"
        " values (%s,%s,%s, now() - interval '10 days') returning id",
        (data["org"], wes, data["job"]),
    ).fetchone()["id"]
    db.execute(
        "insert into decision (org_id, application_id, decision_type, to_stage_id, actor_kind,"
        " actor_user_id, occurred_at)"
        " select %s,%s,'apply', s.id, 'user', %s, now() - interval '10 days' from job_stage s"
        " where s.job_id = %s order by s.position limit 1",
        (data["org"], waiting, data["user"], data["job"]),
    )

    mine = book(db, data, upcoming, data["user"], when="2 days")
    book(db, data, upcoming, None, when="3 days")  # someone else's panel
    book(db, data, upcoming, None, when="10 days")  # beyond the week
    book(db, data, upcoming, data["user"], when="1 day", status="cancelled")
    held = book(db, data, owed, data["user"], when="-2 days")
    submitted = book(db, data, owed, data["user"], when="-3 days")
    db.execute(
        "insert into scorecard (org_id, application_id, interview_id, template_id,"
        " submitted_by, submitted_at, overall)"
        " select %s,%s,%s, t.id, %s, now(), 'yes' from scorecard_template t"
        " where t.org_id = %s order by t.created_at limit 1",
        (data["org"], owed, submitted, data["user"], data["org"]),
    )

    login(client, data)
    body = client.get("/api/overview").json()
    week = body["this_week"]
    assert week["applications"] == 2 and week["applications_previous"] == 1
    assert week["interviews_upcoming"] == 2 and week["waiting"] == 1

    assert [(i["interview_id"], i["mine"]) for i in body["upcoming"]][0] == (str(mine), True)
    assert [i["mine"] for i in body["upcoming"]] == [True, False]
    assert body["upcoming"][0]["candidate_name"] == "Una Tester"

    assert [f["interview_id"] for f in body["feedback_due"]] == [str(held)]
    assert body["feedback_due_total"] == 1

    [stuck] = body["waiting"]
    assert stuck["candidate_name"] == "Wes Tester" and stuck["days_waiting"] == 10
    assert body["stalled_after_days"] == 7
    assert week["interviews_mine"] == 1

    # The open job, with its three people grouped by how far along they are.
    assert body["open_jobs_total"] == 1
    [job] = body["pipelines"]
    assert (job["job_id"], job["title"]) == (str(data["job"]), "Engineer")
    assert job["is_published"] is True
    assert (job["active"], job["new_this_week"], job["stalled"]) == (3, 2, 1)
    assert job["stages"] == {"new": 3, "screening": 0, "interview": 0, "offer": 0}


def test_the_overview_only_counts_jobs_the_caller_can_see(http):
    client, db, data = http
    application = apply_as(client, data, "Vic", "vic.overview@example.test")
    book(db, data, application, data["user"], when="1 day")
    add_member(db, data["org"], "interviewer", "ivan.overview@example.test")
    client.post(
        "/api/auth/login", json={"email": "ivan.overview@example.test", "password": PASSWORD}
    )
    body = client.get("/api/overview").json()
    assert body["this_week"]["applications"] == 0
    assert body["upcoming"] == [] and body["waiting"] == [] and body["feedback_due"] == []
    assert body["pipelines"] == [] and body["open_jobs_total"] == 0
    assert body["this_week"]["interviews_mine"] == 0


def test_the_overview_keeps_a_live_interview_in_upcoming(http):
    client, db, data = http
    application = apply_as(client, data, "Lena", "lena.live.overview@example.test")
    live = book(db, data, application, data["user"], when="-30 minutes")
    no_end = book(db, data, application, data["user"], when="-20 minutes")
    db.execute("update interview set scheduled_end = null where id = %s", (no_end,))

    login(client, data)
    body = client.get("/api/overview").json()
    assert [row["interview_id"] for row in body["upcoming"]] == [str(live), str(no_end)]
    assert body["feedback_due"] == []


def test_feedback_is_not_owed_once_the_application_has_closed(http):
    client, db, data = http
    open_one = apply_as(client, data, "Opal", "opal.overview@example.test")
    closed = apply_as(client, data, "Cleo", "cleo.overview@example.test")
    owed = book(db, data, open_one, data["user"], when="-2 days")
    book(db, data, closed, data["user"], when="-2 days")
    login(client, data)
    reason = client.get("/api/reason-codes?category=withdrawal").json()[0]["id"]
    assert client.post(f"/api/applications/{closed}/actions", json={
        "action": "withdraw", "reason_code_id": reason, "note": "Took another offer",
    }).status_code == 200

    body = client.get("/api/overview").json()
    assert [f["interview_id"] for f in body["feedback_due"]] == [str(owed)]
    assert body["feedback_due_total"] == 1
    listed = client.get("/api/interviews?view=feedback").json()
    assert [item["interview_id"] for item in listed["items"]] == [str(owed)]
    assert listed["counts"]["feedback"] == 1


def test_next_steps_follow_the_application(http):
    """New to review, then ready to decide once every scorecard is in, then an offer to send."""
    client, db, data = http
    application = apply_as(client, data, "Nia", "nia.steps@example.test")
    login(client, data)

    def steps():
        body = client.get("/api/overview").json()
        mine = [s["kind"] for s in body["next_steps"] if s["application_id"] == application]
        assert all(body["next_steps_total"][kind] >= 1 for kind in mine)
        return mine

    assert steps() == ["new"]
    ivy = add_member(db, data["org"], "interviewer", "ivy.steps@example.test", "Ivy")
    ivan = add_member(db, data["org"], "interviewer", "ivan.steps@example.test", "Ivan")
    interview = book(db, data, application, ivy, when="-2 hours")
    db.execute(
        "insert into interview_participant (org_id, interview_id, user_id, role)"
        " values (%s,%s,%s,'interviewer')", (data["org"], interview, ivan))

    def score(user):
        db.execute(
            "insert into scorecard (org_id, application_id, interview_id, template_id,"
            " submitted_by, overall, submitted_at) select %s,%s,%s,t.id,%s,'yes',now()"
            " from scorecard_template t where t.org_id=%s limit 1",
            (data["org"], application, interview, user, data["org"]))

    score(ivy)
    assert "decide" not in steps()  # Ivan still owes his.
    score(ivan)
    assert "decide" in steps()
    later = book(db, data, application, ivy, when="2 days")
    assert "decide" not in steps()  # Another interview is still to come.
    db.execute("update interview set status = 'cancelled' where id = %s", (later,))
    assert "decide" in steps()
    db.execute(
        "insert into offer (org_id, application_id, status, base_salary, currency, pay_interval)"
        " values (%s,%s,'approved',1000,'GBP','year')", (data["org"], application))
    assert "offer" in steps()


def test_next_steps_are_for_people_who_manage_the_job(http):
    client, db, data = http
    apply_as(client, data, "Ned", "ned.steps@example.test")
    add_member(db, data["org"], "interviewer", "ines.steps@example.test", "Ines")
    client.post("/api/auth/login", json={"email": "ines.steps@example.test", "password": PASSWORD})
    assert client.get("/api/overview").json()["next_steps"] == []


def test_a_filled_job_waits_to_be_closed(http):
    """Every opening filled and the job still open: Overview and the jobs list say close it."""
    client, db, data = http
    hired = apply_as(client, data, "Hal", "hal.filled@example.test")
    apply_as(client, data, "Sue", "sue.filled@example.test")
    login(client, data)
    assert client.get("/api/overview").json()["filled_jobs"] == []

    openings = db.execute("select openings from job where id = %s", (data["job"],)).fetchone()
    with db.transaction():  # Past the guard that wants a decision behind it.
        db.execute("set local session_replication_role = replica")
        db.execute("update application set status = 'hired' where id = %s", (hired,))
    filled = client.get("/api/overview").json()["filled_jobs"]
    assert filled == [{"job_id": str(data["job"]), "title": filled[0]["title"], "hires": 1,
                       "openings": openings["openings"], "still_in": 1}]
    [job] = [j for j in client.get("/api/jobs").json() if j["job_id"] == str(data["job"])]
    assert job["attention"][0] == {"kind": "filled", "label": "Every opening is filled"}

    # Someone who cannot manage the job is not asked to close it.
    add_member(db, data["org"], "interviewer", "ivo.filled@example.test", "Ivo")
    client.post("/api/auth/logout")
    login(client, {**data, "email": "ivo.filled@example.test", "password": PASSWORD})
    assert client.get("/api/overview").json()["filled_jobs"] == []

    # Closed, it drops off.
    db.execute("update job set status = 'filled', closed_at = now() where id = %s", (data["job"],))
    client.post("/api/auth/logout")
    login(client, data)
    assert client.get("/api/overview").json()["filled_jobs"] == []
