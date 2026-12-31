"""Erasure, retention and data requests: the database guarantees."""

from __future__ import annotations

import uuid

import psycopg
import pytest
from conftest import one
from test_ai_oversight import acting_as, member
from test_spine import rejects

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def backdate(conn, application, days):
    """Move an application's clock into the past, which no decision can do."""
    conn.execute("set local session_replication_role = replica")
    conn.execute(
        "update application set closed_at = coalesce(closed_at, now()) - make_interval(days => %s),"
        " last_activity_at = last_activity_at - make_interval(days => %s) where id = %s",
        (days, days, application),
    )
    conn.execute("set local session_replication_role = origin")


@pytest.fixture
def person(conn, org):
    """A candidate with personal data in every place erasure has to reach."""
    o, c, a, u = org["org"], org["candidate"], org["application"], org["user"]
    stage = org["stages"][1]["id"]
    conn.execute(
        "insert into decision (org_id, application_id, decision_type, to_stage_id, note,"
        " actor_kind, actor_user_id) values (%s,%s,'apply',%s,'Ada called about this',"
        " 'user',%s)",
        (o, a, stage, u),
    )
    conn.execute(
        "insert into candidate_email (org_id, candidate_id, email, is_primary)"
        " values (%s,%s,'ada@example.test',true)",
        (o, c),
    )
    conn.execute(
        "insert into candidate_phone (org_id, candidate_id, phone) values (%s,%s,'+441234')",
        (o, c),
    )
    conn.execute(
        "insert into candidate_link (org_id, candidate_id, kind, url)"
        " values (%s,%s,'github','https://github.com/ada')",
        (o, c),
    )
    conn.execute(
        "insert into candidate_work_experience (org_id, candidate_id, company, source)"
        " values (%s,%s,'Analytical Engines Ltd','recruiter')",
        (o, c),
    )
    conn.execute(
        "insert into note (org_id, candidate_id, body_md, author_id)"
        " values (%s,%s,'Lives near the office',%s)",
        (o, c, u),
    )
    doc = one(
        conn,
        "insert into document (org_id, candidate_id, kind, filename, storage_key, mime_type,"
        " byte_size, checksum_sha256, uploaded_by)"
        " values (%s,%s,'resume','ada.pdf',%s,'application/pdf',10,%s,%s) returning id,"
        " storage_key",
        (o, c, f"{o}/aa/{uuid.uuid4().hex}.pdf", "a" * 64, u),
    )
    conversation = one(
        conn,
        "insert into conversation (org_id, candidate_id, subject) values (%s,%s,'Your application')"
        " returning id",
        (o, c),
    )
    conn.execute(
        "insert into message (org_id, conversation_id, direction, status, sent_by, from_address,"
        " to_addresses, subject, body_text) values (%s,%s,'outbound','queued',%s,"
        " 'jobs@acme.test', array['ada@example.test'], 'Hello Ada', 'Dear Ada')",
        (o, conversation["id"], u),
    )
    model = one(
        conn,
        "insert into ai_model (org_id, key, name, provider, version, purpose, risk_tier,"
        " is_active, approved_by, approved_at) values (%s,'m','M','internal','1',"
        " 'match_score','high',true,%s,now()) returning id",
        (o, u),
    )
    run = one(
        conn,
        "insert into model_run (org_id, ai_model_id, application_id, document_id, status,"
        " output, input_snapshot) values (%s,%s,%s,%s,'succeeded','{\"name\":\"Ada\"}',"
        ' \'{"cv":"Ada Lovelace"}\') returning id',
        (o, model["id"], a, doc["id"]),
    )
    conn.execute(
        "insert into score_component (org_id, model_run_id, factor_key, factor_label, weight,"
        " value, contribution, evidence) values (%s,%s,'k','K',1,1,1,'Ada wrote engines')",
        (o, run["id"]),
    )
    conn.execute(
        "insert into human_review (org_id, model_run_id, reviewer_id, action, agreed, rationale)"
        " values (%s,%s,%s,'overridden',false,'Ada is stronger than scored')",
        (o, run["id"], u),
    )
    conn.execute(
        "insert into consent_record (org_id, candidate_id, purpose, granted, captured_via,"
        " ip_address, user_agent) values (%s,%s,'application_processing',true,'careers',"
        " '203.0.113.9','Firefox')",
        (o, c),
    )
    conn.execute(
        "insert into eeo_response (org_id, application_id, gender) values (%s,%s,'female')",
        (o, a),
    )
    conn.execute(
        "insert into interview (org_id, application_id, kind, title, location_text)"
        " values (%s,%s,'technical','Interview with Ada','Ada''s flat')",
        (o, a),
    )
    return {**org, "document": doc["id"], "storage_key": doc["storage_key"], "run": run["id"]}


