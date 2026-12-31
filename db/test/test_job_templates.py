"""Job templates: save a job as one, start new jobs from it, keep it up to date (0092)."""

from __future__ import annotations

import uuid

from test_http import add_member, login
from test_http import http as http
from test_job_copies import furnish, stages
from test_requisition_approvals import sign_in_as


def save(client, job, name="Backend engineer", summary=None):
    response = client.post(
        f"/api/job-templates/from-job/{job}", json={"name": name, "summary": summary}
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_a_template_keeps_the_set_up_and_a_new_job_starts_from_it(http):
    client, db, data = http
    made = furnish(client, db, data)
    db.execute("update job set salary_min = 50000, salary_max = 70000, salary_currency = 'GBP',"
               " salary_interval = 'year' where id = %s", (data["job"],))

    template = save(client, data["job"], summary="  The role we hire every quarter ")
    assert template["name"] == "Backend engineer"
    assert template["summary"] == "The role we hire every quarter"
    assert template["title"] == "Engineer" and template["source_job_id"] == str(data["job"])
    # Only the questions the job still asks are saved, and the team less its approvers.
    assert template["question_count"] == 2 and template["team_size"] == 2
    assert template["stage_count"] == len(stages(db, data["job"]))
    assert template["salary_min"] == 50000 and template["salary_currency"] == "GBP"
    assert template["posting_body_md"] == "Build things" and template["used"] == 0
    by_name = {s["name"]: s for s in template["stages"]}
    assert by_name[made["screen"]["name"]]["scorecards"] == 2
    assert by_name[made["interview"]["name"]]["interview_kits"] == 2
    assert template["hiring_manager_name"] == "Lee Left"

    started = client.post(
        f"/api/job-templates/{template['id']}/jobs",
        json={"reference": "BE-7", "target_filled_by": "2031-03-31"},
    )
    assert started.status_code == 201, started.text
    job = started.json()
    assert job["reference"] == "BE-7" and job["title"] == "Engineer"
    assert job["status"] == "draft" and not job["is_published"]
    assert job["target_filled_by"] == "2031-03-31"
    assert job["from_template"] == {"id": template["id"], "name": "Backend engineer"}
    assert job["salary_min"] == 50000 and job["salary_interval"] == "year"
    assert job["locations"] == [{"city": "London", "region": None, "country_code": "GB"}]
    assert job["stages"] == [s["name"] for s in stages(db, data["job"])]
    assert job["posting_body_md"] == "Build things"

    new = job["job_id"]
    by_kind = {s["kind"]: s["id"] for s in stages(db, new)}
    # What has gone since (a retired scorecard or kit, a person who left) is left out.
    assert [
        (r["job_stage_id"], r["template_id"])
        for r in db.execute(
            "select job_stage_id, template_id from job_stage_scorecard sc"
            " join job_stage s on s.id = sc.job_stage_id where s.job_id = %s",
            (new,),
        ).fetchall()
    ] == [(by_kind[made["screen"]["kind"]], made["template"])]
    assert [
        (r["job_stage_id"], r["set_id"])
        for r in db.execute(
            "select job_stage_id, set_id from job_stage_question_set q"
            " join job_stage s on s.id = q.job_stage_id where s.job_id = %s",
            (new,),
        ).fetchall()
    ] == [(by_kind[made["interview"]["kind"]], made["kit"])]
    assert [
        (q["position"], q["prompt"], q["is_required"])
        for q in db.execute(
            "select position, prompt, is_required from job_question where job_id=%s"
            " order by position",
            (new,),
        ).fetchall()
    ] == [(0, "Can you work in the UK?", True), (1, "Years with Python?", False)]
    assert [
        (m["user_id"], m["role"])
        for m in db.execute(
            "select user_id, role::text as role from job_team_member where job_id=%s", (new,)
        ).fetchall()
    ] == [(made["stayed"], "recruiter")]
    row = db.execute(
        "select hiring_manager_id, created_by, template_id from job where id=%s", (new,)
    ).fetchone()
    assert row["hiring_manager_id"] is None and row["created_by"] == data["user"]
    assert str(row["template_id"]) == template["id"]
    [posting] = db.execute(
        "select title, body_md, status::text as status from job_posting where job_id=%s", (new,)
    ).fetchall()
    assert (posting["title"], posting["body_md"], posting["status"]) == (
        "Engineer", "Build things", "draft"
    )

    # A title of its own, and a reference already taken.
    named = client.post(
        f"/api/job-templates/{template['id']}/jobs", json={"reference": "BE-8", "title": "Lead"}
    )
    assert named.json()["title"] == "Lead"
    taken = client.post(f"/api/job-templates/{template['id']}/jobs", json={"reference": "BE-8"})
    assert taken.status_code == 409 and taken.json()["detail"]["code"] == "reference_taken"
    [listed] = client.get("/api/job-templates").json()
    assert listed["used"] == 2 and listed["department"] is None


def test_a_template_is_edited_brought_up_to_date_and_deleted(http):
    client, db, data = http
    login(client, data)
    template = save(client, data["job"])
    assert client.post(
        f"/api/job-templates/from-job/{data['job']}", json={"name": " backend ENGINEER "}
    ).status_code == 409

    edit = {"name": "Backend engineer (EU)", "title": "Backend Engineer", "openings": 3,
            "is_remote": True, "description_md": "What you will do",
            "salary_min": 60000, "salary_max": 80000, "salary_currency": "eur",
            "salary_interval": "year"}
    edited = client.put(f"/api/job-templates/{template['id']}", json=edit)
    assert edited.status_code == 200, edited.text
    body = edited.json()
    assert body["name"] == "Backend engineer (EU)" and body["openings"] == 3
    assert body["is_remote"] and body["salary_currency"] == "EUR"
    unpaid = client.put(f"/api/job-templates/{template['id']}",
                        json={**edit, "salary_currency": None})
    assert unpaid.status_code == 422 and unpaid.json()["detail"]["code"] == "salary_invalid"

    # Saving the job over it again brings the template up to date with the job.
    manager = add_member(db, data["org"], "hiring_manager", f"hm-{data['slug']}@example.test",
                         "Hana Manager")
    db.execute("update job set title = 'Platform Engineer', hiring_manager_id = %s where id = %s",
               (manager, data["job"]))
    resaved = client.put(f"/api/job-templates/from-job/{data['job']}/{template['id']}")
    assert resaved.status_code == 200, resaved.text
    assert resaved.json()["title"] == "Platform Engineer"
    assert resaved.json()["name"] == "Backend engineer (EU)"
    assert resaved.json()["hiring_manager_name"] == "Hana Manager"
    started = client.post(f"/api/job-templates/{template['id']}/jobs", json={"reference": "P-1"})
    new = started.json()["job_id"]
    assert db.execute("select hiring_manager_id from job where id=%s", (new,)).fetchone()[
        "hiring_manager_id"
    ] == manager

    # Deleting it leaves the jobs started from it as they are.
    assert client.delete(f"/api/job-templates/{template['id']}").status_code == 204
    left = client.get(f"/api/jobs/{new}").json()
    assert left["title"] == "Platform Engineer" and left["from_template"] is None
    assert client.get(f"/api/job-templates/{template['id']}").status_code == 404
    assert client.get("/api/job-templates").json() == []
    missing = client.post(f"/api/job-templates/{uuid.uuid4()}/jobs", json={"reference": "X"})
    assert missing.status_code == 404


def test_templates_are_kept_by_those_who_create_jobs(http):
    client, db, data = http
    login(client, data)
    template = save(client, data["job"])

    # A recruiter keeps templates, but saves only jobs they can see.
    email = f"recruiter-{data['slug']}@example.test"
    add_member(db, data["org"], "recruiter", email)
    sign_in_as(client, email)
    assert [t["id"] for t in client.get("/api/job-templates").json()] == [template["id"]]
    unseen = client.post(f"/api/job-templates/from-job/{data['job']}", json={"name": "Mine"})
    assert unseen.status_code == 404
    started = client.post(f"/api/job-templates/{template['id']}/jobs", json={"reference": "R-1"})
    assert started.status_code == 201, started.text
    assert started.json()["from_template"]["name"] == "Backend engineer"

    # Nobody else sees them, nor which template a job came from.
    for role in ("hiring_manager", "interviewer"):
        other = f"{role}-{data['slug']}@example.test"
        member = add_member(db, data["org"], role, other)
        db.execute(
            "insert into job_team_member (org_id, job_id, user_id, role) values (%s,%s,%s,%s)",
            (data["org"], started.json()["job_id"], member, role),
        )
        sign_in_as(client, other)
        assert client.get("/api/job-templates").status_code == 403
        assert client.get(f"/api/job-templates/{template['id']}").status_code == 403
        assert client.delete(f"/api/job-templates/{template['id']}").status_code == 403
        seen = client.get(f"/api/jobs/{started.json()['job_id']}")
        assert seen.status_code == 200 and seen.json()["from_template"] is None
