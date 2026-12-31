"""Data requests, retention and consent over HTTP, with committed transactions."""

from __future__ import annotations

import datetime as dt
import os

from test_http import PASSWORD, add_member, apply, login
from test_http import http as http


def applicant_with_cv(client, db, data):
    draft = client.post(
        f"/api/careers/{data['slug']}/draft",
        files={"file": ("cv.txt", b"Ada Lovelace\nada@example.test\nPython\n", "text/plain")},
    )
    assert draft.status_code == 201, draft.text
    application = apply(client, data, draft.json()["draft_token"])
    row = db.execute(
        "select a.candidate_id, d.storage_key from application a"
        " join document d on d.candidate_id = a.candidate_id where a.id=%s",
        (application,),
    ).fetchone()
    return application, row["candidate_id"], row["storage_key"]


def test_an_access_request_is_linked_exported_and_closed(http):
    client, db, data = http
    application, candidate, _ = applicant_with_cv(client, db, data)
    login(client, data)

    created = client.post(
        "/api/privacy/requests",
        json={"subject_email": "ADA@example.test", "kind": "access", "notes": "By email"},
    )
    assert created.status_code == 201, created.text
    request = created.json()
    assert request["status"] == "received" and 27 <= request["days_remaining"] <= 32
    assert [m["candidate_id"] for m in request["matches"]] == [str(candidate)]

    base = f"/api/privacy/requests/{request['id']}"
    assert client.get(base + "/export").status_code == 409
    linked = client.patch(base, json={"candidate_id": str(candidate), "status": "verifying"})
    assert linked.status_code == 200 and linked.json()["candidate_name"] == "Ada Lovelace"

    exported = client.get(base + "/export")
    assert exported.status_code == 200
    assert "attachment" in exported.headers["content-disposition"]
    body = exported.json()["data"]
    assert body["emails"] == [{"email": "ada@example.test", "is_primary": True}]
    assert body["applications"][0]["job_title"] == "Engineer"
    assert {c["purpose"] for c in body["consent"]} >= {"application_processing"}
    assert body["documents"][0]["filename"] == "cv.txt"

    done = client.patch(base, json={"status": "completed"})
    assert done.status_code == 200 and done.json()["completed_at"] is not None
    assert client.patch(base, json={"status": "in_progress"}).status_code == 409
    assert client.patch(base, json={"notes": "Sent by post"}).status_code == 200
    assert all(r["id"] != request["id"] for r in client.get("/api/privacy/requests").json())
    closed = client.get("/api/privacy/requests?state=closed").json()
    assert any(r["id"] == request["id"] for r in closed)
    assert application


def test_deadlines_and_refusals_follow_article_12(http):
    client, _, data = http
    login(client, data)
    request = client.post(
        "/api/privacy/requests", json={"subject_email": "x@example.test", "kind": "objection"}
    ).json()
    base = f"/api/privacy/requests/{request['id']}"
    received = dt.datetime.fromisoformat(request["received_at"])
    extended = (received + dt.timedelta(days=80)).isoformat()
    assert client.patch(base, json={"due_at": extended}).status_code == 422
    ok = client.patch(base, json={"due_at": extended, "notes": "Complex request; subject told."})
    assert ok.status_code == 200, ok.text
    too_far = (received + dt.timedelta(days=100)).isoformat()
    assert client.patch(base, json={"due_at": too_far}).status_code == 422
    assert client.patch(base, json={"status": "refused"}).status_code == 422
    refused = client.patch(
        base, json={"status": "refused", "refusal_reason": "Manifestly unfounded"}
    )
    assert refused.status_code == 200 and refused.json()["status"] == "refused"
    future = (dt.datetime.now(dt.UTC) + dt.timedelta(days=2)).isoformat()
    assert (
        client.post(
            "/api/privacy/requests",
            json={"subject_email": "y@example.test", "kind": "access", "received_at": future},
        ).status_code
        == 422
    )


def test_an_erasure_request_anonymizes_and_removes_the_file(http, tmp_path):
    client, db, data = http
    application, candidate, key = applicant_with_cv(client, db, data)
    assert os.path.exists(tmp_path / key)
    login(client, data)
    request = client.post(
        "/api/privacy/requests", json={"subject_email": "ada@example.test", "kind": "erasure"}
    ).json()
    base = f"/api/privacy/requests/{request['id']}"
    assert client.patch(base, json={"status": "completed"}).status_code == 409
    assert (
        client.post(base + "/erase", json={"confirm_email": "ada@example.test"}).status_code == 409
    )
    client.patch(base, json={"candidate_id": str(candidate), "status": "in_progress"})
    wrong = client.post(base + "/erase", json={"confirm_email": "someone@example.test"})
    assert wrong.status_code == 422

    erased = client.post(base + "/erase", json={"confirm_email": "Ada@Example.test"})
    assert erased.status_code == 200, erased.text
    assert erased.json()["status"] == "completed" and erased.json()["candidate_redacted"]
    assert erased.json()["candidate_name"] is None

    profile = client.get(f"/api/candidates/{candidate}/profile").json()
    assert profile["candidate"]["first_name"] is None and profile["emails"] == []
    assert profile["candidate"]["redacted_at"] is not None
    assert client.get("/api/candidates/search?q=ada").json()["total"] == 0
    status = db.execute("select status from application where id=%s", (application,)).fetchone()
    assert status["status"] == "withdrawn"
    assert not os.path.exists(tmp_path / key)
    assert (
        db.execute(
            "select count(*) n from storage_purge where storage_key=%s and purged_at is not null",
            (key,),
        ).fetchone()["n"]
        == 1
    )