def erase(conn, candidate, actor=None):
    return one(
        conn,
        "select erase_candidate_internal(%s, 'test', null, %s) as n",
        (candidate, actor),
    )["n"]


# ---------------------------------------------------------------------------
# Erasure
# ---------------------------------------------------------------------------


def test_erasure_removes_the_person_and_keeps_the_record_of_what_happened(conn, person):
    o, c, a = person["org"], person["candidate"], person["application"]
    assert erase(conn, c, person["user"]) == 1

    cand = one(conn, "select * from candidate where id = %s", (c,))
    assert cand["first_name"] is None and cand["last_name"] is None
    assert cand["redacted_at"] is not None
    for table in (
        "candidate_email",
        "candidate_phone",
        "candidate_link",
        "candidate_work_experience",
        "note",
    ):
        assert one(conn, f"select count(*) n from {table} where candidate_id = %s", (c,))["n"] == 0
    assert one(conn, "select count(*) n from eeo_response where application_id=%s", (a,))["n"] == 0
    assert one(conn, "select count(*) n from document where id=%s", (person["document"],))["n"] == 0
    assert (
        one(
            conn,
            "select count(*) n from storage_purge where storage_key=%s",
            (person["storage_key"],),
        )["n"]
        == 1
    )

    # The application is closed through the log, and the log survives without notes.
    assert one(conn, "select status from application where id = %s", (a,))["status"] == "withdrawn"
    decisions = conn.execute(
        "select decision_type, note, actor_kind from decision where application_id = %s"
        " order by occurred_at, id",
        (a,),
    ).fetchall()
    assert [d["decision_type"] for d in decisions] == ["apply", "withdraw"]
    assert all(d["note"] is None for d in decisions)
    assert decisions[-1]["actor_kind"] == "system"

    run = one(conn, "select * from model_run where id = %s", (person["run"],))
    assert run["output"] is None and run["input_snapshot"] is None and run["document_id"] is None
    assert (
        one(conn, "select evidence from score_component where model_run_id=%s", (person["run"],))[
            "evidence"
        ]
        is None
    )
    review = one(
        conn, "select action, rationale from human_review where model_run_id=%s", (person["run"],)
    )
    assert review == {"action": "overridden", "rationale": "[redacted]"}

    consent = one(conn, "select * from consent_record where candidate_id = %s", (c,))
    assert consent["granted"] and consent["ip_address"] is None and consent["user_agent"] is None

    message = one(
        conn,
        "select m.* from message m join conversation c on c.id = m.conversation_id"
        " where c.candidate_id = %s",
        (c,),
    )
    assert message["body_text"] is None and message["to_addresses"] == ["[redacted]"]
    assert message["status"] == "failed"
    assert one(
        conn, "select title, location_text from interview where application_id=%s", (a,)
    ) == {"title": "Interview", "location_text": None}

    audit = one(
        conn,
        "select actor_kind, after from audit_log where entity_type='candidate' and entity_id=%s"
        " and action='erase'",
        (c,),
    )
    assert audit["actor_kind"] == "user" and audit["after"]["method"] == "anonymize"
    assert (
        one(conn, "select org_id from audit_log where entity_id=%s and action='erase'", (c,))[
            "org_id"
        ]
        == o
    )

    assert erase(conn, c) == 0


def test_erasure_reaches_every_record_merged_into_the_person(conn, org):
    loser = one(
        conn,
        "insert into candidate (org_id, first_name) values (%s,'Augusta') returning id",
        (org["org"],),
    )["id"]
    conn.execute(
        "insert into candidate_merge (org_id, winner_id, loser_id, loser_snapshot)"
        ' values (%s,%s,%s,\'{"first_name":"Augusta"}\')',
        (org["org"], org["candidate"], loser),
    )
    conn.execute("select set_config('ats.org_id', %s, true)", (str(org["org"]),))
    assert erase(conn, loser) == 2
    names = conn.execute(
        "select first_name, redacted_at from candidate where id = any(%s)",
        ([org["candidate"], loser],),
    ).fetchall()
    assert all(n["first_name"] is None and n["redacted_at"] is not None for n in names)
    assert (
        one(conn, "select loser_snapshot from candidate_merge where loser_id=%s", (loser,))[
            "loser_snapshot"
        ]
        == {}
    )


