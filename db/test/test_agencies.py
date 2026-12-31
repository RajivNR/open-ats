"""Recruitment agencies: what the team keeps, and what an agency reaches through its portal."""

from __future__ import annotations

import re

from test_documents import pdf
from test_http import PASSWORD, add_member, apply, login
from test_http import http as http

GRACE = {
    "first_name": "Grace",
    "last_name": "Hopper",
    "email": "Grace@Example.test",
    "phone": "+44 20 7946 0000",
    "linkedin_url": "linkedin.com/in/grace",
    "note": "Six years of compilers. Two months' notice.",
    "candidate_agreed": True,
}


def sign_in(client, email):
    client.post("/api/auth/logout")
    client.cookies.clear()
    response = client.post("/api/auth/login", json={"email": email, "password": PASSWORD})
    assert response.status_code == 200, response.text


def agency(client, data, name="Talent Bridge", email="rhea@talentbridge.test", jobs=True):
    """An agency with one contact, given the test role. The caller is signed in as the admin."""
    created = client.post("/api/agencies", json={"name": name, "terms": "18% of first-year pay"})
    assert created.status_code == 201, created.text
    agency_id = created.json()["id"]
    with_contact = client.post(
        f"/api/agencies/{agency_id}/contacts", json={"email": email, "full_name": "Rhea Nair"}
    )
    assert with_contact.status_code == 201, with_contact.text
    if jobs:
        given = client.put(f"/api/agencies/{agency_id}/jobs", json={"job_ids": [str(data["job"])]})
        assert given.status_code == 200, given.text
    return agency_id, with_contact.json()["contacts"][0]["id"]


def link_from_outbox(db, email, purpose):
    row = db.execute(
        "select body_text from system_email where to_address = %s and purpose = %s"
        " order by created_at desc limit 1",
        (email, purpose),
    ).fetchone()
    return None if row is None else re.search(r"/agency/sign-in#(\S+)", row["body_text"]).group(1)


def enter(client, db, data, email="rhea@talentbridge.test"):
    client.post("/api/auth/logout")
    client.cookies.clear()
    asked = client.post(f"/api/agency-portal/org/{data['slug']}/sign-in", json={"email": email})
    assert asked.status_code == 202, asked.text
    token = link_from_outbox(db, email, "agency_sign_in")
    assert token, "no link was emailed"
    started = client.post("/api/agency-portal/session", json={"token": token})
    assert started.status_code == 200, started.text
    return started.json(), token


def submit(client, data, **overrides):
    return client.post(
        "/api/agency-portal/submissions", json={**GRACE, "job_id": str(data["job"]), **overrides}
    )


def test_only_recruiting_roles_keep_agencies(http):
    client, db, data = http
    login(client, data)
    agency_id, contact = agency(client, data)
    listed = client.get("/api/agencies").json()
    assert [a["name"] for a in listed] == ["Talent Bridge"]
    assert listed[0]["jobs"][0]["job_id"] == str(data["job"])
    assert listed[0]["contacts"][0]["last_seen_at"] is None
    assert client.post("/api/agencies", json={"name": " talent bridge "}).status_code == 409
    assert (
        client.post(
            f"/api/agencies/{agency_id}/contacts",
            json={"email": "RHEA@talentbridge.test", "full_name": "Again"},
        ).status_code
        == 409
    )

    for role in ("hiring_manager", "interviewer", "limited"):
        email = f"{role}@{data['slug']}.test"
        add_member(db, data["org"], role, email)
        sign_in(client, email)
        assert client.get("/api/agencies").status_code == 403
        assert client.post("/api/agencies", json={"name": "Other"}).status_code == 403
        # And not through the tables either.
        assert client.put(
            f"/api/agencies/{agency_id}/jobs", json={"job_ids": []}
        ).status_code == 403


def test_a_recruiter_gives_an_agency_only_roles_they_manage(http):
    client, db, data = http
    login(client, data)
    agency_id, _ = agency(client, data, jobs=False)
    recruiter = f"rec@{data['slug']}.test"
    add_member(db, data["org"], "recruiter", recruiter)
    sign_in(client, recruiter)
    refused = client.put(f"/api/agencies/{agency_id}/jobs", json={"job_ids": [str(data["job"])]})
    assert refused.status_code == 403, refused.text
    assert client.get("/api/agencies").json()[0]["jobs"] == []


def test_asking_for_a_link_never_reveals_who_is_a_contact(http):
    client, db, data = http
    login(client, data)
    agency(client, data)
    client.post("/api/auth/logout")
    client.cookies.clear()
    assert client.get(f"/api/agency-portal/org/{data['slug']}").json()["name"] == "Test"
    assert client.get("/api/agency-portal/org/nowhere").status_code == 404

    url = f"/api/agency-portal/org/{data['slug']}/sign-in"
    unknown = client.post(url, json={"email": "nobody@example.test"})
    known = client.post(url, json={"email": "RHEA@talentbridge.test"})
    assert unknown.status_code == known.status_code == 202
    assert unknown.json() == known.json()
    assert link_from_outbox(db, "nobody@example.test", "agency_sign_in") is None
    assert link_from_outbox(db, "rhea@talentbridge.test", "agency_sign_in") is not None
    assert client.get("/api/agency-portal/me").status_code == 401


