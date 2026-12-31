"""Closing a job in one step, and everyone still in its pipeline (0092)."""

from __future__ import annotations

import uuid

from test_http import add_member, login
from test_http import http as http
from test_requisition_approvals import sign_in_as
from test_talent_pools import apply_as, candidate_of, consent


def reason(db, data, code="skills_gap"):
    return str(
        db.execute(
            "select id from reason_code where org_id=%s and code=%s", (data["org"], code)
        ).fetchone()["id"]
    )


def setting_up(client, db, data):
    """Three people in the pipeline, one of whom agreed to be kept on file, a
    pool, and a teammate who hears about it."""
    ana = apply_as(client, data, "Ana", "ana.close@example.test")
    ben = apply_as(client, data, "Ben", "ben.close@example.test")
    cal = apply_as(client, data, "Cal", "cal.close@example.test")
    teammate = add_member(db, data["org"], "recruiter", f"rita-{data['slug']}@example.test",
                          "Rita Recruiter")
    quiet = add_member(db, data["org"], "recruiter", f"quiet-{data['slug']}@example.test",
                       "Quinn Quiet")
    db.execute("update app_user set email_notifications = false where id = %s", (quiet,))
    db.execute(
        "insert into job_team_member (org_id, job_id, user_id, role)"
        " values (%s,%s,%s,'recruiter'), (%s,%s,%s,'recruiter')",
        (data["org"], data["job"], teammate, data["org"], data["job"], quiet),
    )
    login(client, data)
    consent(client, candidate_of(db, ana), True)
    pool = client.post("/api/talent-pools", json={"name": "Silver medallists"}).json()["id"]
    template = str(
        db.execute(
            "select id from email_template where org_id=%s and name='Not progressing'",
            (data["org"],),
        ).fetchone()["id"]
    )
    return {"ana": ana, "ben": ben, "cal": cal, "pool": pool, "template": template,
            "teammate": teammate}


def statuses(db, *applications):
    return [
        db.execute("select status::text from application where id=%s", (a,)).fetchone()["status"]
        for a in applications
    ]


def test_the_plan_lists_everyone_still_in_the_pipeline(http):
    client, db, data = http
    made = setting_up(client, db, data)
    plan = client.get(f"/api/jobs/{data['job']}/close-out")
    assert plan.status_code == 200, plan.text
    body = plan.json()
    assert body["title"] == "Engineer" and body["status"] == "open"
    assert body["hires"] == 0 and body["openings"] == 1 and body["team_size"] == 2
    assert [p["candidate_name"] for p in body["still_open"]] == ["Ana Pool", "Ben Pool", "Cal Pool"]
    assert body["still_open"][0]["email"] == "ana.close@example.test"
    assert [p["can_keep_on_file"] for p in body["still_open"]] == [True, False, False]
    # Rejection emails first, so the likely one is at the top.
    assert body["templates"][0] == {"id": made["template"], "name": "Not progressing",
                                    "kind": "rejection"}
    assert body["pools"] == [{"id": made["pool"], "name": "Silver medallists"}]
    assert body["rejection_automation"] is None

    # An automation that already emails the rejected is named, even to a recruiter
    # who cannot see automation rules.
    db.execute(
        "update automation_rule set is_active = true, activated_by = %s, activated_at = now()"
        " where org_id = %s and trigger = 'application_rejected'",
        (data["user"], data["org"]),
    )
    sign_in_as(client, f"rita-{data['slug']}@example.test")
    assert client.get(f"/api/jobs/{data['job']}/close-out").json()["rejection_automation"] == (
        "Tell candidates who are not progressing"
    )


