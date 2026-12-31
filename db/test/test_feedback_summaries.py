"""Panel feedback summaries: reviewed before release, and never read too early."""

from __future__ import annotations

import uuid
from typing import Any

import psycopg
import pytest
from conftest import one
from test_http import PASSWORD, add_member, apply, login
from test_http import http as http
from test_interview_question_bank import acting_as, member

# ---------------------------------------------------------------------------
# Database guarantees
# ---------------------------------------------------------------------------


def registered_model(conn, org_id, approver):
    return one(
        conn,
        "insert into ai_model (org_id, key, name, provider, version, purpose, risk_tier,"
        " is_active, approved_by, approved_at)"
        " values (%s,'claude-feedback-summariser','Feedback summariser','anthropic','1.0.0',"
        " 'summarization','high', true,%s, now()) returning id",
        (org_id, approver),
    )


def a_run(conn, org_id, model_id, application_id):
    return one(
        conn,
        "insert into model_run (org_id, ai_model_id, application_id, status, input_snapshot)"
        " values (%s,%s,%s,'succeeded','{}') returning id",
        (org_id, model_id, application_id),
    )


def a_summary(conn, org, run_id, stage_id=None, scorecards=()):
    return one(
        conn,
        "insert into feedback_summary (org_id, application_id, job_stage_id, model_run_id,"
        " summary, agreed, split, scorecard_ids)"
        " values (%s,%s,%s,%s,'Three interviewers examined system design.',"
        " '[]','[{\"point\":\"Depth of the caching answer\"}]',%s) returning id, status",
        (org["org"], org["application"], stage_id, run_id, list(scorecards)),
    )


def an_interview(conn, org, stage_id=None):
    return one(
        conn,
        "insert into interview (org_id, application_id, job_stage_id, kind, title, status,"
        " scheduled_start, scheduled_end) values (%s,%s,%s,'technical','System design',"
        " 'scheduled', now() + interval '1 day', now() + interval '1 day 1 hour') returning id",
        (org["org"], org["application"], stage_id),
    )


def on_panel(conn, org, interview_id, user_id):
    conn.execute(
        "insert into interview_participant (org_id, interview_id, user_id, role)"
        " values (%s,%s,%s,'interviewer')",
        (org["org"], interview_id, user_id),
    )


def a_scorecard(conn, org, user_id, interview_id=None, submitted=True):
    template = one(
        conn, "select id from scorecard_template where org_id=%s limit 1", (org["org"],)
    )
    return one(
        conn,
        "insert into scorecard (org_id, application_id, interview_id, template_id, submitted_by,"
        " overall, submitted_at) values (%s,%s,%s,%s,%s,'yes',%s) returning id",
        (
            org["org"],
            org["application"],
            interview_id,
            template["id"],
            user_id,
            "now()" if submitted else None,
        ),
    )


def review(conn, org, run_id, reviewer):
    conn.execute(
        "insert into human_review (org_id, model_run_id, reviewer_id, action, agreed)"
        " values (%s,%s,%s,'accepted',true)",
        (org["org"], run_id, reviewer),
    )


def test_releasing_without_a_recorded_review_is_refused(conn, org):
    model = registered_model(conn, org["org"], org["user"])
    run = a_run(conn, org["org"], model["id"], org["application"])
    summary = a_summary(conn, org, run["id"])

    with pytest.raises(psycopg.errors.RestrictViolation, match="record the human review"):
        conn.execute(
            "update feedback_summary set status='released', reviewed_by=%s, reviewed_at=now()"
            " where id=%s",
            (org["user"], summary["id"]),
        )
        conn.execute("set constraints all immediate")


def test_a_reviewed_summary_is_not_reviewed_again(conn, org):
    model = registered_model(conn, org["org"], org["user"])
    run = a_run(conn, org["org"], model["id"], org["application"])
    summary = a_summary(conn, org, run["id"])
    review(conn, org, run["id"], org["user"])
    conn.execute(
        "update feedback_summary set status='released', reviewed_by=%s, reviewed_at=now()"
        " where id=%s",
        (org["user"], summary["id"]),
    )

    with pytest.raises(psycopg.errors.RestrictViolation, match="already been reviewed"):
        conn.execute(
            "update feedback_summary set review_note='second thoughts' where id=%s",
            (summary["id"],),
        )


