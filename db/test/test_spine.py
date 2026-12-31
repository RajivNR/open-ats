"""Behavioural tests for the decision spine.

These assert the guarantees the schema is supposed to make, rather than that the
DDL parses.

    DATABASE_URL=postgres://postgres:...@localhost:5432/postgres pytest db/test

DATABASE_URL must point at a database the test user can create databases from;
each run builds a scratch database, applies every migration to it, and drops it
afterwards.

Note on the cost of this: under the TypeScript stack these tests ran against
Postgres compiled to WebAssembly, in-process, needing nothing started. Python
has no equivalent, so a real server is now required. ADR 0002 records that as a
deliberate trade rather than an oversight.
"""

from __future__ import annotations

import psycopg
import pytest
from conftest import one


def rejects(conn, sql: str, params: tuple, expected: str) -> None:
    """Assert a statement is refused, and refused for the expected reason."""
    with pytest.raises(psycopg.Error) as exc:
        with conn.transaction():  # savepoint, so the outer transaction survives
            conn.execute(sql, params)
    assert expected in str(exc.value), f"wrong error: {exc.value}"


# ---------------------------------------------------------------------------
# Defaults
# ---------------------------------------------------------------------------


def test_system_reason_codes_installed(conn, org):
    row = one(conn, "select count(*) n from reason_code where org_id = %s", (org["org"],))
    assert row["n"] == 21


def test_retention_policy_per_subject_type(conn, org):
    row = one(conn, "select count(*) n from retention_policy where org_id = %s", (org["org"],))
    assert row["n"] == 5


def test_pipeline_copied_onto_the_job(conn, org):
    assert len(org["stages"]) == 6


# ---------------------------------------------------------------------------
# The decision log drives application state
# ---------------------------------------------------------------------------


def _apply(conn, org, stage_id):
    conn.execute(
        "insert into decision (org_id, application_id, decision_type, to_stage_id,"
        " actor_kind, actor_user_id) values (%s,%s,'apply',%s,'user',%s)",
        (org["org"], org["application"], stage_id, org["user"]),
    )


def test_decision_sets_status_and_stage(conn, org):
    applied = org["stages"][0]["id"]
    _apply(conn, org, applied)

    state = one(
        conn,
        "select status, current_stage_id from application where id = %s",
        (org["application"],),
    )
    assert state["status"] == "active"
    assert state["current_stage_id"] == applied

    entry = one(
        conn,
        "select job_stage_id from application_stage_entry"
        " where application_id = %s and exited_at is null",
        (org["application"],),
    )
    assert entry["job_stage_id"] == applied


def test_advancing_closes_the_previous_stage_entry(conn, org):
    applied, review = org["stages"][0]["id"], org["stages"][1]["id"]
    _apply(conn, org, applied)
    conn.execute(
        "insert into decision (org_id, application_id, decision_type, from_stage_id,"
        " to_stage_id, actor_kind, actor_user_id) values (%s,%s,'advance',%s,%s,'user',%s)",
        (org["org"], org["application"], applied, review, org["user"]),
    )

    entries = conn.execute(
        "select exited_at from application_stage_entry where application_id = %s"
        " order by entered_at",
        (org["application"],),
    ).fetchall()
    assert len(entries) == 2
    assert entries[0]["exited_at"] is not None
    assert entries[1]["exited_at"] is None


def test_never_more_than_one_open_stage(conn, org):
    applied, review = org["stages"][0]["id"], org["stages"][1]["id"]
    _apply(conn, org, applied)
    conn.execute(
        "insert into decision (org_id, application_id, decision_type, from_stage_id,"
        " to_stage_id, actor_kind, actor_user_id) values (%s,%s,'advance',%s,%s,'user',%s)",
        (org["org"], org["application"], applied, review, org["user"]),
    )
    row = one(
        conn,
        "select count(*) n from application_stage_entry"
        " where application_id = %s and exited_at is null",
        (org["application"],),
    )
    assert row["n"] == 1


