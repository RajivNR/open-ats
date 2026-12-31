"""Panel feedback summaries: generated on request, reviewed before anyone reads them.

Three guarantees, all of them in the database rather than here: a summary is
never visible until a person releases it, it is never visible to an interviewer
who still owes feedback at that stage, and releasing it records a human_review
against the model run. This router generates, lists and decides; the guarantees
hold whether or not it remembers them.

Nothing here writes to `decision`. A summary helps someone read feedback. It
does not make, recommend, or record an outcome.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, HTTPException
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field, model_validator

from ats.api.deps import Caller, Tx
from ats.config import settings
from ats.db import tenant_tx

router = APIRouter(prefix="/applications/{application_id}/feedback-summary", tags=["interviews"])


class SummaryRequest(BaseModel):
    job_stage_id: uuid.UUID | None = None


class SummaryDecision(BaseModel):
    note: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def tidy(self) -> SummaryDecision:
        if self.note is not None:
            self.note = self.note.strip() or None
        return self


class SummaryRejection(BaseModel):
    # A rejected summary must say why: the override rate per model is only
    # readable if the reasons are recorded beside it.
    note: str = Field(min_length=1, max_length=2000)

    @model_validator(mode="after")
    def tidy(self) -> SummaryRejection:
        self.note = self.note.strip()
        if not self.note:
            raise ValueError("Say why this summary was rejected.")
        return self


async def _manageable(conn: Tx, application_id: uuid.UUID) -> dict[str, Any]:
    found = await (
        await conn.execute(
            "select a.id,a.job_id from application a"
            " where a.id=%s and can_manage_job(a.job_id)",
            (application_id,),
        )
    ).fetchone()
    if not found:
        raise HTTPException(404, "No such manageable application.")
    return found


async def _panel(
    conn: Tx, application_id: uuid.UUID, stage_id: uuid.UUID | None
) -> list[dict[str, Any]]:
    """Every submitted scorecard at this stage, with its answers and notes.

    Unsubmitted scorecards are excluded: a draft is not a view, and reading one
    would put an interviewer's half-formed thought into the panel's record.
    """
    cards = await (
        await conn.execute(
            "select s.id,s.overall::text as overall,s.summary,u.full_name as interviewer,"
            "i.title as interview_title"
            " from scorecard s"
            " join app_user u on u.id=s.submitted_by"
            " left join interview i on i.id=s.interview_id"
            " where s.application_id=%s and s.submitted_at is not null"
            "   and (%s::uuid is null or i.job_stage_id=%s)"
            " order by s.submitted_at",
            (application_id, stage_id, stage_id),
        )
    ).fetchall()
    for card in cards:
        card["answers"] = await (
            await conn.execute(
                "select a.name,r.rating,r.bool_value,r.text_value,r.note"
                " from scorecard_response r"
                " join scorecard_attribute a on a.id=r.attribute_id"
                " where r.scorecard_id=%s order by a.position",
                (card["id"],),
            )
        ).fetchall()
        for answer in card["answers"]:
            answer["value"] = (
                answer["text_value"]
                if answer["text_value"] is not None
                else "yes"
                if answer["bool_value"] is True
                else "no"
                if answer["bool_value"] is False
                else answer["rating"]
            )
        card["question_notes"] = await (
            await conn.execute(
                "select prompt,note from interview_question_note where scorecard_id=%s"
                " order by created_at",
                (card["id"],),
            )
        ).fetchall()
    return cards


@router.get("")
async def read_summary(
    application_id: uuid.UUID, conn: Tx, caller: Caller
) -> dict[str, Any]:
    """The latest summary this caller may see, and whether it is stale.

    Row-level security decides visibility, including the rule that an
    interviewer who has not submitted their own feedback sees nothing here.
    """
    summary = await (
        await conn.execute(
            "select f.id,f.summary,f.agreed,f.split,f.unresolved,f.status,f.created_at,"
            "f.scorecard_ids,f.review_note,f.job_stage_id,u.full_name as reviewed_by_name,"
            "f.reviewed_at"
            " from feedback_summary f"
            " left join app_user u on u.id=f.reviewed_by"
            " where f.application_id=%s and f.status<>'rejected'"
            " order by f.created_at desc limit 1",
            (application_id,),
        )
    ).fetchone()
    # Whether a new one can be asked for, so the page does not offer a button
    # that can only fail.
    available = bool(settings().feedback_summaries)
    if not summary:
        return {"summary": None, "available": available}

    # Feedback submitted after the summary was written makes it stale. A fact,
    # not a guess: the summary records exactly which scorecards it read.
    covered = await (
        await conn.execute(
            "select count(*) as n from scorecard s"
            " left join interview i on i.id=s.interview_id"
            " where s.application_id=%s and s.submitted_at is not null"
            "   and (%s::uuid is null or i.job_stage_id=%s)"
            "   and not (s.id = any(%s))",
            (application_id, summary["job_stage_id"], summary["job_stage_id"],
             summary["scorecard_ids"]),
        )
    ).fetchone()
    summary["stale_by"] = covered["n"] if covered else 0
    return {"summary": summary, "available": available}


@router.post("", status_code=201)
async def generate_summary(
    application_id: uuid.UUID, body: SummaryRequest, conn: Tx, caller: Caller
) -> dict[str, Any]:
    from ats.core.feedback_summary import ClaudeFeedbackSummariser

    if not settings().feedback_summaries:
        raise HTTPException(
            409,
            "Feedback summaries are switched off. Set FEEDBACK_SUMMARIES=true to enable them.",
        )

    await _manageable(conn, application_id)
    panel = await _panel(conn, application_id, body.job_stage_id)
    if not panel:
        raise HTTPException(409, "No submitted feedback to summarize yet.")

    summariser = ClaudeFeedbackSummariser(api_key=settings().anthropic_api_key)
    model = await (
        await conn.execute(
            "select id from ai_model where org_id=%s and key=%s and version=%s and is_active",
            (caller.org_id, summariser.model_key, summariser.model_version),
        )
    ).fetchone()
    if not model:
        raise HTTPException(
            409,
            f"No active, approved AI register entry for {summariser.model_key} "
            f"{summariser.model_version}. Register and approve it under AI governance first.",
        )

    stage = None
    if body.job_stage_id:
        found = await (
            await conn.execute("select name from job_stage where id=%s", (body.job_stage_id,))
        ).fetchone()
        stage = found["name"] if found else None

    outcome = await summariser.summarise(
        [
            {
                "interviewer": card["interviewer"],
                "interview_title": card["interview_title"],
                "overall": card["overall"],
                "summary": card["summary"],
                "answers": [dict(a) for a in card["answers"]],
                "question_notes": [dict(n) for n in card["question_notes"]],
            }
            for card in panel
        ],
        stage=stage,
    )

    log = (
        "insert into model_run(org_id,ai_model_id,application_id,status,input_snapshot,output,"
        "started_at,finished_at,latency_ms) values(%s,%s,%s,%s,%s,%s,now(),now(),%s) returning id"
    )
    output = Jsonb(
        {
            "synthesis": outcome.synthesis.model_dump(mode="json") if outcome.synthesis else None,
            "error": outcome.error,
        }
    )

    # Reporting the failure rolls this transaction back, so a failed run is
    # written on its own connection where the rollback cannot reach it.
    if outcome.status == "failed" or outcome.synthesis is None:
        async with tenant_tx(caller) as failure_conn:
            await failure_conn.execute(
                log,
                (
                    caller.org_id,
                    model["id"],
                    application_id,
                    "failed",
                    Jsonb(outcome.input_snapshot),
                    output,
                    outcome.latency_ms,
                ),
            )
        raise HTTPException(502, outcome.error or "The model did not answer.")

    run = await (
        await conn.execute(
            log,
            (
                caller.org_id,
                model["id"],
                application_id,
                "succeeded",
                Jsonb(outcome.input_snapshot),
                output,
                outcome.latency_ms,
            ),
        )
    ).fetchone()
    assert run

    synthesis = outcome.synthesis
    created = await (
        await conn.execute(
            "insert into feedback_summary(org_id,application_id,job_stage_id,model_run_id,"
            "summary,agreed,split,unresolved,scorecard_ids)"
            " values(%s,%s,%s,%s,%s,%s,%s,%s,%s) returning id,status",
            (
                caller.org_id,
                application_id,
                body.job_stage_id,
                run["id"],
                synthesis.summary,
                Jsonb([p.model_dump(mode="json") for p in synthesis.agreed]),
                Jsonb([p.model_dump(mode="json") for p in synthesis.split]),
                Jsonb([p.model_dump(mode="json") for p in synthesis.unresolved]),
                [card["id"] for card in panel],
            ),
        )
    ).fetchone()
    assert created
    return {"id": created["id"], "status": created["status"]}


@router.post("/{summary_id}/release")
async def release_summary(
    application_id: uuid.UUID,
    summary_id: uuid.UUID,
    body: SummaryDecision,
    conn: Tx,
    caller: Caller,
) -> dict[str, str]:
    """Let the hiring team read it. The reviewer is saying they have checked it."""
    summary = await (
        await conn.execute(
            "select model_run_id from feedback_summary where id=%s and application_id=%s"
            " and status='pending_review' for update",
            (summary_id, application_id),
        )
    ).fetchone()
    if not summary:
        raise HTTPException(404, "No such summary awaiting review.")

    await conn.execute(
        "insert into human_review(org_id,model_run_id,reviewer_id,action,agreed,rationale)"
        " values(%s,%s,%s,'accepted',true,%s)",
        (caller.org_id, summary["model_run_id"], caller.user_id, body.note),
    )
    await conn.execute(
        "update feedback_summary set status='released',reviewed_by=%s,reviewed_at=now(),"
        "review_note=%s where id=%s",
        (caller.user_id, body.note, summary_id),
    )
    return {"status": "released"}


@router.post("/{summary_id}/reject")
async def reject_summary(
    application_id: uuid.UUID,
    summary_id: uuid.UUID,
    body: SummaryRejection,
    conn: Tx,
    caller: Caller,
) -> dict[str, str]:
    summary = await (
        await conn.execute(
            "select model_run_id from feedback_summary where id=%s and application_id=%s"
            " and status='pending_review' for update",
            (summary_id, application_id),
        )
    ).fetchone()
    if not summary:
        raise HTTPException(404, "No such summary awaiting review.")

    await conn.execute(
        "insert into human_review(org_id,model_run_id,reviewer_id,action,agreed,rationale)"
        " values(%s,%s,%s,'overridden',false,%s)",
        (caller.org_id, summary["model_run_id"], caller.user_id, body.note),
    )
    await conn.execute(
        "update feedback_summary set status='rejected',reviewed_by=%s,reviewed_at=now(),"
        "review_note=%s where id=%s",
        (caller.user_id, body.note, summary_id),
    )
    return {"status": "rejected"}
