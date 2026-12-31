"""A job's creator comes before its hiring manager for what its candidates send in (0150).

The workflow walk of 7 November had a recruiter create a job and then find its
candidates' messages, withdrawals and referrals waiting on the hiring manager.
"""

from __future__ import annotations

import uuid

from test_hiring_team import sign_in, team_roles
from test_http import add_member
from test_http import http as http


def create_job(client, **fields):
    made = client.post("/api/jobs", json={
        "title": "Platform Engineer",
        "reference": "P" + uuid.uuid4().hex[:6].upper(),
        "employment_type": "full_time",
        "openings": 1,
        **fields,
    })
    assert made.status_code in (200, 201), made.text
    body = made.json()
    return body.get("job_id") or body["id"]


def recruiter_and_manager(db, data):
    email = f"rita-{data['slug']}@example.test"
    rita = add_member(db, data["org"], "recruiter", email, "Rita Recruiter")
    harper = add_member(db, data["org"], "hiring_manager", f"hm-{data['slug']}@example.test")
    return email, rita, harper


def someone_on(db, data, job, actor):
    """Put someone on the role the way every intake does: a decision, not a bare row."""
    return db.execute(
        "select out_application_id from introduce_candidate(%s,%s,'Pia','Owner',%s,null,null,"
        " 'sourced','user',%s)",
        (data["org"], job, f"pia-{uuid.uuid4().hex[:6]}@example.test", actor),
    ).fetchone()["out_application_id"]


def test_what_candidates_send_in_waits_on_the_creator_not_the_hiring_manager(http):
    client, db, data = http
    email, rita, harper = recruiter_and_manager(db, data)
    sign_in(client, email)
    job = create_job(client, hiring_manager_id=str(harper))
    application = someone_on(db, data, job, rita)

    db.execute("select portal_follow_up(%s, 'Pia wrote about Platform Engineer')", (application,))
    assignee = db.execute(
        "select assignee_id from follow_up_task where application_id = %s", (application,)
    ).fetchone()["assignee_id"]
    assert assignee == rita


def test_a_recruiter_on_the_team_still_comes_first(http):
    client, db, data = http
    email, rita, harper = recruiter_and_manager(db, data)
    sign_in(client, email)
    job = create_job(client, hiring_manager_id=str(harper))
    rob = add_member(db, data["org"], "recruiter", f"rob-{data['slug']}@example.test", "Rob")
    db.execute(
        "insert into job_team_member (org_id, job_id, user_id, role) values (%s,%s,%s,'recruiter')",
        (data["org"], job, rob),
    )
    assert db.execute(
        "select portal_responsible_member(%s) as who", (job,)
    ).fetchone()["who"] == rob


def test_being_the_creator_grants_no_seat_on_the_team(http):
    """A team seat would outlive a demotion; creating a job leaves the team alone."""
    client, db, data = http
    email, rita, harper = recruiter_and_manager(db, data)
    sign_in(client, email)
    job = create_job(client, hiring_manager_id=str(harper))
    assert team_roles(db, job, rita) == []

    application = someone_on(db, data, job, rita)
    candidate = db.execute(
        "select candidate_id from application where id = %s", (application,)
    ).fetchone()["candidate_id"]
    assert client.get(f"/api/candidates/{candidate}/profile").status_code == 200
    db.execute("update membership set role = 'limited' where user_id = %s", (rita,))
    assert client.get(f"/api/candidates/{candidate}/profile").status_code == 404