# ---------------------------------------------------------------------------
# The log is evidence
# ---------------------------------------------------------------------------


def test_a_decision_cannot_be_edited(conn, org):
    _apply(conn, org, org["stages"][0]["id"])
    rejects(
        conn,
        "update decision set note = 'rewritten' where application_id = %s",
        (org["application"],),
        "append-only",
    )


def test_a_decision_cannot_be_deleted(conn, org):
    _apply(conn, org, org["stages"][0]["id"])
    rejects(
        conn,
        "delete from decision where application_id = %s",
        (org["application"],),
        "append-only",
    )


def test_stage_history_cannot_be_deleted(conn, org):
    _apply(conn, org, org["stages"][0]["id"])
    rejects(
        conn,
        "delete from application_stage_entry where application_id = %s",
        (org["application"],),
        "retained history",
    )


# ---------------------------------------------------------------------------
# No negative outcome without a coded reason
# ---------------------------------------------------------------------------


def test_rejection_without_a_reason_code_is_refused(conn, org):
    review = org["stages"][1]["id"]
    _apply(conn, org, org["stages"][0]["id"])
    rejects(
        conn,
        "insert into decision (org_id, application_id, decision_type, from_stage_id,"
        " actor_kind, actor_user_id) values (%s,%s,'reject',%s,'user',%s)",
        (org["org"], org["application"], review, org["user"]),
        "decision_reason_required",
    )


def test_rejection_propagates_to_status_and_closes(conn, org):
    review = org["stages"][1]["id"]
    _apply(conn, org, org["stages"][0]["id"])
    reason = one(
        conn,
        "select id from reason_code where org_id = %s and code = 'stronger_pool'",
        (org["org"],),
    )
    conn.execute(
        "insert into decision (org_id, application_id, decision_type, from_stage_id,"
        " reason_code_id, actor_kind, actor_user_id) values (%s,%s,'reject',%s,%s,'user',%s)",
        (org["org"], org["application"], review, reason["id"], org["user"]),
    )
    state = one(
        conn, "select status, closed_at from application where id = %s", (org["application"],)
    )
    assert state["status"] == "rejected"
    assert state["closed_at"] is not None


# ---------------------------------------------------------------------------
# High-risk automation requires recorded oversight
# ---------------------------------------------------------------------------


@pytest.fixture
def scored(conn, org) -> dict:
    """An application carrying a completed high-risk model run with components."""
    screen = org["stages"][2]["id"]
    _apply(conn, org, screen)

    model = one(
        conn,
        "insert into ai_model (org_id, key, name, provider, version, purpose, risk_tier,"
        " is_active, approved_by, approved_at)"
        " values (%s,'match','Matcher','internal','1.0','match_score','high',true,%s, now())"
        " returning id",
        (org["org"], org["user"]),
    )
    run = one(
        conn,
        "insert into model_run (org_id, ai_model_id, application_id, status, score, output,"
        " finished_at) values (%s,%s,%s,'succeeded',0.31,'{\"verdict\":\"below_bar\"}'::jsonb,"
        " now()) returning id",
        (org["org"], model["id"], org["application"]),
    )
    conn.execute(
        "insert into score_component (org_id, model_run_id, factor_key, factor_label, weight,"
        " value, contribution, evidence, position) values"
        " (%(o)s,%(r)s,'years_experience','Years of experience',0.4,0.25,0.10,"
        "  '3 years listed, 5 required',1),"
        " (%(o)s,%(r)s,'required_skills','Required skills',0.4,0.50,0.20,"
        "  'Go and Kubernetes present, Kafka absent',2),"
        " (%(o)s,%(r)s,'domain','Domain experience',0.2,0.05,0.01,"
        "  'No payments experience found',3)",
        {"o": org["org"], "r": run["id"]},
    )
    reason = one(
        conn,
        "select id from reason_code where org_id = %s and code = 'stronger_pool'",
        (org["org"],),
    )
    return {"model": model["id"], "run": run["id"], "reason": reason["id"], "screen": screen}


