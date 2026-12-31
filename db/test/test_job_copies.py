"""Duplicating a job: what the copy takes, what it leaves behind, and who may make one."""

from __future__ import annotations

import uuid

from test_http import add_member, apply, login
from test_http import http as http
from test_requisition_approvals import draft_job, require, sign_in_as, team


def stages(db, job):
    return db.execute(
        "select id, name, kind::text as kind from job_stage where job_id=%s order by position",
        (job,),
    ).fetchall()


def furnish(client, db, data):
    """Give the test job one of everything a copy takes, and things it must not."""
    org, job = data["org"], data["job"]
    screen, interview = stages(db, job)[2:4]
    live, retired = (
        db.execute(
            "insert into scorecard_template (org_id, name, is_active) values (%s,%s,%s)"
            " returning id",
            (org, name, active),
        ).fetchone()["id"]
        for name, active in (("Systems", True), ("Old scorecard", False))
    )
    db.execute(
        "insert into job_stage_scorecard (org_id, job_stage_id, template_id)"
        " values (%s,%s,%s), (%s,%s,%s)",
        (org, screen["id"], live, org, screen["id"], retired),
    )
    kit, old_kit = (
        db.execute(
            "insert into interview_question_set (org_id, name, is_active) values (%s,%s,%s)"
            " returning id",
            (org, name, active),
        ).fetchone()["id"]
        for name, active in (("Design kit", True), ("Old kit", False))
    )
    db.execute(
        "insert into job_stage_question_set (org_id, job_stage_id, set_id)"
        " values (%s,%s,%s), (%s,%s,%s)",
        (org, interview["id"], kit, org, interview["id"], old_kit),
    )
    db.execute(
        "insert into job_question (org_id, job_id, position, prompt, kind, is_required, retired_at)"
        " values (%s,%s,0,'Why did you leave?','long_text',false, now()),"
        "        (%s,%s,1,'Can you work in the UK?','yes_no',true, null),"
        "        (%s,%s,2,'Years with Python?','number',false, null)",
        (org, job, org, job, org, job),
    )
    stayed = add_member(db, org, "recruiter", f"stayed-{data['slug']}@example.test", "Sam Stayed")
    left = add_member(db, org, "interviewer", f"left-{data['slug']}@example.test", "Lee Left")
    db.execute("update membership set is_active=false where user_id=%s", (left,))
    approver = add_member(
        db, org, "limited", f"approver-{data['slug']}@example.test", "Al Approver"
    )
    db.execute(
        "insert into job_team_member (org_id, job_id, user_id, role)"
        " values (%s,%s,%s,'recruiter'), (%s,%s,%s,'interviewer'), (%s,%s,%s,'approver')",
        (org, job, stayed, org, job, left, org, job, approver),
    )
    db.execute("update job set hiring_manager_id=%s where id=%s", (left, job))
    login(client, data)
    placed = client.patch(
        f"/api/jobs/{job}", json={"locations": [{"city": "London", "country_code": "GB"}]}
    )
    assert placed.status_code == 200, placed.text
    return {"screen": screen, "interview": interview, "template": live, "kit": kit,
            "stayed": stayed}


def test_a_copy_takes_the_set_up_and_leaves_the_people(http):
    client, db, data = http
    apply(client, data)
    made = furnish(client, db, data)

    response = client.post(
        f"/api/jobs/{data['job']}/duplicate",
        json={"reference": "TEST-2", "title": "Senior Engineer"},
    )
    assert response.status_code == 201, response.text
    copy = response.json()
    assert copy["reference"] == "TEST-2" and copy["title"] == "Senior Engineer"
    assert copy["status"] == "draft" and not copy["is_published"]
    assert copy["active_applications"] == 0 and copy["can_manage"]
    assert copy["copied_from"] == {
        "job_id": str(data["job"]), "reference": "TEST", "title": "Engineer"
    }
    assert copy["locations"] == [{"city": "London", "region": None, "country_code": "GB"}]
    assert copy["stages"] == [s["name"] for s in stages(db, data["job"])]
    assert copy["posting_body_md"] == "Build things"

    job = copy["job_id"]
    copied = {s["kind"]: s["id"] for s in stages(db, job)}
    scorecards = db.execute(
        "select job_stage_id, template_id from job_stage_scorecard sc"
        " join job_stage s on s.id = sc.job_stage_id where s.job_id = %s",
        (job,),
    ).fetchall()
    assert [(r["job_stage_id"], r["template_id"]) for r in scorecards] == [
        (copied[made["screen"]["kind"]], made["template"])
    ]
    kits = db.execute(
        "select job_stage_id, set_id from job_stage_question_set q"
        " join job_stage s on s.id = q.job_stage_id where s.job_id = %s",
        (job,),
    ).fetchall()
    assert [(r["job_stage_id"], r["set_id"]) for r in kits] == [
        (copied[made["interview"]["kind"]], made["kit"])
    ]
    questions = db.execute(
        "select position, prompt, is_required from job_question where job_id=%s order by position",
        (job,),
    ).fetchall()
    assert [(q["position"], q["prompt"], q["is_required"]) for q in questions] == [
        (0, "Can you work in the UK?", True),
        (1, "Years with Python?", False),
    ]
    members = db.execute(
        "select user_id, role::text as role from job_team_member where job_id=%s", (job,)
    ).fetchall()
    assert [(m["user_id"], m["role"]) for m in members] == [(made["stayed"], "recruiter")]
    row = db.execute(
        "select hiring_manager_id, created_by, copied_from_job_id from job where id=%s", (job,)
    ).fetchone()
    assert row["hiring_manager_id"] is None and row["created_by"] == data["user"]
    assert row["copied_from_job_id"] == data["job"]
    postings = db.execute(
        "select title, body_md, status::text as status, published_at from job_posting"
        " where job_id=%s",
        (job,),
    ).fetchall()
    assert [(p["title"], p["body_md"], p["status"], p["published_at"]) for p in postings] == [
        ("Senior Engineer", "Build things", "draft", None)
    ]
    assert db.execute(
        "select count(*) as n from application where job_id=%s", (job,)
    ).fetchone()["n"] == 0

    # Copying from the copy is fine; reusing a reference is not.
    taken = client.post(f"/api/jobs/{job}/duplicate", json={"reference": "TEST-2"})
    assert taken.status_code == 409 and taken.json()["detail"]["code"] == "reference_taken"
    again = client.post(f"/api/jobs/{job}/duplicate", json={"reference": "TEST-3"})
    assert again.status_code == 201 and again.json()["title"] == "Senior Engineer"
    missing = client.post(f"/api/jobs/{uuid.uuid4()}/duplicate", json={"reference": "TEST-4"})
    assert missing.status_code == 404

    # Deleting the original forgets the pointer and nothing else.
    db.execute("delete from job where id=%s", (job,))
    left = client.get(f"/api/jobs/{again.json()['job_id']}").json()
    assert left["copied_from"] is None and left["title"] == "Senior Engineer"