def test_an_agency_sees_its_roles_submits_and_follows_only_the_broad_outcome(http):
    client, db, data = http
    login(client, data)
    agency_id, _ = agency(client, data)
    # A second open role the agency was not given.
    other = db.execute(
        "insert into job(org_id,reference,title,status,created_by)"
        " values(%s,'SECRET','Chief of Staff','open',%s) returning id",
        (data["org"], data["user"]),
    ).fetchone()["id"]

    overview, token = enter(client, db, data)
    assert overview["agency_name"] == "Talent Bridge" and overview["organization_name"] == "Test"
    assert [j["title"] for j in overview["jobs"]] == ["Engineer"]
    assert overview["submissions"] == []
    assert "terms" not in overview
    # The link works once.
    assert client.post("/api/agency-portal/session", json={"token": token}).status_code == 401
    # The portal session opens nothing in the workspace.
    assert client.get("/api/auth/me").status_code == 401
    assert client.get("/api/agencies").status_code == 401
    assert client.get("/api/referrals/jobs").status_code == 401

    assert submit(client, data, candidate_agreed=False).status_code == 422
    assert submit(client, data, linkedin_url="javascript:alert(1)").status_code == 422
    assert submit(client, data, job_id=str(other)).status_code == 409

    sent = submit(client, data)
    assert sent.status_code == 201, sent.text
    body = sent.json()
    assert body["created"] is True and body["already_on_role"] is False
    mine = body["overview"]["submissions"]
    assert [(s["candidate_name"], s["progress"]) for s in mine] == [("Grace Hopper", "submitted")]
    assert set(mine[0]) == {
        "submission_id", "job_id", "job_title", "candidate_name", "submitted_by",
        "submitted_at", "progress",
    }

    row = db.execute(
        """
        select s.candidate_id, s.application_id, cs.kind::text as source, a.status::text as status,
               d.actor_kind::text as actor, s.known_before
          from agency_submission s
          join application a on a.id = s.application_id
          left join candidate_source cs on cs.id = a.source_id
          join decision d on d.application_id = a.id and d.decision_type = 'apply'
         where s.agency_id = %s
        """,
        (agency_id,),
    ).fetchone()
    assert row["source"] == "agency" and row["status"] == "active" and row["actor"] == "system"
    assert row["known_before"] is False

    # Sending the same person again changes nothing.
    again = submit(client, data, note="Chasing")
    assert again.status_code == 201 and again.json()["created"] is False
    assert db.execute(
        "select count(*) as n from agency_submission where org_id=%s", (data["org"],)
    ).fetchone()["n"] == 1

    # A resume, stored against the person.
    resume = client.post(
        f"/api/agency-portal/submissions/{body['submission_id']}/resume",
        files={"file": ("grace.pdf", pdf(), "application/pdf")},
    )
    assert resume.status_code == 201, resume.text
    assert db.execute(
        "select count(*) as n from document where candidate_id=%s and kind='resume'",
        (row["candidate_id"],),
    ).fetchone()["n"] == 1

    # The hiring team moves the person on; the agency learns only that something happened.
    login(client, data)
    received = client.get("/api/agencies/submissions").json()
    assert [(r["agency_name"], r["candidate_name"], r["contact_name"]) for r in received] == [
        ("Talent Bridge", "Grace Hopper", "Rhea Nair")
    ]
    on_profile = client.get(f"/api/candidates/{row['candidate_id']}/agency-submissions").json()
    assert on_profile[0]["agency_name"] == "Talent Bridge"
    assert on_profile[0]["job_title"] == "Engineer"
    reason = db.execute(
        "select id from reason_code where org_id=%s and code='skills_gap'", (data["org"],)
    ).fetchone()["id"]
    rejected = client.post(
        f"/api/applications/{row['application_id']}/reject",
        json={"reason_code_id": str(reason), "note": "Salary expectations far above the band"},
    )
    assert rejected.status_code == 200, rejected.text
    overview, _ = enter(client, db, data)
    assert overview["submissions"][0]["progress"] == "not_progressing"
    assert "Salary" not in str(overview)


