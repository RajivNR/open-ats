"""A job's hiring team (0084): who joins it by being booked to interview, and who
an owner, administrator or the job's own recruiter adds and removes by hand."""

from __future__ import annotations

from test_http import PASSWORD, add_member, login
from test_http import http as http
from test_overview import apply_as, book


def sign_in(client, email):
    client.post("/api/auth/logout")
    client.cookies.clear()
    response = client.post("/api/auth/login", json={"email": email, "password": PASSWORD})
    assert response.status_code == 200, response.text


def team_roles(db, job, user):
    return [
        row["role"]
        for row in db.execute(
            "select role::text as role from job_team_member where job_id=%s and user_id=%s"
            " order by role",
            (job, user),
        ).fetchall()
    ]


def test_booking_someone_to_interview_lets_them_open_the_job(http):
    client, db, data = http
    application = apply_as(client, data, "Pia", "pia.team@example.test")
    email = f"ivy-{data['slug']}@example.test"
    ivy = add_member(db, data["org"], "interviewer", email, "Ivy")

    sign_in(client, email)
    assert client.get(f"/api/jobs/{data['job']}").status_code == 404

    interview = book(db, data, application, ivy, when="1 day")
    assert team_roles(db, data["job"], ivy) == ["interviewer"]
    assert client.get(f"/api/jobs/{data['job']}").status_code == 200
    listed = client.get("/api/interviews").json()
    assert [item["interview_id"] for item in listed["items"]] == [str(interview)]


def test_a_team_role_already_held_is_kept_and_organizers_do_not_join(http):
    client, db, data = http
    application = apply_as(client, data, "Pia", "pia.keep@example.test")
    harper = add_member(db, data["org"], "hiring_manager", f"hm-{data['slug']}@example.test")
    db.execute(
        "insert into job_team_member (org_id, job_id, user_id, role)"
        " values (%s,%s,%s,'hiring_manager')",
        (data["org"], data["job"], harper),
    )
    organizer = add_member(db, data["org"], "recruiter", f"org-{data['slug']}@example.test")

    book(db, data, application, harper, when="1 day")
    book(db, data, application, organizer, when="2 days", role="organizer")

    assert team_roles(db, data["job"], harper) == ["hiring_manager"]
    assert team_roles(db, data["job"], organizer) == []


def test_the_team_is_listed_added_to_and_removed_from(http):
    client, db, data = http
    harper_email = f"harper-{data['slug']}@example.test"
    harper = add_member(db, data["org"], "hiring_manager", harper_email, "Harper")
    login(client, data)

    listed = client.get(f"/api/jobs/{data['job']}/team").json()
    assert listed["can_edit"] is True
    # Nobody has been added, but whoever created the job always sees it.
    assert [(m["full_name"], m["is_creator"], m["roles"]) for m in listed["members"]] == [
        ("Owner", True, []),
    ]

    added = client.post(
        f"/api/jobs/{data['job']}/team", json={"user_id": str(harper), "role": "hiring_manager"}
    )
    assert added.status_code == 200, added.text
    assert [m["roles"] for m in added.json()["members"] if m["full_name"] == "Harper"] == [
        ["hiring_manager"]
    ]
    sign_in(client, harper_email)
    assert client.get(f"/api/jobs/{data['job']}").status_code == 200
    # As the job's hiring manager she may change its team as well.
    assert client.get(f"/api/jobs/{data['job']}/team").json()["can_edit"] is True

    sign_in(client, data["email"])
    removed = client.delete(f"/api/jobs/{data['job']}/team/{harper}?role=hiring_manager")
    assert removed.status_code == 200, removed.text
    assert all(m["full_name"] != "Harper" for m in removed.json()["members"])
    sign_in(client, harper_email)
    assert client.get(f"/api/jobs/{data['job']}").status_code == 404
    assert client.get(f"/api/jobs/{data['job']}/team").status_code == 404


def test_only_members_join_and_only_managers_change_it(http):
    client, db, data = http
    ivy_email = f"ivy-only-{data['slug']}@example.test"
    ivy = add_member(db, data["org"], "interviewer", ivy_email, "Ivy")
    gone = add_member(db, data["org"], "interviewer", f"gone-{data['slug']}@example.test")
    db.execute("update membership set is_active=false where user_id=%s", (gone,))
    login(client, data)

    refused = client.post(
        f"/api/jobs/{data['job']}/team", json={"user_id": str(gone), "role": "interviewer"}
    )
    assert refused.status_code == 422
    # Approvers come and go with the approval chain, not by hand.
    assert client.post(
        f"/api/jobs/{data['job']}/team", json={"user_id": str(ivy), "role": "approver"}
    ).status_code == 422

    assert client.post(
        f"/api/jobs/{data['job']}/team", json={"user_id": str(ivy), "role": "interviewer"}
    ).status_code == 200
    sign_in(client, ivy_email)
    seen = client.get(f"/api/jobs/{data['job']}/team")
    assert seen.status_code == 200 and seen.json()["can_edit"] is False
    assert client.post(
        f"/api/jobs/{data['job']}/team", json={"user_id": str(ivy), "role": "hiring_manager"}
    ).status_code == 403
    assert team_roles(db, data["job"], ivy) == ["interviewer"]


def test_the_create_form_opens_with_a_reference_and_currency_to_keep(http):
    client, db, data = http
    login(client, data)
    db.execute(
        "insert into job (org_id, reference, title, status, created_by, salary_min,"
        " salary_currency, salary_interval, created_at)"
        " values (%s,'ENG-009','Older','open',%s,1,'EUR','year', now() - interval '1 day'),"
        "        (%s,'ENG-010','Taken','draft',%s,null,null,null, now() - interval '2 days')",
        (data["org"], data["user"], data["org"], data["user"]),
    )
    db.execute("update job set created_at = now() - interval '3 days' where id=%s", (data["job"],))
    options = client.get("/api/job-options").json()
    # After the newest job's reference, skipping one already taken.
    assert options["suggested_reference"] == "ENG-011"
    assert options["default_currency"] == "EUR"
