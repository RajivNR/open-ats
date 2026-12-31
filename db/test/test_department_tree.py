"""Departments that sit inside other departments (0146).

`department.parent_id` has been in the schema since the foundation migration
and nothing ever set it, so `access_role_jobs()` -- which walks it recursively
so a role scoped to a department also covers everything under it -- has never
had a tree deeper than one level to walk. These tests cover the column being
written for the first time, the shapes the database refuses, and the access
rule finally doing what the Roles screen has always claimed it does.
"""

import psycopg
import pytest
from test_http import add_member, login, switch_user
from test_http import http as http


def starting_department(client, name: str) -> dict:
    """One of the departments a workspace starts with (migration 0147).

    Not created here: a new organization already has nine, and asking for
    another "Engineering" is refused by the unique constraint on its name --
    which is the right answer, and not what these tests are about.
    """
    rows = {row["name"]: row for row in client.get("/api/settings").json()["department"]}
    assert name in rows, f"a workspace should start with {name}: {sorted(rows)}"
    return rows[name]


def add_department(client, name: str, parent: str | None = None, *, expect: int = 201):
    body: dict[str, object] = {"name": name, "is_active": True}
    if parent is not None:
        body["parent_id"] = parent
    response = client.post("/api/settings/reference/department", json=body)
    assert response.status_code == expect, response.text
    return response.json() if expect == 201 else response


def test_a_department_can_sit_inside_another(http):
    client, db, data = http
    login(client, data)
    engineering = starting_department(client, "Engineering")
    assert engineering["parent_id"] is None
    platform = add_department(client, "Platform", engineering["id"])
    assert platform["parent_id"] == engineering["id"]

    # It comes back with the settings the screen reads, so the tree can be drawn.
    departments = {row["name"]: row for row in client.get("/api/settings").json()["department"]}
    assert departments["Platform"]["parent_id"] == engineering["id"]


def test_a_department_cannot_contain_itself_directly_or_at_a_distance(http):
    client, db, data = http
    login(client, data)
    engineering = starting_department(client, "Engineering")
    platform = add_department(client, "Platform", engineering["id"])
    databases = add_department(client, "Databases", platform["id"])

    # Its own parent.
    refused = client.put(
        f"/api/settings/reference/department/{engineering['id']}",
        json={"name": "Engineering", "is_active": True, "parent_id": engineering["id"]},
    )
    assert refused.status_code == 422, refused.text
    assert "inside itself" in refused.json()["detail"]

    # Inside its own grandchild, which is the loop a tree cannot have.
    refused = client.put(
        f"/api/settings/reference/department/{engineering['id']}",
        json={"name": "Engineering", "is_active": True, "parent_id": databases["id"]},
    )
    assert refused.status_code == 422, refused.text
    assert "sub-departments" in refused.json()["detail"]

    # The rejected move changed nothing.
    rows = {row["name"]: row for row in client.get("/api/settings").json()["department"]}
    assert rows["Engineering"]["parent_id"] is None
    assert rows["Databases"]["parent_id"] == platform["id"]


def test_the_database_refuses_a_loop_even_with_the_policies_off(http):
    client, db, data = http
    login(client, data)
    engineering = starting_department(client, "Engineering")
    platform = add_department(client, "Platform", engineering["id"])
    # Not through the API: the rule belongs to the table, not to one caller.
    with pytest.raises(psycopg.errors.RestrictViolation, match="sub-departments"):
        db.execute(
            "update department set parent_id=%s where id=%s",
            (platform["id"], engineering["id"]),
        )


def test_switching_a_sub_department_off_leaves_it_where_it_is(http):
    client, db, data = http
    login(client, data)
    engineering = starting_department(client, "Engineering")
    platform = add_department(client, "Platform", engineering["id"])
    # What the Settings screen sends when someone presses "Switch off": no
    # parent in the body, because that is not what they were changing.
    saved = client.put(
        f"/api/settings/reference/department/{platform['id']}",
        json={"name": "Platform", "is_active": False},
    )
    assert saved.status_code == 200, saved.text
    rows = {row["name"]: row for row in client.get("/api/settings").json()["department"]}
    assert rows["Platform"]["parent_id"] == engineering["id"]
    assert rows["Platform"]["is_active"] is False

    # Sending it as null is how a department is taken back to the top level.
    moved = client.put(
        f"/api/settings/reference/department/{platform['id']}",
        json={"name": "Platform", "is_active": False, "parent_id": None},
    )
    assert moved.status_code == 200, moved.text
    rows = {row["name"]: row for row in client.get("/api/settings").json()["department"]}
    assert rows["Platform"]["parent_id"] is None


