"""People already known who may fit a job, by a rule anyone can read (0093 round)."""

from __future__ import annotations

from test_http import add_member, login
from test_http import http as http
from test_outreach import sourced
from test_requisition_approvals import sign_in_as


def skilled(db, data, candidate, *names):
    for name in names:
        skill = db.execute(
            "insert into skill (org_id, name) values (%s, %s)"
            " on conflict do nothing returning id",
            (data["org"], name),
        ).fetchone() or db.execute(
            "select id from skill where org_id = %s and name = %s", (data["org"], name)
        ).fetchone()
        db.execute(
            "insert into candidate_skill (org_id, candidate_id, skill_id, source)"
            " values (%s, %s, %s, 'recruiter')",
            (data["org"], candidate, skill["id"]),
        )


def test_people_who_fit_are_ranked_with_their_reasons(http):
    client, db, data = http
    job = data["job"]
    db.execute(
        "update job set title = 'Senior Backend Engineer',"
        " requirements_md = 'Python, Kubernetes and C++ in production.' where id = %s",
        (job,),
    )
    # Ana: skills and title, and came close for another job.
    ana = sourced(db, data, "Ana", "ana@example.test")
    db.execute(
        "update candidate set current_title = 'Backend Developer', current_company = 'Stripe'"
        " where id = %s",
        (ana,),
    )
    skilled(db, data, ana, "Python", "Kubernetes", "Go")
    other = db.execute(
        "insert into job (org_id, reference, title, status, created_by)"
        " values (%s, 'OLD-1', 'Platform Engineer', 'open', %s) returning id",
        (data["org"], data["user"]),
    ).fetchone()["id"]
    login(client, data)
    applied = client.post(f"/api/candidates/{ana}/applications", json={"job_id": str(other)})
    assert applied.status_code == 201, applied.text
    application = applied.json()["application_id"]
    interview = db.execute(
        "select id from job_stage where job_id = %s and kind = 'interview' limit 1", (other,)
    ).fetchone()["id"]
    assert client.post(f"/api/applications/{application}/advance",
                       json={"to_stage_id": str(interview)}).status_code == 200
    reason = db.execute(
        "select id from reason_code where org_id=%s and code='skills_gap'", (data["org"],)
    ).fetchone()["id"]
    assert client.post(f"/api/applications/{application}/reject",
                       json={"reason_code_id": str(reason)}).status_code == 200

    # Ben: one skill, kept on file. Cy: only lives nearby. Di: already in this job.
    ben = sourced(db, data, "Ben", "ben@example.test")
    skilled(db, data, ben, "C++")
    client.post(f"/api/candidates/{ben}/consent",
                json={"purpose": "talent_pool", "granted": True, "note": "Asked"})
    cy = sourced(db, data, "Cy", "cy@example.test")
    skilled(db, data, cy, "Excel", "C")
    # Eve shares only the generic "engineer": not a reason to call her.
    eve = sourced(db, data, "Eve", "eve@example.test")
    db.execute("update candidate set current_title = 'Data Engineer' where id = %s", (eve,))
    di = sourced(db, data, "Di", "di@example.test")
    skilled(db, data, di, "Python")
    assert client.post(f"/api/candidates/{di}/applications",
                       json={"job_id": str(job)}).status_code == 201

    found = client.get(f"/api/jobs/{job}/rediscover")
    assert found.status_code == 200, found.text
    body = found.json()
    assert body["job_title"] == "Senior Backend Engineer"
    assert body["looked_for"]["skills"] == ["c++", "kubernetes", "python"]
    assert body["looked_for"]["title_words"] == ["backend", "engineer"]
    people = body["people"]
    assert [p["candidate_id"] for p in people] == [ana, ben]
    first = people[0]
    # 2 skills (6) + 1 title word (4) + reached interviews (3).
    assert first["score"] == 13 and first["skills"] == ["kubernetes", "python"]
    assert first["reasons"] == [
        "Skills the job asks for: kubernetes, python",
        "A similar title: Backend Developer at Stripe",
        "Reached interviews for Platform Engineer",
    ]
    assert first["headline"] == "Backend Developer at Stripe"
    assert people[1]["kept_on_file"] and people[1]["score"] == 4

    # For those who manage the job.
    email = f"interviewer-{data['slug']}@example.test"
    member = add_member(db, data["org"], "interviewer", email)
    db.execute(
        "insert into job_team_member (org_id, job_id, user_id, role)"
        " values (%s, %s, %s, 'interviewer')",
        (data["org"], job, member),
    )
    sign_in_as(client, email)
    assert client.get(f"/api/jobs/{job}/rediscover").status_code == 403