def test_a_rejected_summary_must_say_why(conn, org):
    model = registered_model(conn, org["org"], org["user"])
    run = a_run(conn, org["org"], model["id"], org["application"])
    summary = a_summary(conn, org, run["id"])
    review(conn, org, run["id"], org["user"])

    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute(
            "update feedback_summary set status='rejected', reviewed_by=%s, reviewed_at=now()"
            " where id=%s",
            (org["user"], summary["id"]),
        )


# ---------------------------------------------------------------------------
# The anchoring guard
# ---------------------------------------------------------------------------


def test_an_interviewer_who_still_owes_feedback_cannot_read_the_summary(conn, org):
    """Independent assessment is the whole reason scorecards are structured.

    Reading the panel's synthesis before writing your own would anchor you to
    it, which is the specific harm the format exists to prevent.
    """
    stage = org["stages"][0]["id"]
    model = registered_model(conn, org["org"], org["user"])
    run = a_run(conn, org["org"], model["id"], org["application"])
    summary = a_summary(conn, org, run["id"], stage)
    review(conn, org, run["id"], org["user"])
    conn.execute(
        "update feedback_summary set status='released', reviewed_by=%s, reviewed_at=now()"
        " where id=%s",
        (org["user"], summary["id"]),
    )

    owing = member(conn, org["org"], "interviewer", org["job"], team_role="coordinator")
    interview = an_interview(conn, org, stage)
    on_panel(conn, org, interview["id"], owing)

    with acting_as(conn, org["org"], owing) as c:
        assert c.execute("select count(*) as n from feedback_summary").fetchone()["n"] == 0


def test_the_same_interviewer_may_read_it_once_they_have_submitted(conn, org):
    stage = org["stages"][0]["id"]
    model = registered_model(conn, org["org"], org["user"])
    run = a_run(conn, org["org"], model["id"], org["application"])
    summary = a_summary(conn, org, run["id"], stage)
    review(conn, org, run["id"], org["user"])
    conn.execute(
        "update feedback_summary set status='released', reviewed_by=%s, reviewed_at=now()"
        " where id=%s",
        (org["user"], summary["id"]),
    )

    interviewer = member(conn, org["org"], "interviewer", org["job"], team_role="coordinator")
    interview = an_interview(conn, org, stage)
    on_panel(conn, org, interview["id"], interviewer)
    a_scorecard(conn, org, interviewer, interview["id"])

    with acting_as(conn, org["org"], interviewer) as c:
        assert c.execute("select count(*) as n from feedback_summary").fetchone()["n"] == 1


def test_the_guard_applies_to_a_manager_who_is_also_on_the_panel(conn, org):
    """Managing the job does not buy an exemption from writing your own view first."""
    stage = org["stages"][0]["id"]
    model = registered_model(conn, org["org"], org["user"])
    run = a_run(conn, org["org"], model["id"], org["application"])
    a_summary(conn, org, run["id"], stage)

    manager = member(conn, org["org"], "hiring_manager", org["job"])
    interview = an_interview(conn, org, stage)
    on_panel(conn, org, interview["id"], manager)

    with acting_as(conn, org["org"], manager) as c:
        assert c.execute("select count(*) as n from feedback_summary").fetchone()["n"] == 0


def test_a_cancelled_interview_does_not_hold_the_summary_back(conn, org):
    stage = org["stages"][0]["id"]
    model = registered_model(conn, org["org"], org["user"])
    run = a_run(conn, org["org"], model["id"], org["application"])
    a_summary(conn, org, run["id"], stage)

    manager = member(conn, org["org"], "hiring_manager", org["job"])
    interview = an_interview(conn, org, stage)
    on_panel(conn, org, interview["id"], manager)
    conn.execute(
        "update interview set status='cancelled', cancelled_reason='Candidate rescheduled'"
        " where id=%s",
        (interview["id"],),
    )

    with acting_as(conn, org["org"], manager) as c:
        assert c.execute("select count(*) as n from feedback_summary").fetchone()["n"] == 1