def test_a_copy_starts_from_the_chain_that_approved_its_original(http):
    client, db, data = http
    people = team(db, data)
    login(client, data)
    require(client, [people["director"]])

    # Never approved: the organization's chain, as for any new job.
    fresh = client.post(f"/api/jobs/{data['job']}/duplicate", json={"reference": "COPY-0"})
    plain = client.get(f"/api/jobs/{fresh.json()['job_id']}/approval").json()
    assert [p["user_id"] for p in plain["default_approvers"]] == [people["director"]]

    sign_in_as(client, people["recruiter_email"])
    original = draft_job(client)
    submitted = client.post(
        f"/api/jobs/{original}/approval/submit",
        json={"approver_ids": [people["finance"], people["director"]]},
    )
    assert submitted.status_code == 200, submitted.text
    for who in ("finance_email", "director_email"):
        sign_in_as(client, people[who])
        decided = client.post(f"/api/jobs/{original}/approval/decision", json={"approve": True})
        assert decided.status_code == 200, decided.text
    db.execute("update membership set is_active=false where user_id=%s", (people["director"],))

    sign_in_as(client, people["recruiter_email"])
    copy = client.post(f"/api/jobs/{original}/duplicate", json={"reference": "REQ-2"})
    assert copy.status_code == 201, copy.text
    assert copy.json()["status"] == "draft"
    approval = client.get(f"/api/jobs/{copy.json()['job_id']}/approval").json()
    assert approval["require_approval"] and not approval["approved"]
    assert approval["rounds"] == [] and approval["can_submit"]
    # The original's approvers, in order, less the one who has left.
    assert [p["user_id"] for p in approval["default_approvers"]] == [people["finance"]]
    opening = client.patch(f"/api/jobs/{copy.json()['job_id']}", json={"status": "open"})
    assert opening.status_code == 409


def test_copying_needs_sight_of_the_job_and_a_role_that_creates_jobs(http):
    client, db, data = http
    org, job = data["org"], data["job"]
    outsider = f"outsider-{data['slug']}@example.test"
    insider = f"insider-{data['slug']}@example.test"
    add_member(db, org, "recruiter", outsider)
    on_team = add_member(db, org, "recruiter", insider)
    db.execute(
        "insert into job_team_member (org_id, job_id, user_id, role) values (%s,%s,%s,'recruiter')",
        (org, job, on_team),
    )
    for role in ("interviewer", "hiring_manager"):
        email = f"{role}-{data['slug']}@example.test"
        member = add_member(db, org, role, email)
        db.execute(
            "insert into job_team_member (org_id, job_id, user_id, role) values (%s,%s,%s,%s)",
            (org, job, member, "interviewer" if role == "interviewer" else "hiring_manager"),
        )
        sign_in_as(client, email)
        refused = client.post(f"/api/jobs/{job}/duplicate", json={"reference": f"X-{role}"})
        assert refused.status_code == 403

    sign_in_as(client, outsider)
    unseen = client.post(f"/api/jobs/{job}/duplicate", json={"reference": "X-1"})
    assert unseen.status_code == 404

    sign_in_as(client, insider)
    made = client.post(f"/api/jobs/{job}/duplicate", json={"reference": "X-2"})
    assert made.status_code == 201, made.text
    assert made.json()["can_manage"] and made.json()["copied_from"]["reference"] == "TEST"
