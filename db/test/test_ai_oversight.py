"""The AI register and human review: database guarantees and the HTTP surface."""

from __future__ import annotations

import uuid
from contextlib import contextmanager

import psycopg
import pytest
from conftest import one
from test_http import add_member, apply, login
from test_http import http as http
from test_spine import rejects
from test_spine import scored as scored

# ---------------------------------------------------------------------------
# Database guarantees
# ---------------------------------------------------------------------------


@contextmanager
def acting_as(conn, org_id, user_id):
    """Drop to ats_app with a tenant and user, undone when the block exits."""
    with conn.transaction(force_rollback=True):
        conn.execute('set local role "ats_app"')
        conn.execute(
            "select set_config('ats.org_id',%s,true), set_config('ats.user_id',%s,true)",
            (str(org_id), str(user_id)),
        )
        yield conn


def member(conn, org_id, role):
    user = one(
        conn,
        "insert into app_user (email, full_name) values (%s, %s) returning id",
        (f"{uuid.uuid4().hex}@acme.test", role.title()),
    )
    conn.execute(
        "insert into membership (org_id, user_id, role) values (%s,%s,%s)",
        (org_id, user["id"], role),
    )
    return user["id"]


def test_a_model_that_has_run_keeps_its_risk_tier(conn, org, scored):
    conn.execute("update ai_model set name = 'Matcher v1' where id = %s", (scored["model"],))
    rejects(
        conn,
        "update ai_model set risk_tier = 'limited' where id = %s",
        (scored["model"],),
        "has recorded runs",
    )
    rejects(
        conn,
        "update ai_model set version = '1.1' where id = %s",
        (scored["model"],),
        "has recorded runs",
    )


def test_a_retired_model_stays_retired(conn, org, scored):
    conn.execute(
        "update ai_model set is_active = false, retired_at = now() where id = %s",
        (scored["model"],),
    )
    for change in ("is_active = true", "retired_at = null", "name = 'Renamed'"):
        rejects(
            conn,
            f"update ai_model set {change} where id = %s",
            (scored["model"],),
            "is retired",
        )


def test_a_model_cannot_be_registered_retired_and_active(conn, org):
    rejects(
        conn,
        "insert into ai_model (org_id, key, name, provider, version, purpose, is_active,"
        " approved_by, retired_at)"
        " values (%s,'m','M','internal','1','summarization',true,%s,now())",
        (org["org"], org["user"]),
        "ai_model_retired_inactive",
    )


def test_a_review_says_whether_the_reviewer_agreed(conn, org, scored):
    rejects(
        conn,
        "insert into human_review (org_id, model_run_id, reviewer_id, action, agreed)"
        " values (%s,%s,%s,'accepted',false)",
        (org["org"], scored["run"], org["user"]),
        "human_review_agreement",
    )


def test_a_review_cannot_be_rewritten(conn, org, scored):
    review = one(
        conn,
        "insert into human_review (org_id, model_run_id, reviewer_id, action, agreed)"
        " values (%s,%s,%s,'accepted',true) returning id",
        (org["org"], scored["run"], org["user"]),
    )
    rejects(
        conn,
        "update human_review set action = 'overridden', agreed = false, rationale = 'x'"
        " where id = %s",
        (review["id"],),
        "append-only",
    )


def test_an_overriding_review_cannot_authorize_the_system(conn, org, scored):
    review = one(
        conn,
        "insert into human_review (org_id, model_run_id, reviewer_id, action, agreed, rationale)"
        " values (%s,%s,%s,'overridden',false,'The evidence misreads the CV.') returning id",
        (org["org"], scored["run"], org["user"]),
    )
    rejects(
        conn,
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
        "did not accept the output",
    )
    # The reviewer's own decision, linked to what they overrode, is fine.
    next_stage = org["stages"][3]["id"]
    conn.execute(
        "insert into decision (org_id, application_id, decision_type, from_stage_id,"
        " to_stage_id, actor_kind, actor_user_id, model_run_id, human_review_id)"
        " values (%s,%s,'advance',%s,%s,'user',%s,%s,%s)",
        (
            org["org"],
            org["application"],
            scored["screen"],
            next_stage,
            org["user"],
            scored["run"],
            review["id"],
        ),
    )


