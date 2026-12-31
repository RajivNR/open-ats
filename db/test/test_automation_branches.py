"""Automation conditions, the "otherwise" step, the dry run and run history (0131)."""

from __future__ import annotations

from test_automation_http import template
from test_http import apply, login
from test_http import http as http


def _candidate(db, application):
    return db.execute(
        "select candidate_id from application where id=%s", (application,)
    ).fetchone()["candidate_id"]


def _tag(client, db, candidate, name):
    response = client.post(f"/api/candidates/{candidate}/tags", json={"name": name})
    if response.status_code >= 400:  # Fall back to the table if the tag API differs.
        org = db.execute("select org_id from candidate where id=%s", (candidate,)).fetchone()
        tag = db.execute(
            "insert into tag (org_id, name) values (%s, %s) returning id", (org["org_id"], name)
        ).fetchone()["id"]
        db.execute(
            "insert into candidate_tag (org_id, candidate_id, tag_id) values (%s,%s,%s)",
            (org["org_id"], candidate, tag),
        )
        db.commit()


def test_conditions_choose_the_branch_and_the_dry_run_changes_nothing(http):
    client, db, data = http
    application = apply(client, data)
    login(client, data)
    candidate = _candidate(db, application)
    warm = template(client, "Great to meet you, {{candidate_first_name}}")
    plain = template(client, "Thanks for applying to {{job_title}}")
    base = {
        "name": "Acknowledge",
        "trigger": "application_received",
        "action": "email_candidate",
        "template_id": warm,
    }

    # An "otherwise" step needs conditions; conditions are checked for shape.
    refused = client.post(
        "/api/automation/rules",
        json={**base, "else_action": "email_candidate", "else_template_id": plain},
    )
    assert refused.status_code == 422
    bad_field = {**base, "conditions": [{"field": "salary", "value": "high"}]}
    assert client.post("/api/automation/rules", json=bad_field).status_code == 422
    no_key = {**base, "conditions": [{"field": "candidate_field", "value": "x"}]}
    assert client.post("/api/automation/rules", json=no_key).status_code == 422

    made = client.post(
        "/api/automation/rules",
        json={
            **base,
            "conditions": [{"field": "tag", "op": "is", "value": "Referral"}],
            "else_action": "email_candidate",
            "else_template_id": plain,
        },
    )
    assert made.status_code == 201, made.text
    rule = made.json()
    assert rule["conditions"] == [{"field": "tag", "op": "is", "value": "Referral", "key": None}]
    assert rule["else_template_name"] == "Thanks for applying to {{job_title}}"

    test = f"/api/automation/rules/{rule['id']}/test"
    otherwise = client.post(test, json={"application_id": application})
    assert otherwise.status_code == 200, otherwise.text
    result = otherwise.json()
    assert result["status"] == "done" and result["branch"] == "otherwise"
    assert result["subject"] == "Thanks for applying to Engineer" and result["recipient"]
    assert any("off" in n for n in result["notes"])

    _tag(client, db, candidate, "referral")
    main = client.post(test, json={"application_id": application}).json()
    assert main["branch"] == "main" and main["subject"] == "Great to meet you, Ada"

    # Nothing was sent, recorded or switched on.
    assert client.get(f"/api/candidates/{candidate}/messages").json() == []
    assert client.get(f"/api/automation/rules/{rule['id']}/runs").json() == []
    assert client.get("/api/automation/rules").json()[0]["is_active"] is False


def test_without_an_otherwise_step_a_mismatch_skips_and_shows_in_history(http):
    client, db, data = http
    login(client, data)
    tpl = template(client, "Thanks {{candidate_first_name}}")
    rule = client.post(
        "/api/automation/rules",
        json={
            "name": "Only prospects",
            "trigger": "application_received",
            "action": "email_candidate",
            "template_id": tpl,
            "conditions": [{"field": "prospect", "value": "true"}],
        },
    ).json()
    client.post(f"/api/automation/rules/{rule['id']}/actions", json={"action": "activate"})
    apply(client, data)
    login(client, data)
    result = client.post("/api/automation/run").json()
    assert result["skipped"] == 1 and result["done"] == 0

    [run] = client.get("/api/automation/runs").json()
    assert run["rule_name"] == "Only prospects" and run["branch"] == "none"
    assert "conditions" in run["outcome"]
    assert client.get("/api/automation/runs?status=done").json() == []


def test_a_dry_run_can_start_from_a_candidate(http):
    client, db, data = http
    application = apply(client, data)
    login(client, data)
    tpl = template(client, "Hello {{candidate_first_name}}")
    rule = client.post(
        "/api/automation/rules",
        json={"name": "Hi", "trigger": "application_received", "action": "email_candidate",
              "template_id": tpl},
    ).json()
    test = f"/api/automation/rules/{rule['id']}/test"
    assert client.post(test, json={}).status_code == 422
    result = client.post(test, json={"candidate_id": str(_candidate(db, application))}).json()
    assert result["application_id"] == application and result["branch"] == "main"
    assert result["job_title"] == "Engineer" and result["subject"] == "Hello Ada"
