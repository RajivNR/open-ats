"""Custom roles and department/location scopes (migration 0132)."""

from __future__ import annotations

from test_http import PASSWORD, add_member, apply, login
from test_http import http as http


def _sign_in(client, email):
    client.cookies.clear()
    response = client.post("/api/auth/login", json={"email": email, "password": PASSWORD})
    assert response.status_code == 200, response.text


def _job_ids(client):
    return {j["job_id"] for j in client.get("/api/jobs").json()}


def test_a_scoped_role_follows_departments_jobs_and_edits(http):
    client, db, data = http
    org = data["org"]
    # Engineering is one of the departments a workspace starts with (0147).
    engineering = db.execute(
        "select id from department where org_id = %s and name = 'Engineering'", (org,)
    ).fetchone()["id"]
    platform = db.execute(
        "insert into department (org_id, name, parent_id) values (%s, 'Platform', %s) returning id",
        (org, engineering),
    ).fetchone()["id"]
    bengaluru = db.execute(
        "insert into location (org_id, name, city) values (%s, 'Bengaluru office', 'Bengaluru')"
        " returning id",
        (org,),
    ).fetchone()["id"]
    db.execute("update job set department_id = %s where id = %s", (platform, data["job"]))
    other = db.execute(
        "insert into job (org_id, reference, title, status, created_by)"
        " values (%s, 'SALES-1', 'Account executive', 'open', %s) returning id",
        (org, data["user"]),
    ).fetchone()["id"]
    apply(client, data)
    member = add_member(db, org, "interviewer", "priya@example.test", "Priya")

    login(client, data)
    assert client.post("/api/settings/roles", json={
        "name": "Loose", "base_role": "recruiter", "department_ids": [str(engineering)]
    }).status_code == 422
    made = client.post("/api/settings/roles", json={
        "name": "Engineering recruiter",
        "description": "Works every engineering job.",
        "base_role": "recruiter",
        "scope_team_role": "recruiter",
        "department_ids": [str(engineering)],
    })
    assert made.status_code == 201, made.text
    role = made.json()
    assert role["jobs"] == 1 and role["departments"][0]["name"] == "Engineering"

    assigned = client.put(f"/api/team/members/{member}/role", json={"access_role_id": role["id"]})
    assert assigned.status_code == 200, assigned.text
    row = db.execute(
        "select role::text from membership where user_id = %s", (member,)
    ).fetchone()
    assert row["role"] == "recruiter"
    owner_refused = client.put(
        f"/api/team/members/{data['user']}/role", json={"access_role_id": role["id"]}
    )
    assert owner_refused.status_code == 409
    [listed] = [m for m in client.get("/api/team").json()["members"] if m["user_id"] == str(member)]
    assert listed["access_role_name"] == "Engineering recruiter"

    team = client.get(f"/api/jobs/{data['job']}/team").json()["members"]
    [priya] = [m for m in team if m["user_id"] == str(member)]
    assert priya["scope_roles"] == ["recruiter"]
    refused = client.request(
        "DELETE", f"/api/jobs/{data['job']}/team/{member}", params={"role": "recruiter"}
    )
    assert refused.status_code == 409

    _sign_in(client, "priya@example.test")
    assert _job_ids(client) == {str(data["job"])}
    board = client.get(f"/api/jobs/{data['job']}/board")
    assert board.status_code == 200 and "Ada" in board.text
    assert client.get("/api/settings/roles").status_code == 403

    # A new engineering job is covered the moment it exists.
    newer = db.execute(
        "insert into job (org_id, reference, title, status, created_by, department_id)"
        " values (%s, 'ENG-2', 'SRE', 'open', %s, %s) returning id",
        (org, data["user"], engineering),
    ).fetchone()["id"]
    assert _job_ids(client) == {str(data["job"]), str(newer)}

    # Narrowed to a location, it covers only jobs there.
    login(client, data)
    db.execute("insert into job_location (org_id, job_id, location_id) values (%s,%s,%s)",
               (org, other, bengaluru))
    edited = client.put(f"/api/settings/roles/{role['id']}", json={
        "name": "Bengaluru recruiter", "base_role": "recruiter", "scope_team_role": "observer",
        "location_ids": [str(bengaluru)],
    })
    assert edited.status_code == 200 and edited.json()["jobs"] == 1
    _sign_in(client, "priya@example.test")
    assert _job_ids(client) == {str(other)}

    # Taking the role away keeps the account role and drops the scope.
    login(client, data)
    cleared = client.put(f"/api/team/members/{member}/role", json={"access_role_id": None})
    assert cleared.status_code == 200
    assert db.execute(
        "select count(*) n from job_team_member where user_id = %s", (member,)
    ).fetchone()["n"] == 0
    _sign_in(client, "priya@example.test")
    assert _job_ids(client) == set()


def test_an_explicit_place_survives_the_scope_and_a_manual_role_replaces_a_custom_one(http):
    client, db, data = http
    org = data["org"]
    member = add_member(db, org, "recruiter", "sam@example.test", "Sam")
    login(client, data)
    role = client.post("/api/settings/roles", json={
        "name": "Everything observer", "base_role": "recruiter", "scope_team_role": "observer",
    }).json()
    client.put(f"/api/team/members/{member}/role", json={"access_role_id": role["id"]})
    added = client.post(f"/api/jobs/{data['job']}/team",
                        json={"user_id": str(member), "role": "observer"})
    assert added.status_code == 200
    client.put(f"/api/team/members/{member}/role", json={"access_role_id": None})
    rows = db.execute(
        "select role::text, via_scope from job_team_member where user_id = %s", (member,)
    ).fetchall()
    assert rows == [{"role": "observer", "via_scope": False}]

    client.put(f"/api/team/members/{member}/role", json={"access_role_id": role["id"]})
    changed = client.put(f"/api/team/members/{member}", json={
        "role": "hiring_manager", "is_active": True})
    assert changed.status_code == 200
    row = db.execute(
        "select role::text, access_role_id from membership where user_id = %s", (member,)
    ).fetchone()
    assert row == {"role": "hiring_manager", "access_role_id": None}
