"""A referral's "review this" follow-up settles when the application closes (0151),
and the follow-ups a job raises reach its creator before its hiring manager (0150).

Both came out of the workflow walk of 7 November: a withdrawn candidate's
referral still asked to be reviewed, and a recruiter's own job sent its
follow-ups to the hiring manager.
"""

from __future__ import annotations

from test_http import add_member, login
from test_http import http as http
from test_referrals import member, refer, sign_in


def open_tasks(db, application):
    return db.execute(
        "select title, referral_id is not null as about_referral from follow_up_task"
        " where application_id = %s and completed_at is null order by created_at",
        (application,),
    ).fetchall()


def test_rejecting_a_referred_candidate_settles_the_review_and_nothing_else(http):
    client, db, data = http
    sign_in(client, member(db, data, "interviewer", "Ines"))
    referred = refer(client, data)
    assert referred.status_code == 201, referred.text
    application = db.execute(
        "select application_id from referral where id = %s", (referred.json()["referral_id"],)
    ).fetchone()["application_id"]
    [review] = open_tasks(db, application)
    assert review["title"] == "Review Ines's referral: Grace Hopper" and review["about_referral"]

    # Something else to do about the same person, which the closing must not touch.
    db.execute(
        "insert into follow_up_task (org_id, application_id, assignee_id, title, due_at)"
        " values (%s,%s,%s,'Call Grace back',now())",
        (data["org"], application, data["user"]),
    )
    login(client, data)
    reason = db.execute(
        "select id from reason_code where org_id=%s and code='skills_gap'", (data["org"],)
    ).fetchone()["id"]
    rejected = client.post(
        f"/api/applications/{application}/reject", json={"reason_code_id": str(reason)}
    )
    assert rejected.status_code == 200, rejected.text

    assert [task["title"] for task in open_tasks(db, application)] == ["Call Grace back"]
    settled = db.execute(
        "select completed_at is not null as done, completed_by from follow_up_task"
        " where application_id = %s and referral_id is not null",
        (application,),
    ).fetchone()
    # Settled by the closing itself, not by anyone on the team.
    assert settled["done"] is True and settled["completed_by"] is None


def test_with_no_recruiter_on_the_team_the_creator_comes_before_the_hiring_manager(http):
    client, db, data = http
    harper = add_member(db, data["org"], "hiring_manager", f"hm-{data['slug']}@example.test")
    db.execute("update job set hiring_manager_id = %s where id = %s", (harper, data["job"]))
    # Someone took the creator off the team and named no other recruiter.
    db.execute(
        "delete from job_team_member where job_id = %s and role = 'recruiter'", (data["job"],)
    )
    creator = db.execute(
        "select created_by from job where id = %s", (data["job"],)
    ).fetchone()["created_by"]
    who = db.execute(
        "select portal_responsible_member(%s) as who", (data["job"],)
    ).fetchone()["who"]
    assert who == creator != harper