def test_a_run_cannot_drive_a_decision_on_another_application(conn, org, scored):
    other = one(
        conn,
        "insert into candidate (org_id, first_name) values (%s,'Grace') returning id",
        (org["org"],),
    )
    application = one(
        conn,
        "insert into application (org_id, candidate_id, job_id) values (%s,%s,%s) returning id",
        (org["org"], other["id"], org["job"]),
    )
    rejects(
        conn,
        "insert into decision (org_id, application_id, decision_type, to_stage_id,"
        " actor_kind, actor_user_id, model_run_id)"
        " values (%s,%s,'apply',%s,'user',%s,%s)",
        (org["org"], application["id"], org["stages"][0]["id"], org["user"], scored["run"]),
        "was not run on application",
    )


def test_a_failed_run_cannot_drive_an_automated_decision(conn, org, scored):
    failed = one(
        conn,
        "insert into model_run (org_id, ai_model_id, application_id, status)"
        " values (%s,%s,%s,'failed') returning id",
        (org["org"], scored["model"], org["application"]),
    )
    rejects(
        conn,
        "insert into decision (org_id, application_id, decision_type, from_stage_id,"
        " reason_code_id, actor_kind, is_automated, model_run_id)"
        " values (%s,%s,'reject',%s,%s,'system',true,%s)",
        (org["org"], org["application"], scored["screen"], scored["reason"], failed["id"]),
        "did not succeed",
    )


def test_runs_and_explanations_are_as_private_as_the_application(conn, org, scored):
    interviewer = member(conn, org["org"], "interviewer")
    admin = member(conn, org["org"], "admin")

    with acting_as(conn, org["org"], interviewer) as c:
        assert c.execute("select id from model_run").fetchall() == []
        assert c.execute("select id from score_component").fetchall() == []

    with acting_as(conn, org["org"], admin) as c:
        assert len(c.execute("select id from model_run").fetchall()) == 1
        assert len(c.execute("select id from score_component").fetchall()) == 3

    # The recruiter created the job, so can see and review what ran on it.
    with acting_as(conn, org["org"], org["user"]) as c:
        assert len(c.execute("select id from score_component").fetchall()) == 3


def test_only_someone_who_could_decide_may_review_and_only_as_themselves(conn, org, scored):
    interviewer = member(conn, org["org"], "interviewer")
    insert = (
        "insert into human_review (org_id, model_run_id, reviewer_id, action, agreed)"
        " values (%s,%s,%s,'accepted',true)"
    )

    with acting_as(conn, org["org"], interviewer) as c:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute(insert, (org["org"], scored["run"], interviewer))

    with acting_as(conn, org["org"], org["user"]) as c:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute(insert, (org["org"], scored["run"], interviewer))

    with acting_as(conn, org["org"], org["user"]) as c:
        c.execute(insert, (org["org"], scored["run"], org["user"]))
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("delete from human_review")


def test_only_administrators_change_the_register_and_approvals_are_signed(conn, org):
    admin = member(conn, org["org"], "admin")
    insert = (
        "insert into ai_model (org_id, key, name, provider, version, purpose, is_active,"
        " approved_by) values (%s,'m','Model','internal','1','summarization',%s,%s)"
        " returning approved_by, approved_at"
    )

    with acting_as(conn, org["org"], org["user"]) as c:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute(insert, (org["org"], False, None))

    # Naming someone else as the approver is overwritten with the signer.
    with acting_as(conn, org["org"], admin) as c:
        row = c.execute(insert, (org["org"], True, org["user"])).fetchone()
        assert row["approved_by"] == admin and row["approved_at"] is not None
        c.execute("update ai_model set approved_by = %s where key = 'm'", (org["user"],))
        assert (
            c.execute("select approved_by from ai_model where key='m'").fetchone()["approved_by"]
            == admin
        )
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("delete from ai_model where key = 'm'")


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------