def test_someone_already_on_the_role_is_not_the_agencys(http):
    client, db, data = http
    application = apply(client, data)  # Ada applies on the careers site first.
    login(client, data)
    agency_id, _ = agency(client, data)
    enter(client, db, data)
    sent = submit(client, data, first_name="Ada", last_name="Lovelace", email="ada@example.test")
    assert sent.status_code == 201, sent.text
    assert sent.json()["already_on_role"] is True
    assert sent.json()["overview"]["submissions"][0]["progress"] == "already_on_role"
    row = db.execute(
        "select application_id, already_on_role, known_before from agency_submission"
        " where org_id=%s",
        (data["org"],),
    ).fetchone()
    assert row["application_id"] is None and row["already_on_role"] and row["known_before"]
    # Still one application, with its own source.
    apps = db.execute(
        "select a.id, cs.kind::text as source from application a"
        " left join candidate_source cs on cs.id = a.source_id where a.job_id=%s",
        (data["job"],),
    ).fetchall()
    assert [str(a["id"]) for a in apps] == [application] and apps[0]["source"] != "agency"
    # No resume onto a record the agency did not introduce.
    refused = client.post(
        f"/api/agency-portal/submissions/{sent.json()['submission_id']}/resume",
        files={"file": ("ada.pdf", pdf(), "application/pdf")},
    )
    assert refused.status_code == 409


def test_agencies_never_see_each_others_people_and_switching_off_ends_access(http):
    client, db, data = http
    login(client, data)
    first, contact = agency(client, data)
    agency(client, data, name="Second Search", email="omar@second.test")

    enter(client, db, data)
    assert submit(client, data).status_code == 201
    overview, _ = enter(client, db, data, "omar@second.test")
    assert overview["agency_name"] == "Second Search" and overview["submissions"] == []
    # The same person from a second agency: recorded for the team, already on the role.
    second = submit(client, data)
    assert second.status_code == 201 and second.json()["already_on_role"] is True

    # An invitation from the team works as a sign-in link too.
    login(client, data)
    invited = client.post(f"/api/agencies/{first}/contacts/{contact}/invite")
    assert invited.status_code == 200 and invited.json()["email"] == "rhea@talentbridge.test"
    token = link_from_outbox(db, "rhea@talentbridge.test", "agency_invitation")
    client.post("/api/auth/logout")
    client.cookies.clear()
    assert client.post("/api/agency-portal/session", json={"token": token}).status_code == 200
    assert client.get("/api/agency-portal/me").status_code == 200
    portal_cookies = dict(client.cookies)

    # Taking the role away closes it to the agency; switching the contact off ends the session.
    login(client, data)
    assert client.put(f"/api/agencies/{first}/jobs", json={"job_ids": []}).status_code == 200
    off = client.put(f"/api/agencies/{first}/contacts/{contact}", json={"is_active": False})
    assert off.status_code == 200 and off.json()["contacts"][0]["is_active"] is False
    assert off.json()["contacts"][0]["last_seen_at"] is not None
    assert client.post(f"/api/agencies/{first}/contacts/{contact}/invite").status_code == 409
    client.post("/api/auth/logout")
    client.cookies.clear()
    client.cookies.update(portal_cookies)
    assert client.get("/api/agency-portal/me").status_code == 401
    # And no new link is sent, though the answer is the same as ever.
    links = "select count(*) as n from agency_portal_link where org_id=%s"
    before = db.execute(links, (data["org"],)).fetchone()["n"]
    asked = client.post(
        f"/api/agency-portal/org/{data['slug']}/sign-in", json={"email": "rhea@talentbridge.test"}
    )
    assert asked.status_code == 202
    assert db.execute(links, (data["org"],)).fetchone()["n"] == before


def test_export_names_the_agency_and_erasure_removes_the_submission(http):
    client, db, data = http
    login(client, data)
    agency(client, data)
    enter(client, db, data)
    assert submit(client, data).status_code == 201
    candidate = db.execute(
        "select candidate_id from agency_submission where org_id=%s", (data["org"],)
    ).fetchone()["candidate_id"]
    login(client, data)
    request = client.post(
        "/api/privacy/requests", json={"subject_email": "grace@example.test", "kind": "access"}
    ).json()
    base = f"/api/privacy/requests/{request['id']}"
    client.patch(base, json={"candidate_id": str(candidate), "status": "verifying"})
    exported = client.get(base + "/export")
    assert exported.status_code == 200, exported.text
    sent = exported.json()["data"]["agency_submissions"]
    assert [(s["agency"], s["job_title"], s["candidate_agreed"]) for s in sent] == [
        ("Talent Bridge", "Engineer", True)
    ]

    erasure = client.post(
        "/api/privacy/requests", json={"subject_email": "grace@example.test", "kind": "erasure"}
    ).json()
    erase_base = f"/api/privacy/requests/{erasure['id']}"
    client.patch(erase_base, json={"candidate_id": str(candidate), "status": "in_progress"})
    erased = client.post(erase_base + "/erase", json={"confirm_email": "grace@example.test"})
    assert erased.status_code == 200, erased.text
    assert db.execute(
        "select count(*) as n from agency_submission where org_id=%s", (data["org"],)
    ).fetchone()["n"] == 0
    overview, _ = enter(client, db, data)
    assert overview["submissions"] == []