def test_append_only_records_admit_redaction_only_during_erasure(conn, person):
    rejects(
        conn,
        "update decision set note = null where application_id = %s",
        (person["application"],),
        "append-only",
    )
    conn.execute("select set_config('ats.erasure', 'on', true)")
    rejects(
        conn,
        "update decision set note = 'rewritten' where application_id = %s",
        (person["application"],),
        "may only be redacted",
    )
    rejects(
        conn,
        "update model_run set score = 1 where id = %s",
        (person["run"],),
        "append-only",
    )

    # The application role cannot take the same route, setting or not.
    with acting_as(conn, person["org"], person["user"]) as c:
        c.execute("select set_config('ats.erasure', 'on', true)")
        for statement, params in (
            ("update decision set note = null", ()),
            ("select erase_candidate_internal(%s,'x',null,null)", (person["candidate"],)),
        ):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                with c.transaction():
                    c.execute(statement, params)


def test_a_file_is_purged_only_while_nothing_refers_to_it(conn, person):
    other = one(
        conn,
        "insert into candidate (org_id, first_name) values (%s,'Grace') returning id",
        (person["org"],),
    )["id"]
    erase(conn, person["candidate"])
    # The same file uploaded again for someone else before the worker runs.
    twin = one(
        conn,
        "insert into document (org_id, candidate_id, kind, filename, storage_key, mime_type,"
        " byte_size, checksum_sha256) values (%s,%s,'resume','same.pdf',%s,'application/pdf',"
        " 10,%s) returning id",
        (person["org"], other, person["storage_key"], "a" * 64),
    )["id"]
    pending = conn.execute("select * from pending_storage_purges(100)").fetchall()
    assert all(p["storage_key"] != person["storage_key"] for p in pending)

    conn.execute("delete from document where id = %s", (twin,))
    pending = conn.execute("select * from pending_storage_purges(100)").fetchall()
    purge = next(p for p in pending if p["storage_key"] == person["storage_key"])
    conn.execute("select complete_storage_purge(%s)", (purge["id"],))
    assert (
        one(conn, "select purged_at from storage_purge where id=%s", (purge["id"],))["purged_at"]
        is not None
    )


# ---------------------------------------------------------------------------
# Data requests
# ---------------------------------------------------------------------------


def request(conn, org, kind="erasure", candidate=None):
    return one(
        conn,
        "insert into dsr_request (org_id, candidate_id, subject_email, kind, due_at)"
        " values (%s,%s,'ada@example.test',%s, now() + interval '1 month') returning id",
        (org["org"], candidate, kind),
    )["id"]


def test_an_erasure_request_is_completed_by_erasing(conn, person):
    admin = member(conn, person["org"], "admin")
    access = request(conn, person, "access", person["candidate"])
    unlinked = request(conn, person)
    linked = request(conn, person, candidate=person["candidate"])

    with acting_as(conn, person["org"], person["user"]) as c:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("select erase_candidate_for_request(%s)", (linked,))

    with acting_as(conn, person["org"], admin) as c:
        for target, message in ((access, "not an erasure"), (unlinked, "not linked")):
            with pytest.raises(psycopg.Error, match=message):
                with c.transaction():
                    c.execute("select erase_candidate_for_request(%s)", (target,))
        with pytest.raises(psycopg.Error, match="completed by carrying out"):
            with c.transaction():
                c.execute(
                    "update dsr_request set status='completed', completed_at=now() where id=%s",
                    (linked,),
                )
        c.execute("select erase_candidate_for_request(%s)", (linked,))
        done = c.execute("select * from dsr_request where id=%s", (linked,)).fetchone()
        assert done["status"] == "completed" and done["method"] == "anonymize"
        assert done["handled_by"] == admin
        with pytest.raises(psycopg.Error, match="closed"):
            with c.transaction():
                c.execute(
                    "update dsr_request set status='in_progress', completed_at=null where id=%s",
                    (linked,),
                )


def test_a_request_deadline_cannot_pass_three_months(conn, org):
    rejects(
        conn,
        "insert into dsr_request (org_id, subject_email, kind, due_at)"
        " values (%s,'a@example.test','access', now() + interval '4 months')",
        (org["org"],),
        "dsr_due_limit",
    )
    rid = request(conn, org, "access")
    rejects(
        conn,
        "update dsr_request set kind = 'erasure' where id = %s",
        (rid,),
        "are fixed",
    )


# ---------------------------------------------------------------------------
# Retention
# ---------------------------------------------------------------------------


def due(conn, org):
    return [
        r["candidate_id"]
        for r in conn.execute("select * from retention_due(%s)", (org["org"],)).fetchall()
    ]


