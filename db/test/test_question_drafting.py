"""Drafted questions: nothing a model writes reaches the bank without a person."""

from __future__ import annotations

import uuid
from typing import Any

import psycopg
import pytest
from conftest import one
from test_http import PASSWORD, add_member, login
from test_http import http as http
from test_interview_question_bank import acting_as, member

# ---------------------------------------------------------------------------
# Database guarantees
# ---------------------------------------------------------------------------


def register(conn, org_id, approver, key="claude-question-drafter", version="1.0.0", active=True):
    return one(
        conn,
        "insert into ai_model (org_id, key, name, provider, version, purpose, risk_tier,"
        " is_active, approved_by, approved_at)"
        " values (%s,%s,'Question drafter','anthropic',%s,'question_generation','limited',"
        " %s,%s, now()) returning id",
        (org_id, key, version, active, approver if active else None),
    )


def run_for(conn, org_id, model_id):
    return one(
        conn,
        "insert into model_run (org_id, ai_model_id, status, input_snapshot)"
        " values (%s,%s,'succeeded','{}') returning id",
        (org_id, model_id),
    )


def draft_for(conn, org_id, run_id, job_id=None, prompt="Walk me through a system you designed."):
    return one(
        conn,
        "insert into interview_question_draft (org_id, job_id, model_run_id, prompt, guidance,"
        " rationale) values (%s,%s,%s,%s,'Listen for the tradeoffs.','Probes system design.')"
        " returning id, prompt, guidance, tags",
        (org_id, job_id, run_id, prompt),
    )


def review(conn, org_id, run_id, reviewer, action="accepted", agreed=True, rationale=None):
    return one(
        conn,
        "insert into human_review (org_id, model_run_id, reviewer_id, action, agreed, rationale)"
        " values (%s,%s,%s,%s,%s,%s) returning id",
        (org_id, run_id, reviewer, action, agreed, rationale),
    )


def approve(conn, org, draft_id, reviewer, question_id, note=None):
    conn.execute(
        "update interview_question_draft set status='approved', question_id=%s,"
        " decided_by=%s, decided_at=now(), decided_note=%s where id=%s",
        (question_id, reviewer, note, draft_id),
    )


def test_approving_a_draft_without_a_recorded_review_is_refused(conn, org):
    """The evidence of oversight cannot depend on the caller remembering to write it."""
    model = register(conn, org["org"], org["user"])
    run = run_for(conn, org["org"], model["id"])
    draft = draft_for(conn, org["org"], run["id"], org["job"])
    question = one(
        conn,
        "insert into interview_question (org_id, prompt) values (%s,'Approved') returning id",
        (org["org"],),
    )

    with pytest.raises(psycopg.errors.RestrictViolation, match="record the human review"):
        approve(conn, org, draft["id"], org["user"], question["id"])
        # Deferred to commit, and this transaction is rolled back: fire it here.
        conn.execute("set constraints all immediate")


def test_a_draft_approved_after_its_review_is_recorded(conn, org):
    model = register(conn, org["org"], org["user"])
    run = run_for(conn, org["org"], model["id"])
    draft = draft_for(conn, org["org"], run["id"], org["job"])
    question = one(
        conn,
        "insert into interview_question (org_id, prompt) values (%s,'Approved') returning id",
        (org["org"],),
    )

    review(conn, org["org"], run["id"], org["user"])
    approve(conn, org, draft["id"], org["user"], question["id"])

    decided = one(
        conn,
        "select status, question_id, decided_by from interview_question_draft where id=%s",
        (draft["id"],),
    )
    assert decided["status"] == "approved"
    assert decided["question_id"] == question["id"]


def test_a_decided_draft_cannot_be_decided_again(conn, org):
    model = register(conn, org["org"], org["user"])
    run = run_for(conn, org["org"], model["id"])
    draft = draft_for(conn, org["org"], run["id"], org["job"])
    review(conn, org["org"], run["id"], org["user"])
    conn.execute(
        "update interview_question_draft set status='discarded', decided_by=%s,"
        " decided_at=now(), decided_note='Not for this role' where id=%s",
        (org["user"], draft["id"]),
    )

    with pytest.raises(psycopg.errors.RestrictViolation, match="already been decided"):
        conn.execute(
            "update interview_question_draft set decided_note='Actually, fine' where id=%s",
            (draft["id"],),
        )


