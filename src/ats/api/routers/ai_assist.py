"""AI help with writing: drafts a person reads and changes (migration 0129)."""

from __future__ import annotations

import uuid
from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from ats.api.deps import Caller, Tx
from ats.config import settings
from ats.core import ai_assist
from ats.core.model_errors import missing_key
from ats.db import tenant_tx

router = APIRouter(prefix="/ai/assist", tags=["ai"])
EmailPurpose = Literal["invite_to_interview", "follow_up", "rejection", "offer_news", "other"]


class AssistRequest(BaseModel):
    purpose: ai_assist.Purpose
    job_id: uuid.UUID | None = None
    candidate_id: uuid.UUID | None = None
    application_id: uuid.UUID | None = None
    interview_id: uuid.UUID | None = None
    email_purpose: EmailPurpose | None = None
    instructions: str | None = Field(default=None, max_length=500)


class AssistDraft(BaseModel):
    text: str
    model_run_id: uuid.UUID


class Availability(BaseModel):
    purposes: list[ai_assist.Purpose]
    # Why nothing is offered, for administrators.
    reason: str | None


async def _approved(conn: Tx, org_id: uuid.UUID) -> dict[str, uuid.UUID]:
    keys = [key for key, _, _ in ai_assist.REGISTER.values()]
    rows = await (
        await conn.execute(
            "select key, id from ai_model where org_id = %s and key = any(%s) and version = %s"
            " and is_active",
            (org_id, keys, ai_assist.VERSION),
        )
    ).fetchall()
    return {row["key"]: row["id"] for row in rows}


@router.get("", response_model=Availability)
async def available(conn: Tx, caller: Caller) -> Availability:
    if not settings().ai_assist:
        return Availability(purposes=[], reason="AI_ASSIST is off on this server.")
    problem = missing_key()
    if problem:
        return Availability(purposes=[], reason=problem)
    approved = await _approved(conn, caller.org_id)
    purposes = [p for p, (key, _, _) in ai_assist.REGISTER.items() if key in approved]
    return Availability(
        purposes=purposes,
        reason=None if purposes else "Register and approve an assistant under AI governance.",
    )


async def _require(conn: Tx, sql: str, value: Any, message: str) -> None:
    row = await (await conn.execute(sql, (value,))).fetchone()
    if not row or not row["ok"]:
        raise HTTPException(403, message)


