"""Talent pools: only people who agree to be kept on file, and out again when they withdraw."""

from __future__ import annotations

from test_http import PASSWORD, add_member, login
from test_http import http as http


def apply_as(client, data, first, email):
    response = client.post(
        f"/api/careers/{data['slug']}/jobs/{data['job']}/apply",
        json={"first_name": first, "last_name": "Pool", "email": email,
              "consent_to_processing": True},
    )
    assert response.status_code == 200, response.text
    return response.json()["application_id"]


def candidate_of(db, application):
    return str(
        db.execute("select candidate_id from application where id=%s", (application,)).fetchone()[
            "candidate_id"
        ]
    )


def consent(client, candidate, granted):
    response = client.post(
        f"/api/candidates/{candidate}/consent",
        json={"purpose": "talent_pool", "granted": granted, "note": "Asked on the phone"},
    )
    assert response.status_code == 201, response.text


def test_a_pool_takes_only_people_who_agreed_and_loses_them_when_they_withdraw(http):
    client, db, data = http
    agreed = candidate_of(db, apply_as(client, data, "Ana", "ana.pool@example.test"))
    not_asked = candidate_of(db, apply_as(client, data, "Ben", "ben.pool@example.test"))
    login(client, data)
    consent(client, agreed, True)

    created = client.post(
        "/api/talent-pools", json={"name": "Future leads", "description": "Strong, not now"}
    )
    assert created.status_code == 201, created.text
    pool = created.json()["id"]
    assert client.post("/api/talent-pools", json={"name": "Future leads"}).status_code == 409

    # Only people who agreed are offered.
    offered = client.get(f"/api/talent-pools/{pool}/candidates").json()
    assert [row["candidate_id"] for row in offered] == [agreed]

    result = client.post(
        f"/api/talent-pools/{pool}/members",
        json={"candidate_ids": [agreed, not_asked, agreed], "note": "Great systems thinker"},
    ).json()
    assert result["added"] == 1 and result["already"] == 0
    assert result["refused"] == [
        {"candidate_id": not_asked,
         "reason": "Has not agreed to be kept on file for other roles."}
    ]
    again = client.post(f"/api/talent-pools/{pool}/members", json={"candidate_ids": [agreed]})
    assert again.json()["already"] == 1

    detail = client.get(f"/api/talent-pools/{pool}").json()
    [member] = detail["members"]
    assert member["candidate_id"] == agreed and member["name"] == "Ana Pool"
    assert member["note"] == "Great systems thinker" and member["active_applications"] == 1
    assert client.get("/api/talent-pools").json()[0]["members"] == 1

    on_profile = client.get(f"/api/candidates/{agreed}/talent-pools").json()
    assert on_profile["consented"] is True
    assert [p["name"] for p in on_profile["pools"]] == ["Future leads"]

    # Withdrawing consent takes them out of every pool.
    consent(client, agreed, False)
    assert client.get(f"/api/talent-pools/{pool}").json()["members"] == []
    assert client.get(f"/api/candidates/{agreed}/talent-pools").json()["consented"] is False

    # Deleting a pool keeps the people.
    assert client.delete(f"/api/talent-pools/{pool}").status_code == 204
    assert db.execute("select 1 from candidate where id=%s", (agreed,)).fetchone()

    audited = db.execute(
        "select count(*) as n from audit_log where org_id=%s and entity_type like 'talent_pool%%'",
        (data["org"],),
    ).fetchone()["n"]
    assert audited > 0


def test_only_people_who_manage_candidates_manage_pools(http):
    client, db, data = http
    add_member(db, data["org"], "interviewer", "ines.pool@example.test")
    client.post(
        "/api/auth/login", json={"email": "ines.pool@example.test", "password": PASSWORD}
    )
    assert client.get("/api/talent-pools").status_code == 403
    assert client.post("/api/talent-pools", json={"name": "Mine"}).status_code == 403
