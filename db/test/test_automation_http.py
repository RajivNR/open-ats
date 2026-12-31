"""Automation rules and follow-ups over HTTP, with committed transactions."""

from __future__ import annotations

from test_http import PASSWORD, add_member, apply, login
from test_http import http as http


def template(client, subject, body="Hello {{candidate_first_name}}"):
    response = client.post(
        "/api/settings/email-templates",
        json={
            "name": subject,
            "subject": subject,
            "body_md": body,
            "kind": "acknowledgement",
            "is_active": True,
        },
    )
    assert response.status_code in (200, 201), response.text
    return response.json()["id"]


def test_a_rule_is_validated_activated_by_its_signer_and_fixed_while_active(http):
    client, db, data = http
    login(client, data)
    bad = template(client, "Your {{recruiter_phone}}")
    base = {"name": "Acknowledge", "trigger": "application_received", "action": "email_candidate"}

    for invalid in (
        {**base, "template_id": None},
        {**base, "template_id": bad, "idle_days": 3},
        {**base, "trigger": "feedback_overdue", "overdue_hours": 24, "template_id": bad},
        {
            "name": "Task",
            "trigger": "stage_entered",
            "action": "follow_up_task",
            "assignee": "interviewer",
            "task_title": "Call",
        },
        {
            "name": "Task",
            "trigger": "stage_entered",
            "action": "follow_up_task",
            "assignee": "job_owner",
            "task_title": "Call {{candidate_phone}}",
        },
    ):
        assert client.post("/api/automation/rules", json=invalid).status_code == 422, invalid

    created = client.post("/api/automation/rules", json={**base, "template_id": bad})
    assert created.status_code == 201, created.text
    rule = created.json()
    assert rule["is_active"] is False
    assert (
        client.post("/api/automation/rules", json={**base, "template_id": bad}).status_code == 409
    )

    actions = f"/api/automation/rules/{rule['id']}/actions"
    refused = client.post(actions, json={"action": "activate"})
    assert refused.status_code == 409 and "{{recruiter_phone}}" in refused.json()["detail"]

    good = template(client, "Thanks {{candidate_first_name}}")
    edit = client.put(f"/api/automation/rules/{rule['id']}", json={**base, "template_id": good})
    assert edit.status_code == 200
    active = client.post(actions, json={"action": "activate"}).json()
    assert active["is_active"] and active["activated_by_name"] == "Owner"
    changed = {**base, "template_id": good, "delay_minutes": 60}
    assert client.put(f"/api/automation/rules/{rule['id']}", json=changed).status_code == 409
    assert client.post(actions, json={"action": "deactivate"}).json()["is_active"] is False
    assert client.put(f"/api/automation/rules/{rule['id']}", json=changed).status_code == 200


def test_an_acknowledgement_is_queued_for_an_application_after_activation(http):
    client, db, data = http
    login(client, data)
    tpl = template(client, "Thanks for applying to {{job_title}}", "Hi {{candidate_first_name}}")
    rule = client.post(
        "/api/automation/rules",
        json={
            "name": "Ack",
            "trigger": "application_received",
            "action": "email_candidate",
            "template_id": tpl,
        },
    ).json()
    client.post(f"/api/automation/rules/{rule['id']}/actions", json={"action": "activate"})

    application = apply(client, data)
    result = client.post("/api/automation/run")
    assert result.status_code == 200 and result.json()["done"] == 1
    assert client.post("/api/automation/run").json()["done"] == 0

    [run] = client.get(f"/api/automation/rules/{rule['id']}/runs").json()
    assert run["status"] == "done" and run["candidate_name"] == "Ada Lovelace"
    candidate = db.execute(
        "select candidate_id from application where id=%s", (application,)
    ).fetchone()["candidate_id"]
    messages = client.get(f"/api/candidates/{candidate}/messages").json()
    assert [m["subject"] for m in messages] == ["Thanks for applying to Engineer"]
    assert messages[0]["body_text"] == "Hi Ada" and messages[0]["status"] == "queued"


def test_follow_ups_belong_to_their_assignee(http):
    client, db, data = http
    login(client, data)
    rule = client.post(
        "/api/automation/rules",
        json={
            "name": "Call new applicants",
            "trigger": "application_received",
            "action": "follow_up_task",
            "assignee": "job_owner",
            "task_title": "Call {{candidate_name}} about {{job_title}}",
        },
    ).json()
    client.post(f"/api/automation/rules/{rule['id']}/actions", json={"action": "activate"})
    apply(client, data)
    assert client.post("/api/automation/run").json()["done"] == 1

    [task] = client.get("/api/tasks").json()
    assert task["title"] == "Call Ada Lovelace about Engineer"
    assert task["rule_name"] == "Call new applicants"

    colleague = "follow-up-colleague@" + data["slug"] + ".test"
    add_member(db, data["org"], "recruiter", colleague)
    client.post("/api/auth/login", json={"email": colleague, "password": PASSWORD})
    assert client.get("/api/tasks").json() == []
    assert client.post(f"/api/tasks/{task['id']}/complete").status_code == 404
    assert client.get("/api/automation/rules").status_code == 403
    assert client.post("/api/automation/run").status_code == 403

    login(client, data)
    done = client.post(f"/api/tasks/{task['id']}/complete")
    assert done.status_code == 200 and done.json()["completed_at"] is not None
    assert client.get("/api/tasks").json() == []
    assert [t["id"] for t in client.get("/api/tasks?state=done").json()] == [task["id"]]
    assert client.post(f"/api/tasks/{task['id']}/complete").status_code == 404