async def _facts(conn: Tx, body: AssistRequest) -> tuple[dict[str, Any], uuid.UUID | None]:
    """What the model is shown for this purpose, and the candidate it is about."""
    if body.purpose == "job_description":
        if not body.job_id:
            raise HTTPException(422, "Say which job.")
        await _require(
            conn,
            "select can_manage_job(%s) as ok",
            body.job_id,
            "Only people who manage this job draft its posting.",
        )
        job = await (
            await conn.execute(
                "select j.title, j.employment_type::text as type, j.is_remote, j.description_md,"
                " j.requirements_md, j.experience_min_years, j.experience_max_years,"
                " d.name as department from job j left join department d on d.id = j.department_id"
                " where j.id = %s",
                (body.job_id,),
            )
        ).fetchone()
        assert job is not None
        return {
            "job_title": job["title"],
            "department": job["department"],
            "employment_type": job["type"],
            "remote": "yes" if job["is_remote"] else None,
            "experience": f"{job['experience_min_years']}-{job['experience_max_years']} years"
            if job["experience_min_years"] is not None
            else None,
            "notes_so_far": job["description_md"],
            "requirements": job["requirements_md"],
        }, None

    if not body.candidate_id:
        raise HTTPException(422, "Say which candidate.")
    write = body.purpose == "candidate_email"
    await _require(
        conn,
        f"select can_access_candidate(%s, {'true' if write else 'false'}) as ok",
        body.candidate_id,
        "You cannot see this candidate.",
    )
    person = await (
        await conn.execute(
            "select coalesce(preferred_name, first_name) as first_name, current_title,"
            " current_company from candidate where id = canonical_candidate(%s)",
            (body.candidate_id,),
        )
    ).fetchone()
    assert person is not None
    job_title = None
    if body.application_id:
        row = await (
            await conn.execute(
                "select j.title, j.requirements_md from application a join job j on j.id = a.job_id"
                " where a.id = %s and can_view_application(a.id)",
                (body.application_id,),
            )
        ).fetchone()
        if row is None:
            raise HTTPException(404, "No such application.")
        job_title = row["title"]
        requirements = row["requirements_md"]
    else:
        requirements = None

    if body.purpose == "candidate_email":
        return {
            "purpose": (body.email_purpose or "other").replace("_", " "),
            "candidate_first_name": person["first_name"],
            "job_title": job_title,
        }, body.candidate_id

    if body.purpose == "interview_brief":
        roles = await (
            await conn.execute(
                "select title, company, start_date, end_date, is_current"
                " from candidate_work_experience where candidate_id = canonical_candidate(%s)"
                " order by start_date desc nulls last limit 8",
                (body.candidate_id,),
            )
        ).fetchall()
        skills = await (
            await conn.execute(
                "select s.name from candidate_skill cs join skill s on s.id = cs.skill_id"
                " where cs.candidate_id = canonical_candidate(%s) limit 30",
                (body.candidate_id,),
            )
        ).fetchall()
        questions: list[str] = []
        if body.interview_id:
            rows = await (
                await conn.execute(
                    "select q.prompt from interview_question_assignment x"
                    " join interview_question q on q.id = x.question_id"
                    " where x.interview_id = %s limit 12",
                    (body.interview_id,),
                )
            ).fetchall()
            questions = [r["prompt"] for r in rows]
        # Never the name: the brief is about the work.
        return {
            "job_title": job_title,
            "job_requirements": requirements,
            "current_role": " at ".join(
                filter(None, [person["current_title"], person["current_company"]])
            ),
            "work_history": [
                f"{r['title'] or 'Role'} at {r['company']} ({r['start_date'] or '?'} to "
                f"{'now' if r['is_current'] else r['end_date'] or '?'})"
                for r in roles
            ],
            "skills": ", ".join(r["name"] for r in skills),
            "questions_assigned": questions,
        }, body.candidate_id

    notes = await (
        await conn.execute(
            "select coalesce(u.full_name, 'Someone') as author, n.body_md as body,"
            " n.created_at::date as day"
            " from note n left join app_user u on u.id = n.author_id"
            " where n.candidate_id = canonical_candidate(%s) order by n.created_at desc limit 30",
            (body.candidate_id,),
        )
    ).fetchall()
    if not notes:
        raise HTTPException(409, "There are no notes to summarize yet.")
    return {
        "notes": [f"{n['day']} {n['author']}: {n['body'][:1500]}" for n in reversed(notes)]
    }, body.candidate_id


@router.post("", response_model=AssistDraft)
async def assist(body: AssistRequest, conn: Tx, caller: Caller) -> AssistDraft:
    if not settings().ai_assist:
        raise HTTPException(409, "AI help with writing is switched off on this server (AI_ASSIST).")
    key = ai_assist.REGISTER[body.purpose][0]
    approved = await _approved(conn, caller.org_id)
    if key not in approved:
        raise HTTPException(
            409,
            f"No active, approved AI register entry for {key} {ai_assist.VERSION}."
            " Register and approve it under AI governance first.",
        )
    used = await (await conn.execute("select ai_assist_runs_last_hour() as n")).fetchone()
    limit = settings().ai_assist_per_hour
    if used is not None and used["n"] >= limit:
        raise HTTPException(
            429,
            f"You have asked for {limit} AI drafts in the last hour, the most this server"
            " allows (AI_ASSIST_PER_HOUR). Try again later.",
        )
    facts, candidate = await _facts(conn, body)
    outcome = await ai_assist.draft(body.purpose, facts, body.instructions)
    log = (
        "insert into model_run (org_id, ai_model_id, candidate_id, application_id, status,"
        " input_snapshot, output, status_reason, started_at, finished_at, latency_ms,"
        " requested_by) values (%s,%s,%s,%s,%s,%s,%s,%s,now(),now(),%s,%s) returning id"
    )
    params = (
        caller.org_id,
        approved[key],
        candidate,
        body.application_id,
        "succeeded" if outcome.status == "succeeded" else "failed",
        Jsonb(outcome.snapshot),
        Jsonb({"text": outcome.text}),
        outcome.error,
        outcome.latency_ms,
        caller.user_id,
    )
    if outcome.status == "failed":
        # Recorded on its own connection: the error below rolls this one back.
        async with tenant_tx(caller) as failure_conn:
            await failure_conn.execute(log, params)
        raise HTTPException(502, outcome.error or "The model gave no draft.")
    row = await (await conn.execute(log, params)).fetchone()
    assert row is not None and outcome.text is not None
    return AssistDraft(text=outcome.text, model_run_id=row["id"])
