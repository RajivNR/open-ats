"""Hiring stages (migration 0083): the organization's pipelines and each job's own."""

from __future__ import annotations

import psycopg
import pytest
from test_http import add_member, apply, login
from test_http import http as http
from test_requisition_approvals import sign_in_as

FIVE = [
    {"name": "Applied", "kind": "applied"},
    {"name": "Phone screen", "kind": "screen"},
    {"name": "Take-home", "kind": "assessment"},
    {"name": "Panel", "kind": "interview"},
    {"name": "Hired", "kind": "hired"},
]


def job_stages(client, job):
    response = client.get(f"/api/jobs/{job}/stages")
    assert response.status_code == 200, response.text
    return response.json()


def drafts(stages):
    return [{"id": s["id"], "name": s["name"], "kind": s["kind"]} for s in stages]


def test_an_administrator_keeps_pipelines_and_new_jobs_start_from_them(http):
    client, db, data = http
    login(client, data)

    listed = client.get("/api/settings/pipelines").json()
    assert [p["name"] for p in listed] == ["Standard"] and listed[0]["is_default"]
    assert listed[0]["jobs"] == 1
    assert [s["kind"] for s in listed[0]["stages"]][-1] == "hired"

    made = client.post(
        "/api/settings/pipelines",
        json={"name": "Engineering", "description": "With a take-home", "stages": FIVE},
    )
    assert made.status_code == 201, made.text
    engineering = made.json()
    assert [s["name"] for s in engineering["stages"]] == [s["name"] for s in FIVE]
    assert not engineering["is_default"] and engineering["jobs"] == 0

    job = client.post(
        "/api/jobs",
        json={"reference": "ENG-9", "title": "Engineer", "pipeline_template_id": engineering["id"]},
    )
    assert job.status_code == 201, job.text
    assert job.json()["stages"] == [s["name"] for s in FIVE]

    # Changing the pipeline afterwards leaves that job's stages alone.
    renamed = drafts(engineering["stages"])
    renamed[1]["name"] = "Recruiter call"
    changed = client.put(
        f"/api/settings/pipelines/{engineering['id']}",
        json={"name": "Engineering", "stages": renamed},
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["stages"][1]["name"] == "Recruiter call"
    assert changed.json()["stages"][1]["id"] == engineering["stages"][1]["id"]
    assert [s["name"] for s in job_stages(client, job.json()["job_id"])["stages"]][
        1
    ] == "Phone screen"

    # The default can move, and the default cannot be deleted.
    defaulted = client.post(f"/api/settings/pipelines/{engineering['id']}/default")
    assert defaulted.status_code == 200, defaulted.text
    assert [(p["name"], p["is_default"]) for p in defaulted.json()] == [
        ("Engineering", True),
        ("Standard", False),
    ]
    refused = client.delete(f"/api/settings/pipelines/{engineering['id']}")
    assert refused.status_code == 422
    assert "default" in refused.json()["detail"]

    # Deleting one leaves its jobs' stages as they were.
    standard = defaulted.json()[1]["id"]
    assert client.delete(f"/api/settings/pipelines/{standard}").status_code == 204
    left = job_stages(client, data["job"])
    assert left["pipeline_name"] is None and len(left["stages"]) == 6

    assert (
        client.post(
            "/api/settings/pipelines", json={"name": "Engineering", "stages": FIVE}
        ).status_code
        == 409
    )


@pytest.mark.parametrize(
    ("stages", "says"),
    [
        (
            [{"name": "Applied", "kind": "applied"}, {"name": "Offer", "kind": "offer"}],
            "exactly one Hired",
        ),
        (
            [
                {"name": "Applied", "kind": "applied"},
                {"name": "Hired", "kind": "hired"},
                {"name": "Offer", "kind": "offer"},
            ],
            "comes last",
        ),
        (
            [
                {"name": "Screen", "kind": "screen"},
                {"name": "screen", "kind": "interview"},
                {"name": "Hired", "kind": "hired"},
            ],
            "Two stages are called",
        ),
        (
            [
                {"name": "Applied", "kind": "applied"},
                {"name": "Hired", "kind": "hired"},
                {"name": "Done", "kind": "hired"},
            ],
            "exactly one Hired",
        ),
    ],
)
def test_a_pipeline_that_could_not_hire_anyone_is_refused(http, stages, says):
    client, _, data = http
    login(client, data)
    response = client.post("/api/settings/pipelines", json={"name": "Odd", "stages": stages})
    assert response.status_code == 422
    assert says in response.json()["detail"]
    response = client.put(f"/api/jobs/{data['job']}/stages", json={"stages": stages})
    assert response.status_code == 422
    assert says in response.json()["detail"]


def test_the_database_holds_the_shape_whatever_writes_it(http):
    _, db, data = http
    with pytest.raises(psycopg.errors.CheckViolation, match="Hired stage comes last"):
        with db.transaction():
            db.execute(
                "update job_stage set position = 999 where job_id = %s and kind = 'review'",
                (data["job"],),
            )
    with pytest.raises(psycopg.errors.CheckViolation, match="exactly one Hired"):
        with db.transaction():
            db.execute("delete from job_stage where job_id = %s and kind = 'hired'", (data["job"],))
    with pytest.raises(psycopg.errors.CheckViolation):
        with db.transaction():
            db.execute(
                "update job_stage set is_terminal = true where job_id = %s and kind = 'offer'",
                (data["job"],),
            )


def test_only_administrators_write_pipelines(http):
    client, db, data = http
    email = f"recruiter-{data['slug']}@example.test"
    recruiter = add_member(db, data["org"], "recruiter", email, "Riley Recruiter")
    sign_in_as(client, email)
    assert client.get("/api/settings/pipelines").status_code == 200
    assert (
        client.post("/api/settings/pipelines", json={"name": "Mine", "stages": FIVE}).status_code
        == 403
    )

    # The rule is in the database too, not only in the API.
    with db.transaction():
        db.execute("set local role ats_app")
        db.execute("select set_config('ats.org_id', %s, true)", (str(data["org"]),))
        db.execute("select set_config('ats.user_id', %s, true)", (str(recruiter),))
        # Control: the recruiter can read the pipeline they cannot change.
        assert db.execute("select count(*) as n from pipeline_template").fetchone()["n"] == 1
        changed = db.execute("update pipeline_template set name = 'Mine'")
        assert changed.rowcount == 0
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with db.transaction():
                db.execute(
                    "insert into pipeline_template (org_id, name) values (%s, 'Mine')",
                    (data["org"],),
                )


def test_a_job_changes_its_own_stages_but_keeps_the_ones_people_have_been_in(http):
    client, db, data = http
    apply(client, data)
    login(client, data)

    now = job_stages(client, data["job"])
    assert now["can_edit"] and now["pipeline_name"] == "Standard"
    applied = now["stages"][0]
    assert (applied["name"], applied["current"], applied["ever"]) == ("Applied", 1, 1)
    assert all(s["ever"] == 0 for s in now["stages"][1:])

    # Rename, add a take-home after the screen, drop Review, and move Offer.
    by_kind = {s["kind"]: s for s in drafts(now["stages"])}
    wanted = [
        {**by_kind["applied"], "name": "New"},
        by_kind["screen"],
        {"name": "Take-home", "kind": "assessment"},
        by_kind["interview"],
        by_kind["offer"],
        by_kind["hired"],
    ]
    saved = client.put(f"/api/jobs/{data['job']}/stages", json={"stages": wanted})
    assert saved.status_code == 200, saved.text
    assert [s["name"] for s in saved.json()["stages"]] == [
        "New",
        "Screen",
        "Take-home",
        "Interview",
        "Offer",
        "Hired",
    ]
    assert saved.json()["stages"][0]["id"] == applied["id"]
    board = client.get(f"/api/jobs/{data['job']}/board").json()
    assert [c["stage_name"] for c in board["columns"]] == [
        "New",
        "Screen",
        "Take-home",
        "Interview",
        "Offer",
        "Hired",
    ]

    # The stage Ada is in stays, and stays an 'applied' stage.
    without = [s for s in drafts(saved.json()["stages"]) if s["id"] != applied["id"]]
    refused = client.put(f"/api/jobs/{data['job']}/stages", json={"stages": without})
    assert refused.status_code == 409
    assert "People have been in New" in refused.json()["detail"]
    rekinded = drafts(saved.json()["stages"])
    rekinded[0]["kind"] = "review"
    refused = client.put(f"/api/jobs/{data['job']}/stages", json={"stages": rekinded})
    assert refused.status_code == 409
    assert refused.json()["detail"] == "People have been in New, so its kind stays applied."

    # Whatever writes it, the database keeps a used stage's kind.
    with pytest.raises(psycopg.errors.CheckViolation, match="People have been in the New stage"):
        with db.transaction():
            db.execute("update job_stage set kind = 'review' where id = %s", (applied["id"],))

    # A copy of the job takes the stages as they are now.
    copy = client.post(f"/api/jobs/{data['job']}/duplicate", json={"reference": "TEST-2"})
    assert copy.status_code == 201, copy.text
    assert copy.json()["stages"] == ["New", "Screen", "Take-home", "Interview", "Offer", "Hired"]


def test_a_closed_job_and_a_stranger_cannot_change_stages(http):
    client, db, data = http
    email = f"interviewer-{data['slug']}@example.test"
    add_member(db, data["org"], "interviewer", email, "Ivy Interviewer")
    db.execute(
        "insert into job_team_member (org_id, job_id, user_id, role)"
        " select %s, %s, id, 'interviewer' from app_user where email = %s",
        (data["org"], data["job"], email),
    )
    sign_in_as(client, email)
    seen = job_stages(client, data["job"])
    assert not seen["can_edit"] and "manage" in seen["reason"]
    assert (
        client.put(
            f"/api/jobs/{data['job']}/stages", json={"stages": drafts(seen["stages"])}
        ).status_code
        == 403
    )

    sign_in_as(client, data["email"])
    db.execute("update job set status = 'closed' where id = %s", (data["job"],))
    closed = job_stages(client, data["job"])
    assert not closed["can_edit"] and "closed" in closed["reason"]
    assert (
        client.put(
            f"/api/jobs/{data['job']}/stages", json={"stages": drafts(closed["stages"])}
        ).status_code
        == 403
    )
