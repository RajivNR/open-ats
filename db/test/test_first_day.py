"""A new organization's first day: what it starts with and what it is told to set up.

Found by walking a fresh install as its owner, recruiter, hiring manager,
interviewer and candidates (2026-10-30).
"""

from test_http import add_member, apply, login, switch_user
from test_http import http as http

from ats.core.offer_letters import STANDARD_TEMPLATE


def steps(client):
    response = client.get("/api/overview/setup")
    assert response.status_code == 200, response.text
    return {step["key"]: step["done"] for step in response.json()["steps"]}


def test_setup_steps_follow_what_the_organization_has_done(http):
    client, db, data = http
    login(client, data)
    first = steps(client)
    assert list(first) == [
        "email", "timezone", "team", "careers_brand", "first_job", "candidate_emails",
    ]
    # The fixture's job is already on the careers site; nothing else is done.
    assert first == {
        "email": False, "timezone": False, "team": False, "careers_brand": False,
        "first_job": True, "candidate_emails": False,
    }
    assert client.get("/api/overview/setup").json()["timezone"] == "UTC"

    assert client.put(
        "/api/settings/organization",
        json={"name": "Test", "primary_timezone": "Asia/Kolkata"},
    ).status_code == 200
    invited = client.post(
        "/api/team/invitations", json={"email": "new.person@example.test", "role": "recruiter"}
    )
    assert invited.status_code == 201, invited.text
    db.execute("update organization set brand_color='#0e6474' where id=%s", (data["org"],))
    db.execute(
        "update automation_rule set is_active=true, activated_at=now(), activated_by=%s"
        " where org_id=%s and trigger='application_received'",
        (data["user"], data["org"]),
    )
    now = steps(client)
    assert now["timezone"] and now["team"] and now["careers_brand"] and now["candidate_emails"]
    assert not now["email"]


def test_setup_steps_are_for_owners_and_administrators(http):
    client, db, data = http
    add_member(db, data["org"], "recruiter", f"rita-{data['slug']}@example.test", "Rita")
    switch_user(client, f"rita-{data['slug']}@example.test")
    assert client.get("/api/overview/setup").status_code == 403


def test_the_time_zone_must_be_one_postgresql_knows(http):
    client, db, data = http
    login(client, data)
    db.execute("update organization set primary_locale='en-GB' where id=%s", (data["org"],))
    refused = client.put(
        "/api/settings/organization", json={"name": "Test", "primary_timezone": "IST"}
    )
    assert refused.status_code == 422
    assert "not a time zone" in refused.text
    saved = client.put(
        "/api/settings/organization", json={"name": "Renamed", "primary_timezone": "Europe/London"}
    )
    assert saved.status_code == 200, saved.text
    row = db.execute(
        "select name, primary_timezone, primary_locale from organization where id=%s",
        (data["org"],),
    ).fetchone()
    # The locale, no longer asked for, is left as it was.
    assert row == {
        "name": "Renamed", "primary_timezone": "Europe/London", "primary_locale": "en-GB",
    }


def test_the_first_job_gets_a_reference_to_start_from(http):
    client, db, data = http
    login(client, data)
    assert client.get("/api/job-options").json()["suggested_reference"] == "TEST-2"
    db.execute("delete from job_posting where org_id=%s", (data["org"],))
    db.execute("delete from job where org_id=%s", (data["org"],))
    assert client.get("/api/job-options").json()["suggested_reference"] == "JOB-001"


def test_a_new_organization_can_send_an_offer_letter(http):
    client, db, data = http
    rows = db.execute(
        "select name, body, is_active from offer_letter_template where org_id=%s", (data["org"],)
    ).fetchall()
    assert rows == [{"name": "Standard offer", "body": STANDARD_TEMPLATE, "is_active": True}]
    # Installing defaults again, or for an organization with letters of its own, adds nothing.
    db.execute("select install_offer_letter_defaults(%s)", (data["org"],))
    db.execute("update offer_letter_template set name='Ours' where org_id=%s", (data["org"],))
    db.execute("select install_offer_letter_defaults(%s)", (data["org"],))
    assert db.execute(
        "select count(*) as n from offer_letter_template where org_id=%s", (data["org"],)
    ).fetchone()["n"] == 1


def test_an_invitation_says_when_email_cannot_leave_yet(http):
    client, db, data = http
    login(client, data)
    invited = client.post(
        "/api/team/invitations", json={"email": "waiting@example.test", "role": "interviewer"}
    ).json()
    assert invited["email_status"] == "queued"
    assert "not set up" in invited["email_problem"]


def test_an_interview_stage_knows_whether_its_interview_is_booked(http):
    client, db, data = http
    application = apply(client, data)
    login(client, data)
    interview_stage = db.execute(
        "select id from job_stage where job_id=%s and kind='interview' order by position limit 1",
        (data["job"],),
    ).fetchone()["id"]
    db.execute(
        "insert into decision(org_id,application_id,decision_type,to_stage_id,actor_kind,"
        "actor_user_id) values(%s,%s,'advance',%s,'user',%s)",
        (data["org"], application, interview_stage, data["user"]),
    )
    candidate = db.execute(
        "select candidate_id from application where id=%s", (application,)
    ).fetchone()["candidate_id"]

    def planned():
        rows = client.get(f"/api/candidates/{candidate}/profile").json()["applications"]
        return next(row for row in rows if row["application_id"] == application)

    row = planned()
    assert row["stage_kind"] == "interview" and row["stage_interview_planned"] is False
    db.execute(
        "insert into interview(org_id,application_id,job_stage_id,title,kind)"
        " values(%s,%s,%s,'Technical interview','technical')",
        (data["org"], application, interview_stage),
    )
    assert planned()["stage_interview_planned"] is True