def test_a_pending_summary_is_invisible_to_someone_who_only_views_the_job(conn, org):
    model = registered_model(conn, org["org"], org["user"])
    run = a_run(conn, org["org"], model["id"], org["application"])
    a_summary(conn, org, run["id"])

    viewer = member(conn, org["org"], "interviewer", org["job"], team_role="coordinator")

    with acting_as(conn, org["org"], viewer) as c:
        assert c.execute("select count(*) as n from feedback_summary").fetchone()["n"] == 0


def test_another_organization_sees_nothing(conn, org):
    model = registered_model(conn, org["org"], org["user"])
    run = a_run(conn, org["org"], model["id"], org["application"])
    a_summary(conn, org, run["id"])

    other = one(
        conn, "insert into organization (name, slug) values ('Other','other2') returning id"
    )
    outsider = member(conn, other["id"], "owner")

    with acting_as(conn, other["id"], outsider) as c:
        assert c.execute("select count(*) as n from feedback_summary").fetchone()["n"] == 0


# ---------------------------------------------------------------------------
# The HTTP surface, with the model stubbed
# ---------------------------------------------------------------------------


class StubSummariser:
    """Stands in for the Anthropic call. Tests must never reach the network."""

    model_key = "claude-feedback-summariser"
    model_version = "1.0.0"
    outcome: Any = None

    def __init__(self, api_key: str | None = None) -> None:
        pass

    async def summarise(self, panel, stage=None):
        StubSummariser.seen = panel
        assert StubSummariser.outcome is not None
        return StubSummariser.outcome


def stub(monkeypatch, *, split=None, status="succeeded", error=None):
    from ats.core import feedback_summary as module

    synthesis = None
    if status != "failed":
        synthesis = module.PanelSynthesis(
            summary="Three interviewers examined system design.",
            agreed=[module.Point(point="Clear on tradeoffs", interviewers=["Ivy"])],
            split=[
                module.SplitPoint(point=p, positions=["Ivy: solid", "Harper: thin"])
                for p in (split or ["Depth of the caching answer"])
            ],
        )
    StubSummariser.outcome = module.SummaryOutcome(
        synthesis=synthesis,
        status=status,
        error=error,
        input_snapshot={"instruction": "stubbed"},
        latency_ms=9,
    )
    monkeypatch.setattr(module, "ClaudeFeedbackSummariser", StubSummariser)


def enable(monkeypatch):
    from ats.config import settings

    monkeypatch.setenv("FEEDBACK_SUMMARIES", "true")
    settings.cache_clear()


def register_http(db, data):
    db.execute(
        "insert into ai_model (org_id, key, name, provider, version, purpose, risk_tier,"
        " is_active, approved_by, approved_at)"
        " values (%s,'claude-feedback-summariser','Feedback summariser','anthropic','1.0.0',"
        " 'summarization','high', true,%s, now())"
        " on conflict (org_id, key, version) do update set is_active=true",
        (data["org"], data["user"]),
    )


def submitted_scorecard(db, data, application, user_id):
    template = db.execute(
        "select id from scorecard_template where org_id=%s limit 1", (data["org"],)
    ).fetchone()["id"]
    return db.execute(
        "insert into scorecard (org_id, application_id, template_id, submitted_by, overall,"
        " summary, submitted_at) values (%s,%s,%s,%s,'yes','Handled the caching question well',"
        " now()) returning id",
        (data["org"], application, template, user_id),
    ).fetchone()["id"]


def disable(monkeypatch):
    """Explicit, not merely absent: a developer's .env must not flip this test."""
    from ats.config import settings

    monkeypatch.setenv("FEEDBACK_SUMMARIES", "false")
    settings.cache_clear()