def reject(conn, org, application, stage):
    reason = one(
        conn, "select id from reason_code where org_id=%s and code='stronger_pool'", (org["org"],)
    )["id"]
    conn.execute(
        "insert into decision (org_id, application_id, decision_type, to_stage_id, actor_kind,"
        " actor_user_id) values (%s,%s,'apply',%s,'user',%s)",
        (org["org"], application, stage, org["user"]),
    )
    conn.execute(
        "insert into decision (org_id, application_id, decision_type, reason_code_id,"
        " actor_kind, actor_user_id) values (%s,%s,'reject',%s,'user',%s)",
        (org["org"], application, reason, org["user"]),
    )


def test_a_person_is_due_only_when_every_application_is_past_its_period(conn, org):
    reject(conn, org, org["application"], org["stages"][0]["id"])
    assert org["candidate"] not in due(conn, org)
    backdate(conn, org["application"], 400)
    assert org["candidate"] in due(conn, org)

    other_job = one(
        conn,
        "insert into job (org_id, reference, title, status) values (%s,'X','X','open')"
        " returning id",
        (org["org"],),
    )["id"]
    one(
        conn,
        "insert into application (org_id, candidate_id, job_id) values (%s,%s,%s) returning id",
        (org["org"], org["candidate"], other_job),
    )
    assert org["candidate"] not in due(conn, org)


def test_talent_pool_consent_holds_the_clock_until_withdrawn(conn, org):
    reject(conn, org, org["application"], org["stages"][0]["id"])
    backdate(conn, org["application"], 400)
    record = (
        "insert into consent_record (org_id, candidate_id, purpose, granted, captured_via,"
        " occurred_at) values (%s,%s,'talent_pool',%s,'test', now() - make_interval(secs => %s))"
    )
    conn.execute(record, (org["org"], org["candidate"], True, 10))
    assert org["candidate"] not in due(conn, org)
    conn.execute(record, (org["org"], org["candidate"], False, 0))
    assert org["candidate"] in due(conn, org)


def test_prospects_and_inactive_policies(conn, org):
    prospect = one(
        conn,
        "insert into candidate (org_id, first_name, updated_at) values"
        " (%s,'Old', now() - interval '400 days') returning id",
        (org["org"],),
    )["id"]
    conn.execute("set local session_replication_role = replica")
    conn.execute(
        "update candidate set updated_at = now() - interval '400 days' where id=%s", (prospect,)
    )
    conn.execute("set local session_replication_role = origin")
    assert prospect in due(conn, org)
    conn.execute(
        "update retention_policy set is_active=false where org_id=%s and subject='prospect'",
        (org["org"],),
    )
    assert prospect not in due(conn, org)
    rejects(
        conn,
        "update retention_policy set method = 'hard_delete' where org_id = %s",
        (org["org"],),
        "retention_policy_anonymizes",
    )


def test_the_sweep_erases_only_where_enforcement_is_enabled(conn, org):
    reject(conn, org, org["application"], org["stages"][0]["id"])
    backdate(conn, org["application"], 400)
    swept = conn.execute("select * from retention_sweep(100)").fetchall()
    assert all(row["org_id"] != org["org"] for row in swept)
    assert (
        one(conn, "select redacted_at from candidate where id=%s", (org["candidate"],))[
            "redacted_at"
        ]
        is None
    )

    conn.execute("update organization set retention_auto_erase = true where id=%s", (org["org"],))
    swept = conn.execute("select * from retention_sweep(100)").fetchall()
    assert {"org_id": org["org"], "erased": 1} in swept
    assert (
        one(conn, "select redacted_at from candidate where id=%s", (org["candidate"],))[
            "redacted_at"
        ]
        is not None
    )


def test_retention_administration_needs_an_administrator(conn, org):
    with acting_as(conn, org["org"], org["user"]) as c:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("select * from retention_due_candidates()")


# ---------------------------------------------------------------------------
# Consent
# ---------------------------------------------------------------------------


def test_consent_is_as_private_as_the_candidate(conn, org):
    conn.execute(
        "insert into consent_record (org_id, candidate_id, purpose, granted, captured_via)"
        " values (%s,%s,'talent_pool',true,'careers')",
        (org["org"], org["candidate"]),
    )
    interviewer = member(conn, org["org"], "interviewer")
    insert = (
        "insert into consent_record (org_id, candidate_id, purpose, granted, captured_via)"
        " values (%s,%s,'talent_pool',false,'staff')"
    )
    with acting_as(conn, org["org"], interviewer) as c:
        assert c.execute("select id from consent_record").fetchall() == []
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute(insert, (org["org"], org["candidate"]))
    with acting_as(conn, org["org"], org["user"]) as c:
        c.execute(insert, (org["org"], org["candidate"]))
        assert len(c.execute("select id from consent_record").fetchall()) == 2
