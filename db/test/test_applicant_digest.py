"""The morning email of who applied to a job the day before (migration 0114)."""

from __future__ import annotations

from test_http import add_member, login
from test_http import http as http
from test_offer_letters import applicant


def run(client):
    from ats.core.applicant_digest import send_applicant_digests

    return client.portal.call(send_applicant_digests)


def digests(db, org):
    return db.execute(
        "select to_address::text as to_address, subject, body_text from system_email"
        " where org_id = %s and purpose = 'applicant_digest' order by created_at",
        (org,),
    ).fetchall()


def morning(db, user, after_eight=True):
    """Put the person in a time zone where it is now past 08:00, or not yet."""
    zone = db.execute(
        "select name from pg_timezone_names where name like '%%/%%' and"
        + (
            " (now() at time zone name)::time between '09:00' and '22:00'"
            if after_eight
            else " (now() at time zone name)::time between '01:00' and '07:00'"
        )
        + " order by name limit 1"
    ).fetchone()["name"]
    db.execute("update app_user set timezone = %s where id = %s", (zone, user))
    return zone


def applied_yesterday(db, application, zone):
    """Move an application into the window this morning's digest covers."""
    db.execute(
        "update application set applied_at ="
        " (((now() at time zone %s)::date + time '08:00') at time zone %s) - interval '3 hours'"
        " where id = %s",
        (zone, zone, application),
    )


def test_the_job_creator_gets_one_digest_of_yesterdays_applicants(http):
    client, db, data = http
    zone = morning(db, data["user"])
    login(client, data)
    first = applicant(client, data, "ada@example.test")
    second = applicant(client, data, "grace@example.test")
    applied_yesterday(db, first, zone)
    applied_yesterday(db, second, zone)
    # Someone the recruiter added themselves is not news to them.
    added = applicant(client, data, "alan@example.test")
    applied_yesterday(db, added, zone)
    db.execute("update application set created_by = %s where id = %s", (data["user"], added))

    assert run(client) == 1
    [digest] = digests(db, data["org"])
    assert digest["to_address"] == data["email"]
    assert digest["subject"] == "2 new applicants: Engineer"
    body = digest["body_text"]
    assert "2 people applied for Engineer in the last day:" in body
    line = "- Ada Lovelace, from Careers site: https://ats.example.test/candidates/"
    assert body.count(line) == 2
    assert f"Review them: https://ats.example.test/jobs/{data['job']}" in body
    assert "waiting for a first look" in body
    assert "Turn it off under Account, Security." in body
    # Once a morning, whatever arrives after the cut-off waits for tomorrow's.
    assert run(client) == 0
    applicant(client, data, "late@example.test")
    assert run(client) == 0


def test_nothing_goes_before_eight_in_the_morning(http):
    client, db, data = http
    zone = morning(db, data["user"], after_eight=False)
    application = applicant(client, data, "ada@example.test")
    db.execute(
        "update application set applied_at = now() - interval '20 hours' where id = %s",
        (application,),
    )
    assert zone and run(client) == 0 and digests(db, data["org"]) == []


def test_the_hiring_team_is_told_and_interviewers_are_not(http):
    client, db, data = http
    recruiter = add_member(db, data["org"], "recruiter", f"rita-{data['slug']}@example.test")
    interviewer = add_member(
        db, data["org"], "interviewer", f"ivan-{data['slug']}@example.test"
    )
    for user, role in ((recruiter, "recruiter"), (interviewer, "interviewer")):
        db.execute(
            "insert into job_team_member (org_id, job_id, user_id, role) values (%s, %s, %s, %s)",
            (data["org"], data["job"], user, role),
        )
        zone = morning(db, user)
    # With a recruiter on the team, the job's creator is no longer told.
    morning(db, data["user"])
    applied_yesterday(db, applicant(client, data, "ada@example.test"), zone)

    assert run(client) == 1
    assert [d["to_address"] for d in digests(db, data["org"])] == [
        f"rita-{data['slug']}@example.test"
    ]


def test_someone_can_turn_the_digest_off_and_keep_other_emails(http):
    client, db, data = http
    zone = morning(db, data["user"])
    login(client, data)
    assert client.get("/api/account/notifications").json() == {
        "email": True, "applicant_digest": True,
    }
    assert client.put(
        "/api/account/notifications", json={"email": True, "applicant_digest": False}
    ).json() == {"email": True, "applicant_digest": False}
    # A client that sends only the older setting leaves the digest as it was.
    assert client.put("/api/account/notifications", json={"email": True}).json() == {
        "email": True, "applicant_digest": False,
    }
    applied_yesterday(db, applicant(client, data, "ada@example.test"), zone)
    assert run(client) == 0

    client.put("/api/account/notifications", json={"email": True, "applicant_digest": True})
    assert run(client) == 1


def test_a_closed_job_sends_no_digest(http):
    client, db, data = http
    zone = morning(db, data["user"])
    applied_yesterday(db, applicant(client, data, "ada@example.test"), zone)
    db.execute("update job set status = 'closed' where id = %s", (data["job"],))
    assert run(client) == 0
