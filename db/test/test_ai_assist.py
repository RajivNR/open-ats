"""AI help with writing, under the AI register (migration 0129)."""

from __future__ import annotations

import pytest
from test_http import apply, login
from test_http import http as http

from ats.config import settings
from ats.core import ai_assist, llm


@pytest.fixture
def assist(http, monkeypatch):
    client, db, data = http
    monkeypatch.setattr(settings(), "ai_assist", True)
    monkeypatch.setattr(settings(), "anthropic_api_key", "sk-test")
    seen: list[str] = []

    async def fake(**kwargs):
        seen.append(kwargs["content"])
        return llm.ModelReply(ai_assist.Draft(text="A draft."), "end_turn")

    monkeypatch.setattr(ai_assist.llm, "structured", fake)
    return client, db, data, seen


def approve(db, data, purpose):
    key, ai_purpose, name = ai_assist.REGISTER[purpose]
    db.execute(
        "insert into ai_model (org_id, key, name, provider, version, purpose, risk_tier, is_active,"
        " approved_by, approved_at) values (%s,%s,%s,'anthropic',%s,%s,'limited',true,%s,now())",
        (data["org"], key, name, ai_assist.VERSION, ai_purpose, data["user"]),
    )


def test_nothing_is_offered_until_switched_on_and_approved(assist, monkeypatch):
    client, db, data, _ = assist
    login(client, data)
    assert client.get("/api/ai/assist").json()["purposes"] == []
    refused = client.post(
        "/api/ai/assist", json={"purpose": "job_description", "job_id": str(data["job"])}
    )
    assert refused.status_code == 409 and "register" in refused.json()["detail"]
    approve(db, data, "job_description")
    assert client.get("/api/ai/assist").json()["purposes"] == ["job_description"]
    monkeypatch.setattr(settings(), "ai_assist", False)
    assert client.get("/api/ai/assist").json()["purposes"] == []


def test_a_draft_is_logged_as_a_model_run(assist):
    client, db, data, seen = assist
    login(client, data)
    approve(db, data, "job_description")
    drafted = client.post(
        "/api/ai/assist",
        json={
            "purpose": "job_description",
            "job_id": str(data["job"]),
            "instructions": "Mention hybrid work",
        },
    )
    assert drafted.status_code == 200, drafted.text
    assert drafted.json()["text"] == "A draft."
    run = db.execute(
        "select status, input_snapshot from model_run where id = %s",
        (drafted.json()["model_run_id"],),
    ).fetchone()
    assert run["status"] == "succeeded" and run["input_snapshot"]["purpose"] == "job_description"
    assert "Mention hybrid work" in seen[-1]


def test_an_interview_brief_never_names_the_candidate(assist):
    client, db, data, seen = assist
    application = apply(client, data)
    candidate = db.execute(
        "select candidate_id from application where id=%s", (application,)
    ).fetchone()["candidate_id"]
    db.execute(
        "update candidate set current_title = 'Data engineer', current_company = 'Northwind'"
        " where id = %s",
        (candidate,),
    )
    login(client, data)
    approve(db, data, "interview_brief")
    brief = client.post(
        "/api/ai/assist",
        json={
            "purpose": "interview_brief",
            "candidate_id": str(candidate),
            "application_id": str(application),
        },
    )
    assert brief.status_code == 200, brief.text
    assert "Northwind" in seen[-1] and "Ada" not in seen[-1] and "Lovelace" not in seen[-1]

    approve(db, data, "notes_summary")
    empty = client.post(
        "/api/ai/assist", json={"purpose": "notes_summary", "candidate_id": str(candidate)}
    )
    assert empty.status_code == 409


def test_a_failed_draft_is_still_recorded(assist, monkeypatch):
    client, db, data, _ = assist
    login(client, data)
    approve(db, data, "job_description")

    async def broken(**kwargs):
        raise llm.ModelUnreachable("down")

    monkeypatch.setattr(ai_assist.llm, "structured", broken)
    failed = client.post(
        "/api/ai/assist", json={"purpose": "job_description", "job_id": str(data["job"])}
    )
    assert failed.status_code == 502 and "AI_BASE_URL" in failed.json()["detail"]
    assert (
        db.execute(
            "select count(*) as n from model_run where status = 'failed' and org_id = %s",
            (data["org"],),
        ).fetchone()["n"]
        == 1
    )


def test_each_person_has_an_hourly_cap(assist, monkeypatch):
    client, db, data, _ = assist
    login(client, data)
    approve(db, data, "job_description")
    ask = {"purpose": "job_description", "job_id": str(data["job"])}
    first = client.post("/api/ai/assist", json=ask)
    assert first.status_code == 200
    asked = db.execute(
        "select count(*) n from model_run where requested_by = %s", (data["user"],)
    ).fetchone()["n"]
    monkeypatch.setattr(settings(), "ai_assist_per_hour", asked)
    capped = client.post("/api/ai/assist", json=ask)
    assert capped.status_code == 429 and "AI_ASSIST_PER_HOUR" in capped.json()["detail"]


def test_busy_openai_compatible_servers_are_retried(monkeypatch):
    import asyncio

    import httpx

    answers = iter([httpx.Response(429, headers={"retry-after": "0"}), httpx.Response(200)])
    monkeypatch.setattr(llm, "_endpoint", lambda: "http://model.test/v1/chat/completions")

    async def go():
        transport = httpx.MockTransport(lambda request: next(answers))
        async with httpx.AsyncClient(transport=transport) as client:
            return await llm._post_with_retries(client, {}, {})

    assert asyncio.run(go()).status_code == 200
