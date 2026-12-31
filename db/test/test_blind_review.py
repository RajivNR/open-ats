"""Blind review (migration 0127)."""

from __future__ import annotations

from test_http import PASSWORD, add_member, apply, login
from test_http import http as http


def test_chosen_roles_review_blind_and_reveals_are_kept_and_logged(http):
    client, db, data = http
    application = apply(client, data)
    candidate = str(
        db.execute("select candidate_id from application where id=%s", (application,)).fetchone()[
            "candidate_id"
        ]
    )
    rex = add_member(db, data["org"], "recruiter", "rex@blind.test")
    db.execute(
        "insert into job_team_member (org_id, job_id, user_id, role) values (%s,%s,%s,'recruiter')",
        (data["org"], data["job"], rex),
    )

    login(client, data)
    assert client.get("/api/blind-review").json() == {"applies": False, "revealed": []}
    saved = client.put("/api/settings/blind-review", json={"roles": ["recruiter", "interviewer"]})
    assert saved.status_code == 200 and saved.json()["roles"] == ["interviewer", "recruiter"]
    assert client.put("/api/settings/blind-review", json={"roles": ["owner"]}).status_code == 422
    # Owners and administrators always see who candidates are.
    assert client.get("/api/blind-review").json()["applies"] is False

    client.cookies.clear()
    client.post("/api/auth/login", json={"email": "rex@blind.test", "password": PASSWORD})
    assert client.get("/api/blind-review").json() == {"applies": True, "revealed": []}
    assert client.post(f"/api/candidates/{candidate}/reveal").status_code == 204
    assert client.post(f"/api/candidates/{candidate}/reveal").status_code == 204
    assert client.get("/api/blind-review").json()["revealed"] == [candidate]
    logged = db.execute(
        "select count(*) as n from audit_log"
        " where action = 'candidate_revealed' and entity_id = %s",
        (candidate,),
    ).fetchone()["n"]
    assert logged == 1
    assert client.put("/api/settings/blind-review", json={"roles": []}).status_code == 403