def scored_application(db, data, application, tier="high"):
    """A registered, approved model that has scored an application."""
    model = db.execute(
        "insert into ai_model(org_id,key,name,provider,version,purpose,risk_tier,is_active,"
        "approved_by,approved_at) values(%s,%s,'Matcher','internal','1.0','match_score',%s,"
        "true,%s,now()) returning id",
        (data["org"], "match-" + uuid.uuid4().hex[:8], tier, data["user"]),
    ).fetchone()["id"]
    run = db.execute(
        "insert into model_run(org_id,ai_model_id,application_id,status,score,output,finished_at)"
        " values(%s,%s,%s,'succeeded',0.31,'{\"verdict\":\"below_bar\"}',now()) returning id",
        (data["org"], model, application),
    ).fetchone()["id"]
    db.execute(
        "insert into score_component(org_id,model_run_id,factor_key,factor_label,weight,value,"
        "contribution,evidence,position) values"
        " (%(o)s,%(r)s,'skills','Required skills',0.6,0.4,0.24,'Kafka absent',1),"
        " (%(o)s,%(r)s,'years','Years of experience',0.4,0.2,0.08,'3 of 5 years',2)",
        {"o": data["org"], "r": run},
    )
    return model, run


def reason(db, data, code="stronger_pool"):
    return str(
        db.execute(
            "select id from reason_code where org_id=%s and code=%s", (data["org"], code)
        ).fetchone()["id"]
    )


def test_register_a_model_approve_suspend_and_retire_it(http):
    client, db, data = http
    login(client, data)
    body = {
        "key": "claude-opus-5",
        "name": "Candidate summary",
        "provider": "anthropic",
        "version": "2026-09",
        "purpose": "summarization",
        "risk_tier": "limited",
        "documentation_url": "https://example.test/model-card",
    }
    created = client.post("/api/ai/models", json=body)
    assert created.status_code == 201, created.text
    model = created.json()
    assert model["status"] == "draft" and model["approved_by_name"] is None
    assert client.post("/api/ai/models", json=body).status_code == 409
    assert client.post("/api/ai/models", json={**body, "key": " "}).status_code == 422
    assert (
        client.post(
            "/api/ai/models", json={**body, "version": "x", "documentation_url": "javascript:x"}
        ).status_code
        == 422
    )

    actions = f"/api/ai/models/{model['id']}/actions"
    approved = client.post(actions, json={"action": "approve"}).json()
    assert approved["status"] == "active" and approved["approved_by_name"] == "Owner"
    assert client.post(actions, json={"action": "suspend"}).json()["status"] == "suspended"
    edited = client.put(f"/api/ai/models/{model['id']}", json={**body, "risk_tier": "high"})
    assert edited.status_code == 200 and edited.json()["risk_tier"] == "high"
    assert client.post(actions, json={"action": "retire"}).json()["status"] == "retired"
    assert client.post(actions, json={"action": "approve"}).status_code == 409
    assert client.put(f"/api/ai/models/{model['id']}", json=body).status_code == 409
    assert any(m["id"] == model["id"] for m in client.get("/api/ai/models").json())

    db.execute("update membership set role='recruiter' where user_id=%s", (data["user"],))
    assert client.get("/api/ai/models").status_code == 403
    assert client.post("/api/ai/models", json={**body, "version": "2"}).status_code == 403


def test_a_model_that_has_run_cannot_be_redescribed_through_the_api(http):
    client, db, data = http
    application = apply(client, data)
    login(client, data)
    model, _ = scored_application(db, data, application)
    listed = next(m for m in client.get("/api/ai/models").json() if m["id"] == str(model))
    assert listed["runs"] == 1 and listed["awaiting_review"] == 1
    body = {k: listed[k] for k in ("key", "name", "provider", "version", "purpose")}
    downgraded = client.put(f"/api/ai/models/{model}", json={**body, "risk_tier": "minimal"})
    assert downgraded.status_code == 409
    renamed = client.put(f"/api/ai/models/{model}", json={**body, "name": "Matcher (legacy)"})
    assert renamed.status_code == 200 and renamed.json()["risk_tier"] == "high"


