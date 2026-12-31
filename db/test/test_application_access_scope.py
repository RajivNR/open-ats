"""Panel and approval grants must not become job-wide candidate browsing."""

from __future__ import annotations

import pytest
from test_http import PASSWORD, add_member, login
from test_http import http as http
from test_overview import apply_as, book


def sign_in(client, email):
    client.cookies.clear()
    response = client.post("/api/auth/login", json={"email": email, "password": PASSWORD})
    assert response.status_code == 200, response.text


@pytest.mark.parametrize("role", ["interviewer", "limited", "recruiter", "hiring_manager"])
def test_panel_scope_revokes_and_explicit_observer_grant_is_independent(http, role):
    client, db, data = http
    assigned = apply_as(client, data, "Assigned", "assigned.scope@example.test")
    other = apply_as(client, data, "Other", "other.scope@example.test")
    people = {
        str(row["id"]): row["candidate_id"]
        for row in db.execute(
            "select id,candidate_id from application where id=any(%s::uuid[])",
            ([assigned, other],),
        ).fetchall()
    }
    email = f"panel-{data['slug']}@example.test"
    actor = add_member(db, data["org"], role, email)
    interview = book(db, data, assigned, actor, when="1 day")
    sign_in(client, email)
    own = f"/api/candidates/{people[assigned]}/profile"
    foreign = f"/api/candidates/{people[other]}/profile"
    assert client.get(own).status_code == 200
    assert client.get(foreign).status_code == 404
    hits = client.get("/api/candidates/search").json()["hits"]
    assert {row["candidate_id"] for row in hits} == {str(people[assigned])}
    db.execute(
        "delete from interview_participant where interview_id=%s and user_id=%s",
        (interview, actor),
    )
    assert client.get(own).status_code == 404
    assert client.get(foreign).status_code == 404
    # The stale interviewer team row from older versions grants no applicant access.
    assert db.execute(
        "select 1 from job_team_member where job_id=%s and user_id=%s",
        (data["job"], actor),
    ).fetchone()
    login(client, data)
    response = client.post(
        f"/api/jobs/{data['job']}/team", json={"user_id": str(actor), "role": "observer"}
    )
    assert response.status_code == 200
    sign_in(client, email)
    assert client.get(own).status_code == 200
    assert client.get(foreign).status_code == 200


@pytest.mark.parametrize("status", ["cancelled", "no_show"])
def test_cancelled_panel_does_not_keep_application_access(http, status):
    client, db, data = http
    application = apply_as(client, data, "Cancelled", "cancelled.scope@example.test")
    candidate = db.execute(
        "select candidate_id from application where id=%s", (application,)
    ).fetchone()["candidate_id"]
    email = f"cancelled-{data['slug']}@example.test"
    actor = add_member(db, data["org"], "interviewer", email)
    interview = book(db, data, application, actor, when="1 day")
    sign_in(client, email)
    assert client.get(f"/api/candidates/{candidate}/profile").status_code == 200
    db.execute("update interview set status=%s where id=%s", (status, interview))
    assert client.get(f"/api/candidates/{candidate}/profile").status_code == 404


def test_approver_can_open_job_approval_without_browsing_applicants(http):
    client, db, data = http
    application = apply_as(client, data, "Applicant", "approval.scope@example.test")
    candidate = db.execute(
        "select candidate_id from application where id=%s", (application,)
    ).fetchone()["candidate_id"]
    email = f"approver-{data['slug']}@example.test"
    actor = add_member(db, data["org"], "limited", email)
    db.execute(
        "insert into job_team_member(org_id,job_id,user_id,role) values(%s,%s,%s,'approver')",
        (data["org"], data["job"], actor),
    )
    sign_in(client, email)
    assert client.get(f"/api/jobs/{data['job']}/approval").status_code == 200
    assert client.get(f"/api/candidates/{candidate}/profile").status_code == 404
    assert client.get("/api/candidates/search").json()["hits"] == []


def test_one_accessible_application_does_not_expose_another_application_document(http):
    client, db, data = http
    first = apply_as(client, data, "Same", "same.scope@example.test")
    candidate = db.execute("select candidate_id from application where id=%s", (first,)).fetchone()[
        "candidate_id"
    ]
    other_job = db.execute(
        "insert into job(org_id,reference,title,status,created_by)"
        " values(%s,'OTHER-SCOPE','Other role','open',%s) returning id",
        (data["org"], data["user"]),
    ).fetchone()["id"]
    second = db.execute(
        "insert into application(org_id,candidate_id,job_id,is_prospect) values(%s,%s,%s,true)"
        " returning id",
        (data["org"], candidate, other_job),
    ).fetchone()["id"]
    email = f"document-{data['slug']}@example.test"
    actor = add_member(db, data["org"], "interviewer", email)
    book(db, data, first, actor, when="1 day")
    document = db.execute(
        "insert into document(org_id,candidate_id,application_id,kind,filename,storage_key,"
        "mime_type,byte_size,checksum_sha256) values(%s,%s,%s,'other','private.txt',%s,"
        "'text/plain',1,%s) returning id",
        (data["org"], candidate, second, f"private-{second}", "0" * 64),
    ).fetchone()["id"]
    sign_in(client, email)
    response = client.get(f"/api/candidates/{candidate}/profile")
    assert response.status_code == 200
    assert {a["application_id"] for a in response.json()["applications"]} == {first}
    assert all(d["id"] != str(document) for d in response.json()["documents"])
    db.execute("select set_config('ats.org_id',%s,false)", (str(data["org"]),))
    db.execute("select set_config('ats.user_id',%s,false)", (str(actor),))
    assert not db.execute(
        "select can_view_model_run(null,%s,%s) as allowed", (candidate, document)
    ).fetchone()["allowed"]
    assert (
        client.get(f"/api/candidates/{candidate}/documents/{document}/download").status_code == 404
    )