def test_an_access_role_scoped_to_a_department_covers_its_sub_departments(http):
    client, db, data = http
    login(client, data)
    engineering = starting_department(client, "Engineering")
    platform = add_department(client, "Platform", engineering["id"])

    # A job in the sub-department, not in Engineering itself.
    job = client.post(
        "/api/jobs",
        json={
            "title": "Database Engineer",
            "reference": f"DBE-{data['slug'][:6]}",
            "department_id": platform["id"],
            "employment_type": "full_time",
            "openings": 1,
        },
    )
    assert job.status_code == 201, job.text
    job_id = job.json()["job_id"]

    role = client.post(
        "/api/settings/roles",
        json={
            "name": "Engineering recruiter",
            "base_role": "recruiter",
            "can_view_eeo": False,
            "scope_team_role": "recruiter",
            "department_ids": [engineering["id"]],
            "location_ids": [],
        },
    )
    assert role.status_code == 201, role.text

    # The rule the Roles screen describes: scoped to Engineering, so the jobs
    # of everything under Engineering are in scope too.
    covered = db.execute(
        "select id from access_role_jobs(%s) as id", (role.json()["id"],)
    ).fetchall()
    assert [str(row["id"]) for row in covered] == [job_id]

    # And someone given that role can see the job through it.
    add_member(db, data["org"], "limited", f"esha-{data['slug']}@example.test", "Esha")
    db.execute(
        "update membership set access_role_id=%s where user_id="
        "(select id from app_user where email=%s)",
        (role.json()["id"], f"esha-{data['slug']}@example.test"),
    )
    switch_user(client, f"esha-{data['slug']}@example.test")
    seen = client.get("/api/jobs")
    assert seen.status_code == 200, seen.text
    assert [row["job_id"] for row in seen.json()] == [job_id]


def test_a_job_carries_the_departments_it_sits_under_on_the_careers_site(http):
    client, db, data = http
    login(client, data)
    engineering = starting_department(client, "Engineering")
    platform = add_department(client, "Platform", engineering["id"])
    db.execute(
        "update job set department_id=%s where id=%s", (platform["id"], data["job"])
    )

    # The careers filter reads this: it offers "Engineering" and means
    # Engineering and everything inside it, which it can only do if the job
    # says what it sits under (0148).
    [role] = client.get(f"/api/careers/{data['slug']}/jobs").json()["jobs"]
    assert role["department"] == "Platform"
    assert role["department_path"] == ["Engineering", "Platform"]

    # A job filed under nothing says so with an empty path rather than a name.
    db.execute("update job set department_id=null where id=%s", (data["job"],))
    [role] = client.get(f"/api/careers/{data['slug']}/jobs").json()["jobs"]
    assert role["department"] is None and role["department_path"] == []


def test_the_walks_stop_on_a_loop_the_triggers_could_not_prevent(http):
    client, db, data = http
    login(client, data)
    engineering = starting_department(client, "Engineering")
    platform = add_department(client, "Platform", engineering["id"])

    # The one way a loop could exist: the trigger switched off for a bulk load.
    # Neither walk may hang on it, because a report that stops is recoverable
    # and a query that never returns takes the worker with it.
    db.execute("alter table department disable trigger department_parent_is_a_tree")
    db.execute(
        "update department set parent_id=%s where id=%s",
        (platform["id"], engineering["id"]),
    )
    db.execute("alter table department enable trigger department_parent_is_a_tree")

    below = db.execute(
        "select id from department_and_below(%s) as id", (engineering["id"],)
    ).fetchall()
    assert {str(row["id"]) for row in below} == {engineering["id"], platform["id"]}
    path = db.execute(
        "select department_path(%s) as names", (platform["id"],)
    ).fetchone()["names"]
    assert set(path) == {"Engineering", "Platform"}


def test_a_name_differing_only_in_case_is_the_same_department(http):
    """The job form folds case when it names a department; Settings agrees, so
    "engineering" cannot sit beside "Engineering" in every picker."""
    client, db, data = http
    login(client, data)
    starting_department(client, "Engineering")

    refused = add_department(client, "  engineering ", expect=409)
    assert "“Engineering”" in refused.json()["detail"]
    assert add_department(client, "   ", expect=422)

    platform = add_department(client, "Platform")
    renamed = client.put(
        f"/api/settings/reference/department/{platform['id']}",
        json={"name": "ENGINEERING", "is_active": True},
    )
    assert renamed.status_code == 409, renamed.text
    # Changing only the case of its own name is fine.
    recased = client.put(
        f"/api/settings/reference/department/{platform['id']}",
        json={"name": " PLATFORM ", "is_active": True},
    )
    assert recased.status_code == 200, recased.text
    names = [row["name"] for row in client.get("/api/settings").json()["department"]]
    assert "PLATFORM" in names and "Platform" not in names

    # Locations and sources follow the same rule.
    url = "/api/settings/reference/location"
    pune = client.post(url, json={"name": "Pune", "is_active": True})
    assert pune.status_code == 201, pune.text
    again = client.post(url, json={"name": "pune", "is_active": True})
    assert again.status_code == 409 and "location" in again.json()["detail"]