def test_summaries_are_off_until_switched_on(http, monkeypatch):
    client, db, data = http
    login(client, data)
    disable(monkeypatch)
    register_http(db, data)
    application = apply(client, data)

    refused = client.post(f"/api/applications/{application}/feedback-summary", json={})
    assert refused.status_code == 409
    assert "switched off" in refused.json()["detail"]
    # The page is told, so it offers no button that can only fail.
    read = client.get(f"/api/applications/{application}/feedback-summary").json()
    assert read == {"summary": None, "available": False}


def test_a_summary_needs_submitted_feedback(http, monkeypatch):
    client, db, data = http
    login(client, data)
    enable(monkeypatch)
    register_http(db, data)
    stub(monkeypatch)
    application = apply(client, data)

    refused = client.post(f"/api/applications/{application}/feedback-summary", json={})
    assert refused.status_code == 409
    assert "No submitted feedback" in refused.json()["detail"]


def test_a_summary_is_written_pending_review(http, monkeypatch):
    client, db, data = http
    login(client, data)
    enable(monkeypatch)
    register_http(db, data)
    stub(monkeypatch)
    application = apply(client, data)
    submitted_scorecard(db, data, application, data["user"])

    created = client.post(f"/api/applications/{application}/feedback-summary", json={})
    assert created.status_code == 201, created.text
    assert created.json()["status"] == "pending_review"

    stored = db.execute(
        "select status, split from feedback_summary where id=%s", (created.json()["id"],)
    ).fetchone()
    assert stored["status"] == "pending_review"
    # Disagreement is kept in its own field rather than folded into the prose.
    assert stored["split"][0]["point"] == "Depth of the caching answer"


def test_only_submitted_feedback_reaches_the_model(http, monkeypatch):
    client, db, data = http
    login(client, data)
    enable(monkeypatch)
    register_http(db, data)
    stub(monkeypatch)
    application = apply(client, data)
    submitted_scorecard(db, data, application, data["user"])

    # A colleague's draft, never submitted. A half-formed thought is not a view.
    colleague = add_member(db, data["org"], "recruiter", uuid.uuid4().hex + "@example.test")
    template = db.execute(
        "select id from scorecard_template where org_id=%s limit 1", (data["org"],)
    ).fetchone()["id"]
    db.execute(
        "insert into scorecard (org_id, application_id, template_id, submitted_by)"
        " values (%s,%s,%s,%s)",
        (data["org"], application, template, colleague),
    )

    client.post(f"/api/applications/{application}/feedback-summary", json={})
    assert len(StubSummariser.seen) == 1


def test_releasing_records_the_review_and_makes_it_readable(http, monkeypatch):
    client, db, data = http
    login(client, data)
    enable(monkeypatch)
    register_http(db, data)
    stub(monkeypatch)
    application = apply(client, data)
    submitted_scorecard(db, data, application, data["user"])
    summary = client.post(f"/api/applications/{application}/feedback-summary", json={}).json()

    released = client.post(
        f"/api/applications/{application}/feedback-summary/{summary['id']}/release",
        json={"note": "Checked against the scorecards."},
    )
    assert released.status_code == 200, released.text

    recorded = db.execute(
        "select action, agreed from human_review where org_id=%s", (data["org"],)
    ).fetchone()
    assert recorded["action"] == "accepted"

    body = client.get(f"/api/applications/{application}/feedback-summary").json()
    assert body["summary"]["status"] == "released"
    assert body["summary"]["reviewed_by_name"]


