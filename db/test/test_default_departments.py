"""The departments a workspace starts with, and naming one on a new job (0147).

Nothing ever seeded departments, so a new organization's Department dropdown
was empty and the honest answer to "which department is this job in?" was "not
set" -- which switches off the hiring plan's breakdown, the careers site
filter, department-scoped job alerts and department-scoped access roles, all
without saying so. A workspace now starts with nine, and a requisition can
name a tenth without leaving the form.
"""

from __future__ import annotations

import uuid

from test_http import http as http
from test_http import login

STARTING = [
    "Design",
    "Engineering",
    "Finance",
    "HR",
    "IT",
    "Marketing",
    "Product",
    "Real Estate & Workplace",
    "Sales",
]


def departments(client) -> list[dict]:
    return client.get("/api/settings").json()["department"]


def new_job(client, data, **fields):
    body = {
        "title": "Staff Nurse",
        "reference": "N" + uuid.uuid4().hex[:6].upper(),
        "employment_type": "full_time",
        "openings": 1,
        **fields,
    }
    return client.post("/api/jobs", json=body)


def test_a_new_workspace_starts_with_the_common_departments(http):
    client, db, data = http
    login(client, data)
    rows = departments(client)
    assert sorted(row["name"] for row in rows) == STARTING
    # All at the top level, and all usable: a tree is offered, not imposed.
    assert all(row["parent_id"] is None for row in rows)
    assert all(row["is_active"] for row in rows)
    # Offered on the form that files a job, which is the point of seeding them.
    offered = {row["name"] for row in client.get("/api/job-options").json()["departments"]}
    assert offered == set(STARTING)


def test_an_organization_that_has_departments_is_left_alone(http):
    client, db, data = http
    org = db.execute(
        "insert into organization (name, slug) values ('Clinic', %s) returning id",
        ("clinic-" + uuid.uuid4().hex[:8],),
    ).fetchone()["id"]
    db.execute("insert into department (org_id, name) values (%s, 'Clinical')", (org,))

    # The function runs on every bootstrap, so this is the upgrade path: an
    # organization that answered the question keeps its answer, and one that
    # retired a department does not have it handed back.
    db.execute("select install_department_defaults(%s)", (org,))
    names = [
        row["name"]
        for row in db.execute(
            "select name from department where org_id = %s order by name", (org,)
        ).fetchall()
    ]
    assert names == ["Clinical"]


def test_the_seed_runs_once_and_is_safe_to_run_again(http):
    client, db, data = http
    db.execute("select install_department_defaults(%s)", (data["org"],))
    db.execute("select install_org_defaults(%s)", (data["org"],))
    count = db.execute(
        "select count(*) as n from department where org_id = %s", (data["org"],)
    ).fetchone()["n"]
    assert count == len(STARTING)


def test_a_new_job_can_name_a_department_the_workspace_does_not_have(http):
    client, db, data = http
    login(client, data)
    created = new_job(client, data, department_name="Clinical")
    assert created.status_code == 201, created.text

    named = [row for row in departments(client) if row["name"] == "Clinical"]
    assert len(named) == 1, "the name given on the form is now a department"
    assert named[0]["parent_id"] is None and named[0]["is_active"]
    assert created.json()["department"] == "Clinical"


def test_naming_a_department_that_exists_uses_it_rather_than_making_a_second(http):
    client, db, data = http
    login(client, data)
    # Differing only in case: the unique constraint on (org_id, name) would let
    # this through, and a workspace reporting on both "Engineering" and
    # "engineering" has a split nobody asked for.
    created = new_job(client, data, department_name="engineering")
    assert created.status_code == 201, created.text
    assert created.json()["department"] == "Engineering"
    assert [row["name"] for row in departments(client)].count("Engineering") == 1
    assert len(departments(client)) == len(STARTING)


def test_a_department_chosen_from_the_list_wins_over_a_name(http):
    client, db, data = http
    login(client, data)
    chosen = next(row for row in departments(client) if row["name"] == "Finance")
    created = new_job(client, data, department_id=chosen["id"], department_name="Clinical")
    assert created.status_code == 201, created.text
    assert created.json()["department"] == "Finance"
    assert all(row["name"] != "Clinical" for row in departments(client))


def test_a_refused_requisition_leaves_no_department_behind(http):
    client, db, data = http
    login(client, data)
    first = new_job(client, data, reference="DUP-1", department_name="Clinical")
    assert first.status_code == 201, first.text

    # The same reference twice: the database refuses the job, and the
    # department named alongside it goes with it rather than being left in the
    # workspace by a requisition that was never created.
    again = new_job(client, data, reference="DUP-1", department_name="Warehouse")
    assert again.status_code == 409, again.text
    assert all(row["name"] != "Warehouse" for row in departments(client))


def test_a_name_of_only_spaces_is_not_a_department(http):
    client, db, data = http
    login(client, data)
    refused = new_job(client, data, department_name="   ")
    assert refused.status_code == 422, refused.text
    assert len(departments(client)) == len(STARTING)