def test_an_unapproved_model_cannot_be_activated(conn, org):
    rejects(
        conn,
        "insert into ai_model (org_id, key, name, provider, version, purpose, is_active)"
        " values (%s,'match','Matcher','internal','1.0','match_score',true)",
        (org["org"],),
        "ai_model_activation",
    )


def test_automated_decision_without_a_model_run_is_refused(conn, org, scored):
    rejects(
        conn,
        "insert into decision (org_id, application_id, decision_type, reason_code_id,"
        " actor_kind, is_automated) values (%s,%s,'reject',%s,'system',true)",
        (org["org"], org["application"], scored["reason"]),
        "decision_automated_has_run",
    )


def test_high_risk_decision_without_human_review_is_refused(conn, org, scored):
    rejects(
        conn,
        "insert into decision (org_id, application_id, decision_type, reason_code_id,"
        " actor_kind, is_automated, model_run_id) values (%s,%s,'reject',%s,'system',true,%s)",
        (org["org"], org["application"], scored["reason"], scored["run"]),
        "EU AI Act Art. 14",
    )


def test_a_review_of_a_different_run_does_not_satisfy_the_requirement(conn, org, scored):
    other = one(
        conn,
        "insert into model_run (org_id, ai_model_id, status) values (%s,%s,'succeeded')"
        " returning id",
        (org["org"], scored["model"]),
    )
    mismatched = one(
        conn,
        "insert into human_review (org_id, model_run_id, reviewer_id, action, agreed)"
        " values (%s,%s,%s,'accepted',true) returning id",
        (org["org"], other["id"], org["user"]),
    )
    rejects(
        conn,
        "insert into decision (org_id, application_id, decision_type, reason_code_id,"
        " actor_kind, is_automated, model_run_id, human_review_id)"
        " values (%s,%s,'reject',%s,'system',true,%s,%s)",
        (org["org"], org["application"], scored["reason"], scored["run"], mismatched["id"]),
        "does not review model_run",
    )


def test_an_override_must_state_a_rationale(conn, org, scored):
    rejects(
        conn,
        "insert into human_review (org_id, model_run_id, reviewer_id, action, agreed)"
        " values (%s,%s,%s,'overridden',false)",
        (org["org"], scored["run"], org["user"]),
        "human_review_override_reason",
    )


def test_the_decision_succeeds_once_oversight_is_recorded(conn, org, scored):
    review = one(
        conn,
        "insert into human_review (org_id, model_run_id, reviewer_id, action, agreed, rationale)"
        " values (%s,%s,%s,'accepted',true,'Confirmed the missing requirement.') returning id",
        (org["org"], scored["run"], org["user"]),
    )
    conn.execute(
        "insert into decision (org_id, application_id, decision_type, from_stage_id,"
        " reason_code_id, actor_kind, is_automated, model_run_id, human_review_id)"
        " values (%s,%s,'reject',%s,%s,'system',true,%s,%s)",
        (
            org["org"],
            org["application"],
            scored["screen"],
            scored["reason"],
            scored["run"],
            review["id"],
        ),
    )
    state = one(conn, "select status from application where id = %s", (org["application"],))
    assert state["status"] == "rejected"


def test_a_model_run_cannot_be_rewritten_after_the_fact(conn, org, scored):
    rejects(
        conn,
        "update model_run set score = 0.99 where id = %s",
        (scored["run"],),
        "append-only",
    )


# ---------------------------------------------------------------------------
# Reports come from the log, not from an export
# ---------------------------------------------------------------------------