def test_closing_settles_the_pipeline_emails_the_rejected_and_tells_the_team(http):
    client, db, data = http
    made = setting_up(client, db, data)
    ana_candidate, ben_candidate = candidate_of(db, made["ana"]), candidate_of(db, made["ben"])

    closed = client.post(
        f"/api/jobs/{data['job']}/close-out",
        json={
            "outcome": "filled",
            "reason": "Hired through an agency",
            "reject_application_ids": [made["ana"], made["ben"]],
            "reason_code_id": reason(db, data),
            "template_id": made["template"],
            "pool_id": made["pool"],
            "pool_candidate_ids": [ana_candidate, ben_candidate],
        },
    )
    assert closed.status_code == 200, closed.text
    assert closed.json() == {
        "status": "filled", "rejected": 2, "emailed": 2, "not_emailed": 0, "pooled": 1,
        "already_pooled": 0, "pool_refused": 1, "notified": 1,
    }
    job = client.get(f"/api/jobs/{data['job']}").json()
    assert job["status"] == "filled" and job["closed_reason"] == "Hired through an agency"
    assert job["closed_at"] is not None and not job["is_published"]
    assert statuses(db, made["ana"], made["ben"], made["cal"]) == ["rejected", "rejected", "active"]

    # Each rejected person gets the template, filled in for them.
    messages = db.execute(
        "select m.subject, m.body_text, m.status::text as status, c.candidate_id"
        " from message m join conversation c on c.id = m.conversation_id"
        " where m.org_id = %s order by m.created_at",
        (data["org"],),
    ).fetchall()
    assert [str(m["candidate_id"]) for m in messages] == [ana_candidate, ben_candidate]
    assert messages[0]["subject"] == "Your application for Engineer"
    assert messages[0]["body_text"].startswith("Hello Ana,")
    assert "the Engineer role at Test" in messages[0]["body_text"]
    assert {m["status"] for m in messages} == {"queued"}

    # Only the one who agreed is kept on file.
    members = client.get(f"/api/talent-pools/{made['pool']}").json()["members"]
    assert [m["candidate_id"] for m in members] == [ana_candidate]
    assert members[0]["note"] == "From Engineer (TEST)"

    # The teammate hears; the closer and the one who turned emails off do not.
    [notice] = db.execute(
        "select to_address::text as to_address, subject, body_text from system_email"
        " where org_id = %s and purpose = 'job_closed'",
        (data["org"],),
    ).fetchall()
    assert notice["to_address"] == f"rita-{data['slug']}@example.test"
    assert notice["subject"] == "Engineer was filled"
    assert notice["body_text"].splitlines()[:4] == [
        "Engineer (TEST) was filled.",
        "Why: Hired through an agency",
        "2 people still in the pipeline were told it is not going further.",
        "1 person kept on file for other roles.",
    ]
    assert f"https://ats.example.test/jobs/{data['job']}" in notice["body_text"]

    # And it can be reopened later; the posting waits to be published again.
    reopened = client.patch(f"/api/jobs/{data['job']}", json={"status": "open"})
    assert reopened.status_code == 200, reopened.text
    assert reopened.json()["closed_at"] is None and not reopened.json()["is_published"]


def test_closing_without_settling_anyone_is_allowed(http):
    client, db, data = http
    made = setting_up(client, db, data)
    held = client.post(
        f"/api/jobs/{data['job']}/close-out", json={"outcome": "on_hold", "notify_team": False}
    )
    assert held.status_code == 200, held.text
    assert held.json()["status"] == "on_hold" and held.json()["notified"] == 0
    assert statuses(db, made["ana"], made["ben"], made["cal"]) == ["active"] * 3
    assert db.execute(
        "select count(*) as n from system_email where org_id = %s and purpose = 'job_closed'",
        (data["org"],),
    ).fetchone()["n"] == 0


def test_one_refused_rejection_changes_nothing(http):
    client, db, data = http
    made = setting_up(client, db, data)
    ana_candidate = candidate_of(db, made["ana"])
    needs_note = reason(db, data)
    db.execute("update reason_code set requires_note = true where id = %s", (needs_note,))

    refused = client.post(
        f"/api/jobs/{data['job']}/close-out",
        json={
            "outcome": "cancelled",
            "reject_application_ids": [made["ana"], made["ben"]],
            "reason_code_id": needs_note,
            "template_id": made["template"],
            "pool_id": made["pool"],
            "pool_candidate_ids": [ana_candidate],
        },
    )
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"]["message"] == "Nothing was changed: one rejection was refused."
    assert client.get(f"/api/jobs/{data['job']}").json()["status"] == "open"
    assert statuses(db, made["ana"], made["ben"]) == ["active", "active"]
    assert client.get(f"/api/talent-pools/{made['pool']}").json()["members"] == []
    assert db.execute(
        "select count(*) as n from message where org_id = %s", (data["org"],)
    ).fetchone()["n"] == 0


def test_what_a_close_out_refuses(http):
    client, db, data = http
    made = setting_up(client, db, data)
    url = f"/api/jobs/{data['job']}/close-out"
    no_reason = client.post(
        url, json={"outcome": "closed", "reject_application_ids": [made["ana"]]}
    )
    assert no_reason.status_code == 422
    assert no_reason.json()["detail"] == "Rejecting needs a reason."
    stranger = client.post(
        url,
        json={"outcome": "closed", "reject_application_ids": [str(uuid.uuid4())],
              "reason_code_id": reason(db, data)},
    )
    assert stranger.status_code == 422
    assert client.post(url, json={"outcome": "open"}).status_code == 422
    assert client.post(
        url, json={"outcome": "closed", "template_id": str(uuid.uuid4())}
    ).status_code == 422
    assert client.post(
        url, json={"outcome": "closed", "pool_candidate_ids": [candidate_of(db, made["ana"])]}
    ).json()["detail"] == "Choose the talent pool to keep people in."
    assert statuses(db, made["ana"]) == ["active"]

    # Closing is for those who manage the job.
    email = f"interviewer-{data['slug']}@example.test"
    member = add_member(db, data["org"], "interviewer", email)
    db.execute(
        "insert into job_team_member (org_id, job_id, user_id, role)"
        " values (%s,%s,%s,'interviewer')",
        (data["org"], data["job"], member),
    )
    sign_in_as(client, email)
    assert client.get(url).status_code == 403
    assert client.post(url, json={"outcome": "closed"}).status_code == 403