def test_a_discarded_draft_must_say_why(conn, org):
    model = register(conn, org["org"], org["user"])
    run = run_for(conn, org["org"], model["id"])
    draft = draft_for(conn, org["org"], run["id"], org["job"])
    review(conn, org["org"], run["id"], org["user"])

    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute(
            "update interview_question_draft set status='discarded', decided_by=%s,"
            " decided_at=now() where id=%s",
            (org["user"], draft["id"]),
        )


def test_an_approved_draft_must_point_at_the_question_it_became(conn, org):
    model = register(conn, org["org"], org["user"])
    run = run_for(conn, org["org"], model["id"])
    draft = draft_for(conn, org["org"], run["id"], org["job"])
    review(conn, org["org"], run["id"], org["user"])

    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute(
            "update interview_question_draft set status='approved', decided_by=%s,"
            " decided_at=now() where id=%s",
            (org["user"], draft["id"]),
        )


def test_a_pending_draft_carries_no_decision(conn, org):
    model = register(conn, org["org"], org["user"])
    run = run_for(conn, org["org"], model["id"])
    draft = draft_for(conn, org["org"], run["id"], org["job"])

    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute(
            "update interview_question_draft set decided_by=%s where id=%s",
            (org["user"], draft["id"]),
        )


def test_the_run_behind_a_draft_cannot_be_deleted(conn, org):
    model = register(conn, org["org"], org["user"])
    run = run_for(conn, org["org"], model["id"])
    draft_for(conn, org["org"], run["id"], org["job"])

    # model_run is append-only, so its own guard refuses first; either way the
    # run behind a draft cannot disappear.
    with pytest.raises((psycopg.errors.ForeignKeyViolation, psycopg.errors.RestrictViolation)):
        conn.execute("delete from model_run where id=%s", (run["id"],))


def test_drafts_are_administration_only(conn, org):
    model = register(conn, org["org"], org["user"])
    run = run_for(conn, org["org"], model["id"])
    draft_for(conn, org["org"], run["id"], org["job"])
    recruiter = member(conn, org["org"], "recruiter", org["job"])

    with acting_as(conn, org["org"], recruiter) as c:
        assert (
            c.execute("select count(*) as n from interview_question_draft").fetchone()["n"] == 0
        )


# ---------------------------------------------------------------------------
# The HTTP surface, with the model stubbed
# ---------------------------------------------------------------------------


class StubDrafter:
    """Stands in for the Anthropic call. Tests must never reach the network."""

    name = "claude-question-drafter"
    version = "1.0.0"
    model_key = "claude-question-drafter"
    model_version = "1.0.0"
    outcome: Any = None

    def __init__(self, api_key: str | None = None) -> None:
        pass

    async def draft(self, job, count=5, focus=None):
        assert StubDrafter.outcome is not None
        return StubDrafter.outcome


def stub(monkeypatch, questions, status="succeeded", error=None):
    from ats.core import question_drafting

    StubDrafter.outcome = question_drafting.DraftOutcome(
        questions=[question_drafting.DraftedQuestion(**q) for q in questions],
        status=status,
        error=error,
        input_snapshot={"instruction": "stubbed"},
        latency_ms=12,
    )
    monkeypatch.setattr(question_drafting, "ClaudeQuestionDrafter", StubDrafter)


def enable(monkeypatch):
    from ats.config import settings

    monkeypatch.setenv("QUESTION_DRAFTING", "true")
    settings.cache_clear()


def registered(db, data):
    db.execute(
        "insert into ai_model (org_id, key, name, provider, version, purpose, risk_tier,"
        " is_active, approved_by, approved_at)"
        " values (%s,'claude-question-drafter','Question drafter','anthropic','1.0.0',"
        " 'question_generation','limited', true,%s, now())"
        " on conflict (org_id, key, version) do update set is_active=true",
        (data["org"], data["user"]),
    )



def bank_size(db, data) -> int:
    """The HTTP database is shared across this module; count only this org."""
    return db.execute(
        "select count(*) as n from interview_question where org_id=%s", (data["org"],)
    ).fetchone()["n"]


def reviews(db, data) -> list:
    return db.execute(
        "select action, agreed, rationale from human_review where org_id=%s"
        " order by reviewed_at",
        (data["org"],),
    ).fetchall()


