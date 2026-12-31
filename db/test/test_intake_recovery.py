"""Candidate intake rejects stale choices and serializes duplicate submissions."""

import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from test_http import apply, login
from test_http import http as http


@pytest.mark.parametrize("source_kind", ["missing", "inactive", "foreign"])
def test_intake_rejects_unavailable_sources_without_creating_a_person(http, source_kind):
    client, db, data = http
    login(client, data)
    source = uuid.uuid4()
    if source_kind != "missing":
        org = data["org"]
        if source_kind == "foreign":
            org = db.execute(
                "insert into organization(name,slug) values('Other',%s) returning id",
                (uuid.uuid4().hex,),
            ).fetchone()["id"]
        source = db.execute(
            "insert into candidate_source(org_id,kind,name,is_active)"
            " values(%s,'sourced','Unavailable',%s) returning id",
            (org, source_kind != "inactive"),
        ).fetchone()["id"]
    before = db.execute(
        "select count(*) as n from candidate where org_id=%s", (data["org"],)
    ).fetchone()["n"]
    response = client.post(
        "/api/candidates",
        json={
            "first_name": "Ada",
            "last_name": "Lovelace",
            "email": "new@example.test",
            "source_id": str(source),
        },
    )
    assert response.status_code == 422, response.text
    assert "source" in response.json()["detail"].lower()
    assert (
        db.execute(
            "select count(*) as n from candidate where org_id=%s", (data["org"],)
        ).fetchone()["n"]
        == before
    )


def test_assignment_rejects_an_unknown_source_without_an_application(http):
    client, db, data = http
    application = apply(client, data)
    candidate = db.execute(
        "select candidate_id from application where id=%s", (application,)
    ).fetchone()["candidate_id"]
    job = db.execute(
        "insert into job(org_id,reference,title,status,created_by)"
        " values(%s,'SECOND','Another role','open',%s) returning id",
        (data["org"], data["user"]),
    ).fetchone()["id"]
    login(client, data)
    response = client.post(
        f"/api/candidates/{candidate}/applications",
        json={
            "job_id": str(job),
            "source_id": str(uuid.uuid4()),
        },
    )
    assert response.status_code == 422, response.text
    assert (
        db.execute("select count(*) as n from application where job_id=%s", (job,)).fetchone()["n"]
        == 0
    )


def test_concurrent_manual_intake_creates_one_candidate(http):
    client, db, data = http
    login(client, data)
    payload = {"first_name": "Ada", "last_name": "Lovelace", "email": "race@example.test"}
    with ThreadPoolExecutor(max_workers=4) as executor:
        results = list(
            executor.map(lambda _: client.post("/api/candidates", json=payload), range(4))
        )
    assert sorted(response.status_code for response in results) == [201, 409, 409, 409]
    created = next(response for response in results if response.status_code == 201)
    candidate_id = created.json()["candidate"]["id"]
    assert all(
        response.json()["detail"]["candidate_id"] == candidate_id
        for response in results
        if response.status_code == 409
    )
    assert (
        db.execute(
            "select count(*) as n from candidate_email where org_id=%s and email=%s",
            (data["org"], payload["email"]),
        ).fetchone()["n"]
        == 1
    )


def test_recruiter_can_create_with_an_active_source_and_gets_no_hidden_duplicate_id(http):
    client, db, data = http
    source = db.execute(
        "select id from candidate_source where org_id=%s and is_active limit 1",
        (data["org"],),
    ).fetchone()["id"]
    hidden = db.execute(
        "insert into candidate(org_id,first_name,last_name) values(%s,'Hidden','Person')"
        " returning id",
        (data["org"],),
    ).fetchone()["id"]
    db.execute(
        "insert into candidate_email(org_id,candidate_id,email) values(%s,%s,%s)",
        (data["org"], hidden, "hidden@example.test"),
    )
    db.execute("update membership set role='recruiter' where user_id=%s", (data["user"],))
    login(client, data)
    assert client.get(f"/api/candidates/{hidden}/profile").status_code == 404
    payload = {"first_name": "Ada", "last_name": "Lovelace", "source_id": str(source)}
    duplicate = client.post("/api/candidates", json={**payload, "email": "hidden@example.test"})
    assert duplicate.status_code == 409, duplicate.text
    assert duplicate.json()["detail"]["code"] == "duplicate_email"
    assert "candidate_id" not in duplicate.json()["detail"]
    created = client.post("/api/candidates", json={**payload, "email": "new@example.test"})
    assert created.status_code == 201, created.text