def test_rejecting_needs_a_reason_and_hides_the_summary(http, monkeypatch):
    client, db, data = http
    login(client, data)
    enable(monkeypatch)
    register_http(db, data)
    stub(monkeypatch)
    application = apply(client, data)
    submitted_scorecard(db, data, application, data["user"])
    summary = client.post(f"/api/applications/{application}/feedback-summary", json={}).json()

    blank = client.post(
        f"/api/applications/{application}/feedback-summary/{summary['id']}/reject",
        json={"note": "  "},
    )
    assert blank.status_code == 422

    rejected = client.post(
        f"/api/applications/{application}/feedback-summary/{summary['id']}/reject",
        json={"note": "It flattened Harper's reservation into a footnote."},
    )
    assert rejected.status_code == 200, rejected.text

    body = client.get(f"/api/applications/{application}/feedback-summary").json()
    assert body["summary"] is None

    recorded = db.execute(
        "select action, agreed, rationale from human_review where org_id=%s", (data["org"],)
    ).fetchone()
    assert recorded["action"] == "overridden"
    assert recorded["agreed"] is False


def test_feedback_submitted_afterwards_marks_the_summary_stale(http, monkeypatch):
    client, db, data = http
    login(client, data)
    enable(monkeypatch)
    register_http(db, data)
    stub(monkeypatch)
    application = apply(client, data)
    submitted_scorecard(db, data, application, data["user"])
    summary = client.post(f"/api/applications/{application}/feedback-summary", json={}).json()
    client.post(
        f"/api/applications/{application}/feedback-summary/{summary['id']}/release", json={}
    )

    fresh = client.get(f"/api/applications/{application}/feedback-summary").json()
    assert fresh["summary"]["stale_by"] == 0

    colleague = add_member(db, data["org"], "recruiter", uuid.uuid4().hex + "@example.test")
    submitted_scorecard(db, data, application, colleague)

    stale = client.get(f"/api/applications/{application}/feedback-summary").json()
    assert stale["summary"]["stale_by"] == 1


def test_a_failed_model_is_logged_and_reported(http, monkeypatch):
    client, db, data = http
    login(client, data)
    enable(monkeypatch)
    register_http(db, data)
    stub(monkeypatch, status="failed", error="APIConnectionError: unreachable")
    application = apply(client, data)
    submitted_scorecard(db, data, application, data["user"])

    failed = client.post(f"/api/applications/{application}/feedback-summary", json={})
    assert failed.status_code == 502
    assert "unreachable" in failed.json()["detail"]

    logged = db.execute(
        "select count(*) as n from model_run where status='failed' and org_id=%s",
        (data["org"],),
    ).fetchone()
    assert logged["n"] == 1
    assert db.execute(
        "select count(*) as n from feedback_summary where org_id=%s", (data["org"],)
    ).fetchone()["n"] == 0


def test_a_summary_never_writes_a_decision(http, monkeypatch):
    """The point of the feature is that it helps someone read, not that it decides."""
    client, db, data = http
    login(client, data)
    enable(monkeypatch)
    register_http(db, data)
    stub(monkeypatch)
    application = apply(client, data)
    submitted_scorecard(db, data, application, data["user"])

    def decisions() -> int:
        return db.execute(
            "select count(*) as n from decision where application_id=%s", (application,)
        ).fetchone()["n"]

    # Applying already records one. The claim is that summarising adds nothing.
    before = decisions()
    summary = client.post(f"/api/applications/{application}/feedback-summary", json={}).json()
    client.post(
        f"/api/applications/{application}/feedback-summary/{summary['id']}/release", json={}
    )
    assert decisions() == before


def test_someone_who_cannot_manage_the_job_cannot_generate_one(http, monkeypatch):
    client, db, data = http
    login(client, data)
    enable(monkeypatch)
    register_http(db, data)
    stub(monkeypatch)
    application = apply(client, data)
    submitted_scorecard(db, data, application, data["user"])

    email = uuid.uuid4().hex + "@example.test"
    interviewer = add_member(db, data["org"], "interviewer", email)
    db.execute(
        "insert into job_team_member (org_id, job_id, user_id, role)"
        " values (%s,%s,%s,'interviewer')",
        (data["org"], data["job"], interviewer),
    )
    client.post("/api/auth/login", json={"email": email, "password": PASSWORD})

    refused = client.post(f"/api/applications/{application}/feedback-summary", json={})
    assert refused.status_code == 404
