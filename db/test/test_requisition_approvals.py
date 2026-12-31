"""Requisition approvals: the rule, ordered approvers, and a job that cannot open early."""

from __future__ import annotations

from test_http import PASSWORD, add_member, login
from test_http import http as http


def sign_in_as(client, email):
    client.post("/api/auth/logout")
    client.cookies.clear()
    response = client.post("/api/auth/login", json={"email": email, "password": PASSWORD})
    assert response.status_code == 200, response.text


def draft_job(client, reference="REQ-1", **extra):
    response = client.post(
        "/api/jobs",
        json={
            "reference": reference,
            "title": "Platform Engineer",
            "openings": 2,
            "salary_min": 70000,
            "salary_max": 90000,
            "salary_currency": "GBP",
            "salary_interval": "year",
            **extra,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["job_id"]


def team(db, data):
    """Three members, with addresses unique to this test's organization."""
    people = {}
    for key, role, name in (
        ("finance", "limited", "Fran Finance"),
        ("director", "hiring_manager", "Dee Director"),
        ("recruiter", "recruiter", "Riley Recruiter"),
    ):
        email = f"{key}-{data['slug']}@example.test"
        people[key] = str(add_member(db, data["org"], role, email, name))
        people[f"{key}_email"] = email
    return people


def require(client, approvers, on=True):
    response = client.put(
        "/api/settings/requisition-approvals",
        json={"require_approval": on, "approver_ids": approvers},
    )
    assert response.status_code == 200, response.text
    return response.json()


def audit(db, job):
    rows = db.execute(
        "select action from audit_log where entity_id=%s and action like 'requisition%%'"
        " order by occurred_at",
        (job,),
    ).fetchall()
    return [r["action"] for r in rows]


def test_only_administrators_set_the_rule_and_it_needs_an_approver(http):
    client, db, data = http
    people = team(db, data)
    login(client, data)
    empty = client.put(
        "/api/settings/requisition-approvals", json={"require_approval": True, "approver_ids": []}
    )
    assert empty.status_code == 422
    duplicate = client.put(
        "/api/settings/requisition-approvals",
        json={"require_approval": True, "approver_ids": [people["finance"], people["finance"]]},
    )
    assert duplicate.status_code == 422
    policy = require(client, [people["director"], people["finance"]])
    assert [p["full_name"] for p in policy["approvers"]] == ["Dee Director", "Fran Finance"]

    sign_in_as(client, people["recruiter_email"])
    assert client.get("/api/settings/requisition-approvals").json()["require_approval"] is True
    refused = client.put(
        "/api/settings/requisition-approvals", json={"require_approval": False, "approver_ids": []}
    )
    assert refused.status_code == 403


def test_a_job_that_needs_approval_cannot_open_until_every_approver_agrees(http):
    client, db, data = http
    people = team(db, data)
    login(client, data)
    require(client, [people["director"], people["finance"]])

    sign_in_as(client, people["recruiter_email"])
    job = draft_job(client)
    early = client.patch(f"/api/jobs/{job}", json={"status": "open"})
    assert early.status_code == 409
    assert "needs approval" in early.json()["detail"]
    sneaky = client.patch(f"/api/jobs/{job}", json={"status": "pending_approval"})
    assert sneaky.status_code == 409

    state = client.get(f"/api/jobs/{job}/approval").json()
    assert state["can_submit"] and not state["approved"]
    self_approval = client.post(
        f"/api/jobs/{job}/approval/submit",
        json={"approver_ids": [people["recruiter"], people["finance"]]},
    )
    assert self_approval.status_code == 422

    submitted = client.post(
        f"/api/jobs/{job}/approval/submit",
        json={"approver_ids": [people["director"], people["finance"]], "note": "Backfill for Sam"},
    )
    assert submitted.status_code == 200, submitted.text
    current = submitted.json()["rounds"][0]
    assert current["outcome"] == "pending" and current["note"] == "Backfill for Sam"
    assert current["snapshot"]["salary_max"] == 90000 and current["snapshot"]["openings"] == 2
    assert [s["is_current"] for s in current["steps"]] == [True, False]
    assert client.get(f"/api/jobs/{job}").json()["status"] == "pending_approval"

    # What approvers are reviewing cannot change under them.
    raise_pay = client.patch(f"/api/jobs/{job}", json={"salary_max": 120000})
    assert raise_pay.status_code == 409
    assert client.patch(f"/api/jobs/{job}", json={"status": "closed"}).status_code == 409
    assert (
        client.post(f"/api/jobs/{job}/approval/decision", json={"approve": True}).status_code == 403
    )

    # Finance cannot jump the queue.
    sign_in_as(client, people["finance_email"])
    assert client.get("/api/approvals/requisitions").json() == []
    assert (
        client.post(f"/api/jobs/{job}/approval/decision", json={"approve": True}).status_code == 403
    )

    sign_in_as(client, people["director_email"])
    waiting = client.get("/api/approvals/requisitions").json()
    assert [(w["title"], w["position"], w["steps"]) for w in waiting] == [
        ("Platform Engineer", 0, 2)
    ]
    first = client.post(f"/api/jobs/{job}/approval/decision", json={"approve": True})
    assert first.status_code == 200 and not first.json()["can_decide"]
    assert client.get(f"/api/jobs/{job}").json()["status"] == "pending_approval"

    sign_in_as(client, people["finance_email"])
    assert len(client.get("/api/approvals/requisitions").json()) == 1
    # Approvers who otherwise have no part in the job can see what they approve.
    assert client.get(f"/api/jobs/{job}").status_code == 200
    final = client.post(
        f"/api/jobs/{job}/approval/decision", json={"approve": True, "note": "In budget"}
    )
    assert final.status_code == 200
    assert final.json()["approved"] and final.json()["rounds"][0]["outcome"] == "approved"
    opened = client.get(f"/api/jobs/{job}").json()
    assert opened["status"] == "open" and opened["opened_at"] is not None
    assert audit(db, job) == [
        "requisition_submitted",
        "requisition_step_approved",
        "requisition_approved",
    ]

    # Approved once, it can go on hold and come back without another round.
    sign_in_as(client, people["recruiter_email"])
    assert client.patch(f"/api/jobs/{job}", json={"status": "on_hold"}).status_code == 200
    assert client.patch(f"/api/jobs/{job}", json={"status": "open"}).status_code == 200


def test_a_rejection_returns_the_job_to_draft_with_a_reason(http):
    client, db, data = http
    people = team(db, data)
    login(client, data)
    require(client, [people["director"]])
    sign_in_as(client, people["recruiter_email"])
    job = draft_job(client)
    client.post(
        f"/api/jobs/{job}/approval/submit",
        json={"approver_ids": [people["director"], people["finance"]]},
    )

    sign_in_as(client, people["director_email"])
    silent = client.post(f"/api/jobs/{job}/approval/decision", json={"approve": False})
    assert silent.status_code == 422
    rejected = client.post(
        f"/api/jobs/{job}/approval/decision",
        json={"approve": False, "note": "One opening, not two"},
    )
    assert rejected.status_code == 200
    round_ = rejected.json()["rounds"][0]
    assert round_["outcome"] == "rejected"
    assert [(s["status"], s["note"]) for s in round_["steps"]] == [
        ("rejected", "One opening, not two"),
        ("skipped", None),
    ]
    assert client.get(f"/api/jobs/{job}").json()["status"] == "draft"

    sign_in_as(client, people["recruiter_email"])
    assert client.patch(f"/api/jobs/{job}", json={"openings": 1}).status_code == 200
    again = client.post(
        f"/api/jobs/{job}/approval/submit", json={"approver_ids": [people["director"]]}
    )
    assert [r["round"] for r in again.json()["rounds"]] == [2, 1]
    assert again.json()["rounds"][0]["snapshot"]["openings"] == 1


def test_withdrawing_takes_it_back_to_draft_and_only_managers_may(http):
    client, db, data = http
    people = team(db, data)
    login(client, data)
    job = draft_job(client, "REQ-2")
    client.post(f"/api/jobs/{job}/approval/submit", json={"approver_ids": [people["finance"]]})

    sign_in_as(client, people["finance_email"])
    assert client.post(f"/api/jobs/{job}/approval/withdraw", json={}).status_code == 403

    login_again = client.post("/api/auth/logout")
    assert login_again.status_code == 204
    login(client, data)
    withdrawn = client.post(f"/api/jobs/{job}/approval/withdraw", json={"note": "Changing the pay"})
    assert withdrawn.status_code == 200
    assert withdrawn.json()["rounds"][0]["outcome"] == "withdrawn"
    assert client.get(f"/api/jobs/{job}").json()["status"] == "draft"
    assert client.post(f"/api/jobs/{job}/approval/withdraw", json={}).status_code == 404
    # Without an organization rule, a draft still opens directly.
    assert client.patch(f"/api/jobs/{job}", json={"status": "open"}).status_code == 200
    assert audit(db, job) == ["requisition_submitted", "requisition_withdrawn"]


def test_approvers_must_be_active_members_of_the_organization(http):
    client, db, data = http
    people = team(db, data)
    login(client, data)
    job = draft_job(client, "REQ-3")
    db.execute("update membership set is_active=false where user_id=%s", (people["finance"],))
    refused = client.post(
        f"/api/jobs/{job}/approval/submit", json={"approver_ids": [people["finance"]]}
    )
    assert refused.status_code == 422
    assert "active member" in refused.json()["detail"]