def test_the_ai_decision_register_carries_the_explanation(conn, org, scored):
    review = one(
        conn,
        "insert into human_review (org_id, model_run_id, reviewer_id, action, agreed, rationale)"
        " values (%s,%s,%s,'accepted',true,'Confirmed.') returning id",
        (org["org"], scored["run"], org["user"]),
    )
    conn.execute(
        "insert into decision (org_id, application_id, decision_type, from_stage_id,"
        " reason_code_id, actor_kind, is_automated, model_run_id, human_review_id)"
        " values (%s,%s,'reject',%s,%s,'system',true,%s,%s)",
        (
            org["org"],
            org["application"],
            scored["screen"],
            scored["reason"],
            scored["run"],
            review["id"],
        ),
    )
    row = one(
        conn,
        "select explanation_factors, human_reviewed, risk_tier from v_ai_decision_register"
        " where application_id = %s",
        (org["application"],),
    )
    assert row["explanation_factors"] == 3
    assert row["human_reviewed"] is True
    assert row["risk_tier"] == "high"


def test_time_in_stage_is_queryable_without_an_export(conn, org):
    applied, review = org["stages"][0]["id"], org["stages"][1]["id"]
    _apply(conn, org, applied)
    conn.execute(
        "insert into decision (org_id, application_id, decision_type, from_stage_id,"
        " to_stage_id, actor_kind, actor_user_id) values (%s,%s,'advance',%s,%s,'user',%s)",
        (org["org"], org["application"], applied, review, org["user"]),
    )
    row = one(
        conn,
        "select count(*) n from v_stage_duration where application_id = %s",
        (org["application"],),
    )
    assert row["n"] == 2


def test_closed_applications_leave_the_live_board(conn, org):
    review = org["stages"][1]["id"]
    _apply(conn, org, org["stages"][0]["id"])
    reason = one(
        conn,
        "select id from reason_code where org_id = %s and code = 'stronger_pool'",
        (org["org"],),
    )
    conn.execute(
        "insert into decision (org_id, application_id, decision_type, from_stage_id,"
        " reason_code_id, actor_kind, actor_user_id) values (%s,%s,'reject',%s,%s,'user',%s)",
        (org["org"], org["application"], review, reason["id"], org["user"]),
    )
    rows = conn.execute(
        "select 1 from v_pipeline_current where job_id = %s", (org["job"],)
    ).fetchall()
    assert rows == []


def test_a_job_cannot_be_created_without_a_pipeline(conn, org):
    """Migration 0018 refuses rather than create a requisition nobody can apply to."""
    conn.execute("update pipeline_template set is_default = false, is_active = false")
    rejects(
        conn,
        "insert into job (org_id, reference, title, status) values (%s,'ENG-999','Doomed','draft')",
        (org["org"],),
        "would have no stages",
    )


def test_a_new_job_gets_its_stages_automatically(conn, org):
    """The guarantee: any path that creates a job gets a usable one."""
    job = one(
        conn,
        "insert into job (org_id, reference, title, status)"
        " values (%s,'ENG-500','Fresh','draft') returning id",
        (org["org"],),
    )
    stages = conn.execute(
        "select name from job_stage where job_id = %s order by position", (job["id"],)
    ).fetchall()
    assert [s["name"] for s in stages] == [
        "Applied",
        "Review",
        "Screen",
        "Interview",
        "Offer",
        "Hired",
    ]
    # And the template it came from is recorded even though none was named.
    row = one(conn, "select pipeline_template_id from job where id = %s", (job["id"],))
    assert row["pipeline_template_id"] is not None


def test_application_cannot_be_inserted_with_fabricated_hired_state(conn, org):
    rejects(
        conn,
        "insert into application(org_id,candidate_id,job_id,status) values(%s,%s,%s,'hired')",
        (org["org"], org["candidate"], org["job"]),
        "through a decision",
    )


def test_application_history_cannot_be_transferred_to_another_candidate(conn, org):
    other = one(
        conn,
        "insert into candidate(org_id,first_name) values(%s,'Other') returning id",
        (org["org"],),
    )
    rejects(
        conn,
        "update application set candidate_id=%s where id=%s",
        (other["id"], org["application"]),
        "ownership cannot be changed",
    )
