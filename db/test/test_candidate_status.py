"""Telling candidates where they stand and what comes next (0096)."""

from __future__ import annotations

from test_candidate_portal import enter_portal
from test_http import add_member, apply, login, switch_user
from test_http import http as http

from ats.core.job_alerts import send_status_updates


def portal_application(client):
    [application] = client.get("/api/portal/me").json()["applications"]
    return application


def waited(db, application, days):
    """Backdate the current stage, past the guard that keeps stage history to decisions."""
    with db.transaction():
        db.execute("set local session_replication_role = replica")
        db.execute(
            "update application_stage_entry set entered_at = now() - make_interval(days => %s)"
            " where application_id = %s and exited_at is null",
            (days, application),
        )


def test_the_portal_names_the_stage_and_the_steps_ahead(http):
    client, db, data = http
    apply(client, data)
    enter_portal(client, db, data, "ada@example.test")
    application = portal_application(client)
    assert application["stage_label"] == "Received"
    assert application["step_now"] == "Received"
    assert "Someone on the team will read it" in application["stage_explanation"]
    assert application["typical_days"] == 7 and application["stage_since"]
    steps = application["steps"]
    assert steps[0] == "Received" and steps[-1] == "Hired"
    assert "Interviews" in steps and "Offer" in steps
    # Two kinds worded alike are one step.
    assert len(steps) == len(set(steps))


def test_the_organizations_own_wording_is_what_candidates_see(http):
    client, db, data = http
    application_id = apply(client, data)
    login(client, data)
    current = client.get("/api/settings/candidate-status").json()
    assert [s["stage_kind"] for s in current["stages"]][:2] == ["applied", "review"]
    assert not any(s["customised"] for s in current["stages"])
    assert current["updates_enabled"] is False and current["site_address_set"] is True
    saved = client.put(
        "/api/settings/candidate-status",
        json={
            "stages": [
                {
                    "stage_kind": "applied",
                    "label": "With our recruiters",
                    "explanation": "Priya reads every application within a week.",
                    "typical_days": 4,
                }
            ],
            "updates_enabled": True,
        },
    )
    assert saved.status_code == 200, saved.text
    applied = saved.json()["stages"][0]
    assert applied["customised"] and applied["label"] == "With our recruiters"
    assert saved.json()["updates_enabled"] is True
    audit = db.execute(
        "select 1 from audit_log where entity_type = 'candidate_stage_message' and org_id = %s",
        (data["org"],),
    ).fetchone()
    assert audit is not None

    enter_portal(client, db, data, "ada@example.test")
    application = portal_application(client)
    assert application["application_id"] == application_id
    assert application["stage_label"] == "With our recruiters"
    assert application["typical_days"] == 4
    assert application["steps"][0] == "With our recruiters"


def test_only_administrators_change_the_wording(http):
    client, db, data = http
    add_member(db, data["org"], "recruiter", f"rec-{data['slug']}@example.test")
    switch_user(client, f"rec-{data['slug']}@example.test")
    assert client.get("/api/settings/candidate-status").status_code == 403
    assert (
        client.put(
            "/api/settings/candidate-status", json={"stages": [], "updates_enabled": True}
        ).status_code
        == 403
    )


def test_a_candidate_waiting_past_the_usual_time_hears_once_when_switched_on(http):
    client, db, data = http
    application = apply(client, data)
    waited(db, application, 10)

    def updates():
        return db.execute(
            "select subject, body_text from system_email where org_id = %s"
            " and purpose = 'status_update'",
            (data["org"],),
        ).fetchall()

    # Off by default.
    client.portal.call(send_status_updates)
    assert updates() == []

    login(client, data)
    client.put("/api/settings/candidate-status", json={"stages": [], "updates_enabled": True})
    client.portal.call(send_status_updates)
    [told] = updates()
    assert told["subject"] == "An update on your application for Engineer"
    assert told["body_text"].startswith("Hello Ada,")
    assert 'at "Received"' in told["body_text"] and "not forgotten you" in told["body_text"]
    assert f"/careers/{data['slug']}/portal" in told["body_text"]

    # Once per stage.
    client.portal.call(send_status_updates)
    assert len(updates()) == 1
    candidate = db.execute(
        "select candidate_id from application where id = %s", (application,)
    ).fetchone()["candidate_id"]
    events = client.get(f"/api/candidates/{candidate}/activity").json()["events"]
    assert any(e["title"] == "Told their application is still with us" for e in events)
    assert client.get("/api/settings/candidate-status").json()["updates_sent_30_days"] == 1


def test_no_update_inside_the_usual_wait_or_after_withdrawing_agreement(http):
    client, db, data = http
    login(client, data)
    client.put("/api/settings/candidate-status", json={"stages": [], "updates_enabled": True})
    application = apply(client, data)
    client.portal.call(send_status_updates)
    candidate = db.execute(
        "select candidate_id from application where id = %s", (application,)
    ).fetchone()["candidate_id"]
    db.execute(
        "insert into consent_record (org_id, candidate_id, purpose, granted, captured_via)"
        " values (%s, %s, 'application_processing', false, 'portal')",
        (data["org"], candidate),
    )
    waited(db, application, 10)
    client.portal.call(send_status_updates)
    assert (
        db.execute(
            "select 1 from system_email where org_id = %s and purpose = 'status_update'",
            (data["org"],),
        ).fetchone()
        is None
    )