ONE_QUESTION = [
    {
        "prompt": "Walk me through a system you designed.",
        "guidance": "Listen for the tradeoffs they name.",
        "rationale": "The role is mostly design work.",
        "tags": ["system design"],
    }
]


def disable(monkeypatch):
    """Explicit, not merely absent: a developer's .env must not flip this test."""
    from ats.config import settings

    monkeypatch.setenv("QUESTION_DRAFTING", "false")
    settings.cache_clear()


def test_drafting_is_off_until_switched_on(http, monkeypatch):
    client, db, data = http
    login(client, data)
    disable(monkeypatch)
    registered(db, data)

    refused = client.post(
        "/api/settings/question-bank/drafts", json={"job_id": str(data["job"]), "count": 2}
    )
    assert refused.status_code == 409
    assert "switched off" in refused.json()["detail"]


def test_drafting_refuses_an_unregistered_model(http, monkeypatch):
    client, db, data = http
    login(client, data)
    enable(monkeypatch)
    stub(monkeypatch, ONE_QUESTION)

    refused = client.post(
        "/api/settings/question-bank/drafts", json={"job_id": str(data["job"]), "count": 1}
    )
    assert refused.status_code == 409
    assert "AI register" in refused.json()["detail"]
    # Nothing was called, so nothing was logged.
    runs = db.execute(
        "select count(*) as n from model_run where org_id=%s", (data["org"],)
    ).fetchone()
    assert runs["n"] == 0


def test_a_draft_is_stored_against_the_run_that_produced_it(http, monkeypatch):
    client, db, data = http
    login(client, data)
    enable(monkeypatch)
    registered(db, data)
    stub(monkeypatch, ONE_QUESTION)

    created = client.post(
        "/api/settings/question-bank/drafts", json={"job_id": str(data["job"]), "count": 1}
    )
    assert created.status_code == 201, created.text
    assert len(created.json()["drafts"]) == 1

    # The draft is not in the bank.
    assert bank_size(db, data) == 0
    logged = db.execute(
        "select status, input_snapshot from model_run where id=%s",
        (created.json()["model_run_id"],),
    ).fetchone()
    assert logged["status"] == "succeeded"
    assert logged["input_snapshot"]["instruction"] == "stubbed"


def test_a_failed_model_is_logged_and_reported(http, monkeypatch):
    client, db, data = http
    login(client, data)
    enable(monkeypatch)
    registered(db, data)
    stub(monkeypatch, [], status="failed", error="RateLimitError: slow down")

    failed = client.post(
        "/api/settings/question-bank/drafts", json={"job_id": str(data["job"]), "count": 1}
    )
    assert failed.status_code == 502
    assert "slow down" in failed.json()["detail"]
    # The failure is part of the record, not swallowed.
    assert db.execute(
        "select count(*) as n from model_run where status='failed' and org_id=%s",
        (data["org"],),
    ).fetchone()["n"] == 1


def test_approving_a_draft_unchanged_records_an_acceptance(http, monkeypatch):
    client, db, data = http
    login(client, data)
    enable(monkeypatch)
    registered(db, data)
    stub(monkeypatch, ONE_QUESTION)
    draft = client.post(
        "/api/settings/question-bank/drafts", json={"job_id": str(data["job"]), "count": 1}
    ).json()["drafts"][0]

    approved = client.post(f"/api/settings/question-bank/drafts/{draft['id']}/approve", json={})
    assert approved.status_code == 201, approved.text

    question = db.execute(
        "select prompt, guidance from interview_question where id=%s",
        (approved.json()["id"],),
    ).fetchone()
    assert question["prompt"] == "Walk me through a system you designed."
    assert question["guidance"] == "Listen for the tradeoffs they name."

    recorded = reviews(db, data)[0]
    assert recorded["action"] == "accepted"
    assert recorded["agreed"] is True


def test_approving_with_edits_records_an_override(http, monkeypatch):
    client, db, data = http
    login(client, data)
    enable(monkeypatch)
    registered(db, data)
    stub(monkeypatch, ONE_QUESTION)
    draft = client.post(
        "/api/settings/question-bank/drafts", json={"job_id": str(data["job"]), "count": 1}
    ).json()["drafts"][0]

    approved = client.post(
        f"/api/settings/question-bank/drafts/{draft['id']}/approve",
        json={"prompt": "Walk me through a system you scaled."},
    )
    assert approved.status_code == 201, approved.text

    question = db.execute(
        "select prompt from interview_question where id=%s", (approved.json()["id"],)
    ).fetchone()
    assert question["prompt"] == "Walk me through a system you scaled."

    recorded = reviews(db, data)[0]
    assert recorded["action"] == "overridden"
    assert recorded["agreed"] is False
    assert recorded["rationale"]