def test_accepting_a_high_risk_output_records_the_automated_decision(http):
    client, db, data = http
    application = apply(client, data)
    login(client, data)
    model, run = scored_application(db, data, application)

    queue = client.get("/api/ai/reviews").json()
    item = next(i for i in queue if i["model_run_id"] == str(run))
    assert item["can_review"] and item["candidate_name"] == "Ada Lovelace"
    detail = client.get(f"/api/ai/runs/{run}").json()
    assert [f["factor_key"] for f in detail["factors"]] == ["skills", "years"]
    assert detail["output"] == {"verdict": "below_bar"}

    url = f"/api/ai/runs/{run}/reviews"
    missing = client.post(url, json={"action": "overridden"})
    assert missing.status_code == 422 and missing.json()["detail"]["code"] == "rationale_required"
    ignored = client.post(
        url, json={"action": "ignored", "decision": {"type": "reject", "reason_code_id": None}}
    )
    assert ignored.status_code == 422

    # A refused decision takes the review down with it.
    refused = client.post(url, json={"action": "accepted", "decision": {"type": "reject"}})
    assert refused.status_code == 422 and refused.json()["detail"]["code"] == "reason_required"
    assert (
        db.execute("select count(*) n from human_review where model_run_id=%s", (run,)).fetchone()[
            "n"
        ]
        == 0
    )

    done = client.post(
        url,
        json={
            "action": "accepted",
            "rationale": "Checked the CV: Kafka experience is absent.",
            "decision": {"type": "reject", "reason_code_id": reason(db, data)},
        },
    )
    assert done.status_code == 201, done.text
    assert done.json()["decision"]["status"] == "rejected"
    decision = db.execute(
        "select is_automated, actor_kind, model_run_id, human_review_id from decision where id=%s",
        (done.json()["decision"]["decision_id"],),
    ).fetchone()
    assert decision["is_automated"] and decision["actor_kind"] == "system"
    assert str(decision["human_review_id"]) == done.json()["review_id"]

    assert client.post(url, json={"action": "accepted"}).status_code == 409
    assert all(i["model_run_id"] != str(run) for i in client.get("/api/ai/reviews").json())
    reviewed = client.get("/api/ai/reviews?state=reviewed").json()
    assert any(i["model_run_id"] == str(run) and i["decided"] for i in reviewed)
    history = client.get(f"/api/applications/{application}/history").json()
    assert history[-1]["model_run_id"] == str(run)
    register = next(m for m in client.get("/api/ai/models").json() if m["id"] == str(model))
    assert register["reviews"] == 1 and register["awaiting_review"] == 0


def test_overriding_records_the_reviewers_own_decision(http):
    client, db, data = http
    application = apply(client, data)
    login(client, data)
    model, run = scored_application(db, data, application)
    stages = db.execute(
        "select id from job_stage where job_id=%s order by position", (data["job"],)
    ).fetchall()
    response = client.post(
        f"/api/ai/runs/{run}/reviews",
        json={
            "action": "overridden",
            "rationale": "The model missed five years at a streaming company.",
            "decision": {"type": "advance", "to_stage_id": str(stages[1]["id"])},
        },
    )
    assert response.status_code == 201, response.text
    decision = db.execute(
        "select is_automated, actor_user_id, model_run_id from decision where id=%s",
        (response.json()["decision"]["decision_id"],),
    ).fetchone()
    assert not decision["is_automated"] and decision["actor_user_id"] == data["user"]
    assert decision["model_run_id"] == run
    register = next(m for m in client.get("/api/ai/models").json() if m["id"] == str(model))
    assert register["overrides"] == 1


def test_reviewing_follows_access_to_the_application(http):
    client, db, data = http
    application = apply(client, data)
    _, run = scored_application(db, data, application)
    interviewer = add_member(db, data["org"], "interviewer", uuid.uuid4().hex + "@example.test")
    email = db.execute("select email from app_user where id=%s", (interviewer,)).fetchone()["email"]

    login(client, {**data, "email": email})
    assert client.get("/api/ai/reviews").json() == []
    assert client.get(f"/api/ai/runs/{run}").status_code == 404
    assert (
        client.post(f"/api/ai/runs/{run}/reviews", json={"action": "accepted"}).status_code == 404
    )

    # An assigned panel member can see this applicant's output but not act on it.
    from test_overview import book

    book(db, data, application, interviewer, when="1 day")
    queue = client.get("/api/ai/reviews").json()
    assert [i["can_review"] for i in queue if i["model_run_id"] == str(run)] == [False]
    assert (
        client.post(f"/api/ai/runs/{run}/reviews", json={"action": "accepted"}).status_code == 403
    )