def test_privacy_administration_is_for_administrators(http):
    client, db, data = http
    add_member(db, data["org"], "recruiter", "privacy-recruiter@" + data["slug"] + ".test")
    client.post(
        "/api/auth/login",
        json={"email": "privacy-recruiter@" + data["slug"] + ".test", "password": PASSWORD},
    )
    assert client.get("/api/privacy/requests").status_code == 403
    assert client.get("/api/privacy/retention").status_code == 403
    assert (
        client.put("/api/privacy/retention/settings", json={"auto_erase": True}).status_code == 403
    )


def test_retention_is_reviewed_then_enforced(http):
    client, db, data = http
    application, candidate, _ = applicant_with_cv(client, db, data)
    login(client, data)
    reason = db.execute(
        "select id from reason_code where org_id=%s and code='stronger_pool'", (data["org"],)
    ).fetchone()["id"]
    stage = db.execute(
        "select id from job_stage where job_id=%s order by position limit 1", (data["job"],)
    ).fetchone()["id"]
    if (
        db.execute(
            "select current_stage_id from application where id=%s", (application,)
        ).fetchone()["current_stage_id"]
        is None
    ):
        client.post(f"/api/applications/{application}/advance", json={"to_stage_id": str(stage)})
    rejected = client.post(
        f"/api/applications/{application}/reject", json={"reason_code_id": str(reason)}
    )
    assert rejected.status_code == 200, rejected.text

    overview = client.get("/api/privacy/retention").json()
    assert not overview["auto_erase"] and len(overview["policies"]) == 5
    assert all(d["candidate_id"] != str(candidate) for d in overview["due"])

    with db.transaction():
        db.execute("set local session_replication_role = replica")
        db.execute(
            "update application set closed_at = now() - interval '400 days' where id=%s",
            (application,),
        )
    overview = client.get("/api/privacy/retention").json()
    assert overview["due_total"] == 1 and overview["due"][0]["candidate_id"] == str(candidate)
    assert overview["due"][0]["subjects"] == ["rejected"]

    rejected_policy = next(p for p in overview["policies"] if p["subject"] == "rejected")
    longer = client.put(
        f"/api/privacy/retention/policies/{rejected_policy['id']}",
        json={"retain_days": 800, "basis": "Limitation period", "is_active": True},
    )
    assert longer.status_code == 200 and longer.json()["retain_days"] == 800
    assert client.get("/api/privacy/retention").json()["due_total"] == 0
    client.put(
        f"/api/privacy/retention/policies/{rejected_policy['id']}",
        json={"retain_days": 365, "basis": "Limitation period", "is_active": True},
    )

    assert client.post("/api/privacy/retention/erase-due", json={"expected": 2}).status_code == 409
    erased = client.post("/api/privacy/retention/erase-due", json={"expected": 1})
    assert erased.status_code == 200 and erased.json() == {"erased": 1}
    assert db.execute("select redacted_at from candidate where id=%s", (candidate,)).fetchone()[
        "redacted_at"
    ]
    settings = client.put("/api/privacy/retention/settings", json={"auto_erase": True})
    assert settings.status_code == 200
    assert client.get("/api/privacy/retention").json()["auto_erase"] is True


def test_consent_is_recorded_as_a_new_event_and_scoped_to_the_candidate(http):
    client, db, data = http
    _, candidate, _ = applicant_with_cv(client, db, data)
    login(client, data)
    url = f"/api/candidates/{candidate}/consent"
    state = client.get(url).json()
    current = {c["purpose"]: c["granted"] for c in state["current"]}
    assert current["application_processing"] is True and current["talent_pool"] is False

    never = client.post(url, json={"purpose": "talent_pool", "granted": False, "note": "Asked"})
    assert never.status_code == 409
    assert (
        client.post(url, json={"purpose": "marketing", "granted": False, "note": ""}).status_code
        == 422
    )
    withdrawn = client.post(
        url,
        json={"purpose": "application_processing", "granted": False, "note": "Phoned to withdraw"},
    )
    assert withdrawn.status_code == 201, withdrawn.text
    latest = withdrawn.json()["history"][0]
    assert latest["granted"] is False and latest["captured_via"] == "staff"
    assert latest["note"] == "Phoned to withdraw" and latest["recorded_by"] == "Owner"

    outsider = "consent-outsider@" + data["slug"] + ".test"
    add_member(db, data["org"], "interviewer", outsider)
    client.post("/api/auth/login", json={"email": outsider, "password": PASSWORD})
    assert client.get(url).status_code == 404