def test_discarding_records_the_reason_and_writes_no_question(http, monkeypatch):
    client, db, data = http
    login(client, data)
    enable(monkeypatch)
    registered(db, data)
    stub(monkeypatch, ONE_QUESTION)
    draft = client.post(
        "/api/settings/question-bank/drafts", json={"job_id": str(data["job"]), "count": 1}
    ).json()["drafts"][0]

    discarded = client.post(
        f"/api/settings/question-bank/drafts/{draft['id']}/discard",
        json={"note": "Too close to a question we already ask."},
    )
    assert discarded.status_code == 200, discarded.text

    assert bank_size(db, data) == 0
    recorded = reviews(db, data)[0]
    assert recorded["action"] == "overridden"
    assert "already ask" in recorded["rationale"]


def test_a_draft_is_decided_once(http, monkeypatch):
    client, db, data = http
    login(client, data)
    enable(monkeypatch)
    registered(db, data)
    stub(monkeypatch, ONE_QUESTION)
    draft = client.post(
        "/api/settings/question-bank/drafts", json={"job_id": str(data["job"]), "count": 1}
    ).json()["drafts"][0]
    client.post(f"/api/settings/question-bank/drafts/{draft['id']}/approve", json={})

    again = client.post(f"/api/settings/question-bank/drafts/{draft['id']}/approve", json={})
    assert again.status_code == 404
    assert bank_size(db, data) == 1


def test_discarding_needs_a_reason(http, monkeypatch):
    client, db, data = http
    login(client, data)
    enable(monkeypatch)
    registered(db, data)
    stub(monkeypatch, ONE_QUESTION)
    draft = client.post(
        "/api/settings/question-bank/drafts", json={"job_id": str(data["job"]), "count": 1}
    ).json()["drafts"][0]

    refused = client.post(
        f"/api/settings/question-bank/drafts/{draft['id']}/discard", json={"note": "   "}
    )
    assert refused.status_code == 422


def test_a_recruiter_cannot_draft(http, monkeypatch):
    client, db, data = http
    enable(monkeypatch)
    registered(db, data)
    email = uuid.uuid4().hex + "@example.test"
    add_member(db, data["org"], "recruiter", email)
    client.post("/api/auth/login", json={"email": email, "password": PASSWORD})

    refused = client.post(
        "/api/settings/question-bank/drafts", json={"job_id": str(data["job"]), "count": 1}
    )
    assert refused.status_code == 403
    assert client.get("/api/settings/question-bank/drafts").status_code == 403


def test_pending_drafts_are_listed_with_their_job(http, monkeypatch):
    client, db, data = http
    login(client, data)
    enable(monkeypatch)
    registered(db, data)
    stub(monkeypatch, ONE_QUESTION)
    client.post(
        "/api/settings/question-bank/drafts", json={"job_id": str(data["job"]), "count": 1}
    )

    listed = client.get("/api/settings/question-bank/drafts").json()
    assert listed["enabled"] is True
    assert len(listed["drafts"]) == 1
    assert listed["drafts"][0]["job_title"] == "Engineer"
    assert listed["drafts"][0]["rationale"] == "The role is mostly design work."


def test_a_switched_on_drafter_without_a_key_says_so_before_anyone_tries(http, monkeypatch):
    from ats.config import settings
    from ats.core.model_errors import NO_KEY

    client, db, data = http
    login(client, data)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

    monkeypatch.setenv("QUESTION_DRAFTING", "false")
    settings.cache_clear()
    monkeypatch.setattr(settings(), "anthropic_api_key", None)
    off = client.get("/api/settings/question-bank/drafts").json()
    assert off["enabled"] is False
    assert off["problem"] is None

    enable(monkeypatch)
    monkeypatch.setattr(settings(), "anthropic_api_key", None)
    assert client.get("/api/settings/question-bank/drafts").json()["problem"] == NO_KEY

    monkeypatch.setattr(settings(), "anthropic_api_key", "sk-test")
    assert client.get("/api/settings/question-bank/drafts").json()["problem"] is None
