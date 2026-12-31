"""The interview question bank: the library, the kits, and what a panel asks.

Three surfaces, three audiences. Administrators curate the bank and the kits.
Whoever manages a job attaches a kit to a stage and divides the questions
across the panel. An interviewer reads their share and records what they heard.
"""

from __future__ import annotations

import uuid
from typing import Any

import psycopg
from fastapi import APIRouter, HTTPException
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field, model_validator

from ats.api.deps import Caller, Tx
from ats.api.routers.administration import Admin
from ats.config import settings
from ats.core.model_errors import missing_key
from ats.db import tenant_tx

router = APIRouter(prefix="/settings/question-bank", tags=["administration"])
interviews = APIRouter(prefix="/interviews", tags=["interviews"])


class BankQuestionInput(BaseModel):
    prompt: str = Field(min_length=1, max_length=1000)
    guidance: str | None = Field(default=None, max_length=4000)
    tags: list[str] = Field(default_factory=list, max_length=20)
    attribute_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def tidy(self) -> BankQuestionInput:
        self.prompt = self.prompt.strip()
        if not self.prompt:
            raise ValueError("Write the question.")
        if self.guidance is not None:
            self.guidance = self.guidance.strip() or None
        seen: list[str] = []
        for tag in self.tags:
            cleaned = tag.strip()
            if cleaned and cleaned.casefold() not in [s.casefold() for s in seen]:
                seen.append(cleaned)
        self.tags = seen
        return self


class KitInput(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    is_active: bool = True
    question_ids: list[uuid.UUID] = Field(default_factory=list, max_length=100)

    @model_validator(mode="after")
    def named(self) -> KitInput:
        self.name = self.name.strip()
        if not self.name:
            raise ValueError("Name the kit.")
        if len(set(self.question_ids)) != len(self.question_ids):
            raise ValueError("A kit lists each question once.")
        return self


# ---------------------------------------------------------------------------
# The bank
# ---------------------------------------------------------------------------


@router.get("")
async def list_bank(conn: Tx, caller: Caller, admin: Admin) -> dict[str, Any]:
    questions = await (
        await conn.execute(
            "select q.id,q.prompt,q.guidance,q.tags,q.attribute_id,q.retired_at,"
            "a.name as attribute_name,t.name as template_name,"
            "exists(select 1 from interview_question_note n where n.question_id=q.id) as asked,"
            "(select count(*) from interview_question_set_item i where i.question_id=q.id)"
            " as kit_count"
            " from interview_question q"
            " left join scorecard_attribute a on a.id=q.attribute_id"
            " left join scorecard_template t on t.id=a.template_id"
            " order by q.retired_at nulls first,q.created_at desc"
        )
    ).fetchall()
    kits = await (
        await conn.execute(
            "select k.id,k.name,k.description,k.is_active,"
            "(select count(*) from interview_question_set_item i where i.set_id=k.id) as size"
            " from interview_question_set k order by k.name"
        )
    ).fetchall()
    for kit in kits:
        kit["questions"] = await (
            await conn.execute(
                "select q.id,q.prompt,q.retired_at,i.position"
                " from interview_question_set_item i"
                " join interview_question q on q.id=i.question_id"
                " where i.set_id=%s order by i.position",
                (kit["id"],),
            )
        ).fetchall()
    attributes = await (
        await conn.execute(
            "select a.id,a.name,t.name as template_name from scorecard_attribute a"
            " join scorecard_template t on t.id=a.template_id"
            " where t.is_active order by t.name,a.position"
        )
    ).fetchall()
    # The stages a kit can be attached to: where interviews happen, on jobs
    # still being worked, with the kit each has now. A stage that already has a
    # kit is always listed, so an attachment is never hidden.
    stages = await (
        await conn.execute(
            "select s.id,s.name,s.kind::text as kind,j.id as job_id,j.title as job_title,"
            "j.reference as job_reference,m.set_id"
            " from job_stage s join job j on j.id=s.job_id"
            " left join job_stage_question_set m on m.job_stage_id=s.id"
            " where (s.kind in ('screen','assessment','interview') or m.set_id is not null)"
            " and j.status not in ('closed','filled','cancelled') and can_manage_job(j.id)"
            " order by j.title,s.position"
        )
    ).fetchall()
    return {"questions": questions, "kits": kits, "attributes": attributes, "stages": stages}


async def _check_attribute(conn: Tx, attribute_id: uuid.UUID | None) -> None:
    if attribute_id is None:
        return
    found = await (
        await conn.execute("select 1 from scorecard_attribute where id=%s", (attribute_id,))
    ).fetchone()
    if not found:
        raise HTTPException(404, "No such scorecard criterion.")


@router.post("/questions", status_code=201)
async def create_question(
    body: BankQuestionInput, conn: Tx, caller: Caller, admin: Admin
) -> dict[str, uuid.UUID]:
    await _check_attribute(conn, body.attribute_id)
    row = await (
        await conn.execute(
            "insert into interview_question(org_id,prompt,guidance,tags,attribute_id,created_by)"
            " values(%s,%s,%s,%s,%s,%s) returning id",
            (
                caller.org_id,
                body.prompt,
                body.guidance,
                body.tags,
                body.attribute_id,
                caller.user_id,
            ),
        )
    ).fetchone()
    assert row
    return {"id": row["id"]}


@router.put("/questions/{question_id}")
async def update_question(
    question_id: uuid.UUID, body: BankQuestionInput, conn: Tx, caller: Caller, admin: Admin
) -> dict[str, str]:
    await _check_attribute(conn, body.attribute_id)
    changed = await conn.execute(
        "update interview_question set prompt=%s,guidance=%s,tags=%s,attribute_id=%s"
        " where id=%s and retired_at is null",
        (body.prompt, body.guidance, body.tags, body.attribute_id, question_id),
    )
    if not changed.rowcount:
        raise HTTPException(404, "No such question, or it has been retired.")
    return {"status": "saved"}


@router.post("/questions/{question_id}/retire")
async def retire_question(
    question_id: uuid.UUID, conn: Tx, caller: Caller, admin: Admin
) -> dict[str, str]:
    changed = await conn.execute(
        "update interview_question set retired_at=now() where id=%s and retired_at is null",
        (question_id,),
    )
    if not changed.rowcount:
        raise HTTPException(404, "No such question, or it is already retired.")
    return {"status": "retired"}


@router.post("/questions/{question_id}/restore")
async def restore_question(
    question_id: uuid.UUID, conn: Tx, caller: Caller, admin: Admin
) -> dict[str, str]:
    changed = await conn.execute(
        "update interview_question set retired_at=null where id=%s and retired_at is not null",
        (question_id,),
    )
    if not changed.rowcount:
        raise HTTPException(404, "No such retired question.")
    return {"status": "restored"}


@router.delete("/questions/{question_id}", status_code=204)
async def delete_question(
    question_id: uuid.UUID, conn: Tx, caller: Caller, admin: Admin
) -> None:
    """Only a question nobody has used. Anything else is retired, not deleted."""
    try:
        deleted = await conn.execute(
            "delete from interview_question where id=%s", (question_id,)
        )
    except psycopg.errors.RestrictViolation as exc:
        # The database guard says precisely why; it is written for this reader.
        raise HTTPException(409, str(exc).split("\n")[0]) from None
    if not deleted.rowcount:
        raise HTTPException(404, "No such question.")


# ---------------------------------------------------------------------------
# Kits
# ---------------------------------------------------------------------------


async def _fill_kit(
    conn: Tx, org_id: uuid.UUID, set_id: uuid.UUID, question_ids: list[uuid.UUID]
) -> None:
    for position, question_id in enumerate(question_ids):
        found = await (
            await conn.execute(
                "select 1 from interview_question where id=%s and retired_at is null",
                (question_id,),
            )
        ).fetchone()
        if not found:
            raise HTTPException(404, "A question in this kit does not exist, or is retired.")
        await conn.execute(
            "insert into interview_question_set_item(org_id,set_id,question_id,position)"
            " values(%s,%s,%s,%s)",
            (org_id, set_id, question_id, position),
        )


@router.post("/kits", status_code=201)
async def create_kit(
    body: KitInput, conn: Tx, caller: Caller, admin: Admin
) -> dict[str, uuid.UUID]:
    try:
        row = await (
            await conn.execute(
                "insert into interview_question_set(org_id,name,description,is_active,created_by)"
                " values(%s,%s,%s,%s,%s) returning id",
                (caller.org_id, body.name, body.description, body.is_active, caller.user_id),
            )
        ).fetchone()
    except psycopg.errors.UniqueViolation:
        raise HTTPException(409, "A kit with that name already exists.") from None
    assert row
    await _fill_kit(conn, caller.org_id, row["id"], body.question_ids)
    return {"id": row["id"]}


@router.put("/kits/{set_id}")
async def update_kit(
    set_id: uuid.UUID, body: KitInput, conn: Tx, caller: Caller, admin: Admin
) -> dict[str, str]:
    await conn.execute("select pg_advisory_xact_lock(hashtextextended(%s,1))", (str(set_id),))
    found = await (
        await conn.execute(
            "select id from interview_question_set where id=%s for update", (set_id,)
        )
    ).fetchone()
    if not found:
        raise HTTPException(404, "No such kit.")
    try:
        await conn.execute(
            "update interview_question_set set name=%s,description=%s,is_active=%s where id=%s",
            (body.name, body.description, body.is_active, set_id),
        )
    except psycopg.errors.UniqueViolation:
        raise HTTPException(409, "A kit with that name already exists.") from None
    await conn.execute("delete from interview_question_set_item where set_id=%s", (set_id,))
    await _fill_kit(conn, caller.org_id, set_id, body.question_ids)
    return {"status": "saved"}


@router.delete("/kits/{set_id}", status_code=204)
async def delete_kit(set_id: uuid.UUID, conn: Tx, caller: Caller, admin: Admin) -> None:
    try:
        deleted = await conn.execute(
            "delete from interview_question_set where id=%s", (set_id,)
        )
    except psycopg.errors.ForeignKeyViolation:
        raise HTTPException(
            409, "This kit is attached to a job stage. Detach it there first."
        ) from None
    if not deleted.rowcount:
        raise HTTPException(404, "No such kit.")


class StageKit(BaseModel):
    set_id: uuid.UUID | None = None


@router.put("/stages/{stage_id}")
async def assign_kit(
    stage_id: uuid.UUID, body: StageKit, conn: Tx, caller: Caller
) -> dict[str, str]:
    """Attaching a kit to a stage is job management, not administration."""
    stage = await (
        await conn.execute(
            "select id from job_stage where id=%s and can_manage_job(job_id) for update",
            (stage_id,),
        )
    ).fetchone()
    if not stage:
        raise HTTPException(404, "No such manageable stage.")
    await conn.execute("delete from job_stage_question_set where job_stage_id=%s", (stage_id,))
    if body.set_id is not None:
        kit = await (
            await conn.execute(
                "select id from interview_question_set where id=%s and is_active", (body.set_id,)
            )
        ).fetchone()
        if not kit:
            raise HTTPException(404, "No such active kit.")
        await conn.execute(
            "insert into job_stage_question_set(org_id,job_stage_id,set_id) values(%s,%s,%s)",
            (caller.org_id, stage_id, body.set_id),
        )
    return {"status": "saved"}


# ---------------------------------------------------------------------------
# What this panel asks
# ---------------------------------------------------------------------------


class Assignment(BaseModel):
    question_id: uuid.UUID
    assigned_to: uuid.UUID | None = None


class PanelPlan(BaseModel):
    assignments: list[Assignment] = Field(default_factory=list, max_length=100)

    @model_validator(mode="after")
    def once_each(self) -> PanelPlan:
        ids = [a.question_id for a in self.assignments]
        if len(set(ids)) != len(ids):
            raise ValueError("A question belongs to one interviewer on an interview.")
        return self


@interviews.get("/{interview_id}/questions")
async def list_panel_questions(
    interview_id: uuid.UUID, conn: Tx, caller: Caller
) -> dict[str, Any]:
    """What this interview asks, who owns each question, and the stage's kit.

    Visible to anyone who can view the job, which is what lets an interviewer
    read their own share before walking in.
    """
    found = await (
        await conn.execute(
            "select i.id,i.job_stage_id from interview i"
            " join application a on a.id=i.application_id"
            " where i.id=%s and can_view_job(a.job_id)",
            (interview_id,),
        )
    ).fetchone()
    if not found:
        raise HTTPException(404, "No such interview.")

    assigned = await (
        await conn.execute(
            "select x.id,x.question_id,x.assigned_to,x.position,"
            "q.prompt,q.guidance,q.tags,q.attribute_id,a.name as attribute_name,"
            "u.full_name as assigned_to_name"
            " from interview_question_assignment x"
            " join interview_question q on q.id=x.question_id"
            " left join scorecard_attribute a on a.id=q.attribute_id"
            " left join app_user u on u.id=x.assigned_to"
            " where x.interview_id=%s order by x.position,q.prompt",
            (interview_id,),
        )
    ).fetchall()

    # The kit the stage carries, so the scheduler can pull it in wholesale.
    suggested = []
    if found["job_stage_id"]:
        suggested = await (
            await conn.execute(
                "select q.id,q.prompt,q.guidance,q.tags,i.position"
                " from job_stage_question_set m"
                " join interview_question_set_item i on i.set_id=m.set_id"
                " join interview_question q on q.id=i.question_id"
                " where m.job_stage_id=%s and q.retired_at is null"
                " order by i.position",
                (found["job_stage_id"],),
            )
        ).fetchall()

    panel = await (
        await conn.execute(
            "select p.user_id,u.full_name from interview_participant p"
            " join app_user u on u.id=p.user_id"
            " where p.interview_id=%s and p.role in ('interviewer','shadow')"
            " order by u.full_name",
            (interview_id,),
        )
    ).fetchall()
    return {"assigned": assigned, "suggested": suggested, "panel": panel}


@interviews.put("/{interview_id}/questions")
async def plan_panel_questions(
    interview_id: uuid.UUID, body: PanelPlan, conn: Tx, caller: Caller
) -> dict[str, str]:
    """Dividing the questions is part of scheduling, so it takes those rights."""
    found = await (
        await conn.execute(
            "select i.id from interview i join application a on a.id=i.application_id"
            " where i.id=%s and can_manage_job(a.job_id) for update of i",
            (interview_id,),
        )
    ).fetchone()
    if not found:
        raise HTTPException(404, "No such manageable interview.")

    for assignment in body.assignments:
        question = await (
            await conn.execute(
                "select 1 from interview_question where id=%s and retired_at is null",
                (assignment.question_id,),
            )
        ).fetchone()
        if not question:
            raise HTTPException(404, "A question does not exist, or is retired.")
        if assignment.assigned_to is not None:
            member = await (
                await conn.execute(
                    "select 1 from interview_participant"
                    " where interview_id=%s and user_id=%s",
                    (interview_id, assignment.assigned_to),
                )
            ).fetchone()
            if not member:
                raise HTTPException(404, "That person is not on this panel.")

    # Replace wholesale: the plan is small and the caller sent all of it.
    # Questions already answered keep their notes, which hang off the
    # interviewer's scorecard rather than off the assignment.
    await conn.execute(
        "delete from interview_question_assignment where interview_id=%s", (interview_id,)
    )
    for position, assignment in enumerate(body.assignments):
        await conn.execute(
            "insert into interview_question_assignment"
            "(org_id,interview_id,question_id,assigned_to,position) values(%s,%s,%s,%s,%s)",
            (
                caller.org_id,
                interview_id,
                assignment.question_id,
                assignment.assigned_to,
                position,
            ),
        )
    return {"status": "saved"}


# ---------------------------------------------------------------------------
# What the candidate said
# ---------------------------------------------------------------------------


class NoteInput(BaseModel):
    note: str | None = Field(default=None, max_length=10000)

    @model_validator(mode="after")
    def tidy(self) -> NoteInput:
        if self.note is not None:
            self.note = self.note.strip() or None
        return self


@interviews.put("/scorecards/{scorecard_id}/questions/{question_id}")
async def record_note(
    scorecard_id: uuid.UUID,
    question_id: uuid.UUID,
    body: NoteInput,
    conn: Tx,
    caller: Caller,
) -> dict[str, str]:
    """Record what was said. Only the scorecard's author may, as with its ratings."""
    card = await (
        await conn.execute(
            "select id from scorecard where id=%s and submitted_by=%s for update",
            (scorecard_id, caller.user_id),
        )
    ).fetchone()
    if not card:
        raise HTTPException(404, "No such scorecard of yours.")
    question = await (
        await conn.execute(
            "select prompt from interview_question where id=%s", (question_id,)
        )
    ).fetchone()
    if not question:
        raise HTTPException(404, "No such question.")

    # The prompt is copied in so the note keeps the question it answers even
    # after the bank is reworded. On a later edit the original stands.
    await conn.execute(
        "insert into interview_question_note(org_id,scorecard_id,question_id,prompt,note)"
        " values(%s,%s,%s,%s,%s)"
        " on conflict (scorecard_id,question_id) do update set note=excluded.note",
        (caller.org_id, scorecard_id, question_id, question["prompt"], body.note),
    )
    return {"status": "saved"}


@interviews.get("/scorecards/{scorecard_id}/questions")
async def list_notes(
    scorecard_id: uuid.UUID, conn: Tx, caller: Caller
) -> dict[str, Any]:
    card = await (
        await conn.execute("select id from scorecard where id=%s", (scorecard_id,))
    ).fetchone()
    if not card:
        raise HTTPException(404, "No such scorecard.")
    notes = await (
        await conn.execute(
            "select n.question_id,n.prompt,n.note,q.guidance,q.retired_at"
            " from interview_question_note n"
            " join interview_question q on q.id=n.question_id"
            " where n.scorecard_id=%s order by n.created_at",
            (scorecard_id,),
        )
    ).fetchall()
    return {"notes": notes}


# ---------------------------------------------------------------------------
# Drafting with a model
# ---------------------------------------------------------------------------
#
# A draft is not a question. It lands in interview_question_draft and stays
# there until an administrator approves it, at which point a row is written to
# the bank and a human_review is recorded against the model_run that produced
# it. The database enforces both halves; this router only has to do them in one
# transaction.


class DraftRequest(BaseModel):
    job_id: uuid.UUID
    count: int = Field(default=5, ge=1, le=10)
    focus: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def tidy(self) -> DraftRequest:
        if self.focus is not None:
            self.focus = self.focus.strip() or None
        return self


class DraftDecision(BaseModel):
    """An approval may edit what the model wrote; an edit is an override."""

    prompt: str | None = Field(default=None, max_length=1000)
    guidance: str | None = Field(default=None, max_length=4000)
    tags: list[str] | None = Field(default=None, max_length=20)
    attribute_id: uuid.UUID | None = None
    note: str | None = Field(default=None, max_length=2000)


class DraftDiscard(BaseModel):
    # Required: a discarded draft that says nothing teaches nobody anything,
    # and the override rate per model is only readable if the reasons are there.
    note: str = Field(min_length=1, max_length=2000)

    @model_validator(mode="after")
    def tidy(self) -> DraftDiscard:
        self.note = self.note.strip()
        if not self.note:
            raise ValueError("Say why this draft was discarded.")
        return self


async def _record_review(
    conn: Tx,
    org_id: uuid.UUID,
    reviewer_id: uuid.UUID,
    model_run_id: uuid.UUID,
    action: str,
    agreed: bool,
    rationale: str | None,
) -> None:
    await conn.execute(
        "insert into human_review(org_id,model_run_id,reviewer_id,action,agreed,rationale)"
        " values(%s,%s,%s,%s,%s,%s)",
        (org_id, model_run_id, reviewer_id, action, agreed, rationale),
    )


@router.get("/drafts")
async def list_drafts(conn: Tx, caller: Caller, admin: Admin) -> dict[str, Any]:
    drafts = await (
        await conn.execute(
            "select d.id,d.prompt,d.guidance,d.tags,d.rationale,d.status,d.created_at,"
            "d.suggested_attribute_id,d.job_id,j.title as job_title,"
            "a.name as suggested_attribute_name"
            " from interview_question_draft d"
            " left join job j on j.id=d.job_id"
            " left join scorecard_attribute a on a.id=d.suggested_attribute_id"
            " where d.status='pending' order by d.created_at desc"
        )
    ).fetchall()
    jobs = await (
        await conn.execute(
            "select id,title from job where status in ('open','draft') and can_manage_job(id)"
            " order by title"
        )
    ).fetchall()
    return {
        "drafts": drafts,
        "jobs": jobs,
        "enabled": settings().question_drafting,
        "problem": missing_key() if settings().question_drafting else None,
    }


@router.post("/drafts", status_code=201)
async def draft_questions(
    body: DraftRequest, conn: Tx, caller: Caller, admin: Admin
) -> dict[str, Any]:
    from ats.core.question_drafting import ClaudeQuestionDrafter

    if not settings().question_drafting:
        raise HTTPException(
            409,
            "Question drafting is switched off. Set QUESTION_DRAFTING=true to enable it.",
        )

    job = await (
        await conn.execute(
            "select j.id,j.title,j.employment_type,j.description_md,j.requirements_md,"
            "d.name as department from job j left join department d on d.id=j.department_id"
            " where j.id=%s and can_manage_job(j.id)",
            (body.job_id,),
        )
    ).fetchone()
    if not job:
        raise HTTPException(404, "No such manageable job.")

    drafter = ClaudeQuestionDrafter(api_key=settings().anthropic_api_key)

    # The register is checked before the call, not after: an unapproved model
    # should cost nothing. Same rule the resume parser follows.
    model = await (
        await conn.execute(
            "select id from ai_model where org_id=%s and key=%s and version=%s and is_active",
            (caller.org_id, drafter.model_key, drafter.model_version),
        )
    ).fetchone()
    if not model:
        raise HTTPException(
            409,
            f"No active, approved AI register entry for {drafter.model_key} "
            f"{drafter.model_version}. Register and approve it under AI governance first.",
        )

    criteria = await (
        await conn.execute(
            "select a.name,a.description from scorecard_attribute a"
            " join scorecard_template t on t.id=a.template_id"
            " where t.org_id=%s and t.is_active order by t.name,a.position limit 40",
            (caller.org_id,),
        )
    ).fetchall()
    existing = await (
        await conn.execute(
            "select prompt from interview_question where retired_at is null"
            " order by created_at desc limit 60"
        )
    ).fetchall()

    outcome = await drafter.draft(
        {
            "id": job["id"],
            "title": job["title"],
            "department": job["department"],
            "employment_type": job["employment_type"],
            "description": job["description_md"],
            "requirements": job["requirements_md"],
            "criteria": [dict(row) for row in criteria],
            "existing": [row["prompt"] for row in existing],
        },
        count=body.count,
        focus=body.focus,
    )

    output = Jsonb(
        {
            "questions": [q.model_dump(mode="json") for q in outcome.questions],
            "error": outcome.error,
        }
    )
    log = (
        "insert into model_run(org_id,ai_model_id,status,input_snapshot,output,"
        "started_at,finished_at,latency_ms) values(%s,%s,%s,%s,%s,now(),now(),%s)"
        " returning id"
    )

    # A failed invocation is part of the Article 12 record: it is how an
    # operator sees a model failing rather than quiet. Reporting the failure
    # rolls this transaction back, so the failed run is written on its own
    # connection, where the rollback cannot reach it.
    if outcome.status == "failed":
        async with tenant_tx(caller) as failure_conn:
            await failure_conn.execute(
                log,
                (
                    caller.org_id,
                    model["id"],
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
                "succeeded",
                Jsonb(outcome.input_snapshot),
                output,
                outcome.latency_ms,
            ),
        )
    ).fetchone()
    assert run

    attributes = {
        row["name"].casefold(): row["id"]
        for row in await (
            await conn.execute(
                "select a.id,a.name from scorecard_attribute a"
                " join scorecard_template t on t.id=a.template_id where t.org_id=%s",
                (caller.org_id,),
            )
        ).fetchall()
    }
    created = []
    for question in outcome.questions:
        prompt = question.prompt.strip()
        if not prompt:
            continue
        tags = [tag.strip() for tag in question.tags if tag.strip()][:20]
        # The model names a criterion in its rationale; link it where the name
        # resolves, and leave it unset rather than guessing when it does not.
        rationale = (question.rationale or "").casefold()
        suggested = next(
            (value for name, value in attributes.items() if name and name in rationale), None
        )
        row = await (
            await conn.execute(
                "insert into interview_question_draft(org_id,job_id,model_run_id,prompt,"
                "guidance,tags,rationale,suggested_attribute_id)"
                " values(%s,%s,%s,%s,%s,%s,%s,%s) returning id,prompt,guidance,tags,rationale",
                (
                    caller.org_id,
                    job["id"],
                    run["id"],
                    prompt[:1000],
                    (question.guidance or "").strip()[:4000] or None,
                    tags,
                    (question.rationale or "").strip()[:2000] or None,
                    suggested,
                ),
            )
        ).fetchone()
        created.append(row)

    if not created:
        raise HTTPException(502, "The model returned nothing usable.")
    return {"drafts": created, "model_run_id": run["id"]}


@router.post("/drafts/{draft_id}/approve", status_code=201)
async def approve_draft(
    draft_id: uuid.UUID, body: DraftDecision, conn: Tx, caller: Caller, admin: Admin
) -> dict[str, uuid.UUID]:
    draft = await (
        await conn.execute(
            "select * from interview_question_draft where id=%s and status='pending' for update",
            (draft_id,),
        )
    ).fetchone()
    if not draft:
        raise HTTPException(404, "No such pending draft.")

    prompt = (body.prompt or draft["prompt"]).strip()
    if not prompt:
        raise HTTPException(422, "The question cannot be blank.")
    guidance = body.guidance if body.guidance is not None else draft["guidance"]
    guidance = (guidance or "").strip() or None
    chosen = body.tags if body.tags is not None else list(draft["tags"])
    tags = [tag.strip() for tag in chosen if tag.strip()][:20]
    attribute_id = (
        body.attribute_id if body.attribute_id is not None else draft["suggested_attribute_id"]
    )
    await _check_attribute(conn, attribute_id)

    # An approval that changed nothing is an acceptance; one that edited the
    # wording is an override, and the register counts them separately.
    edited = (
        prompt != draft["prompt"]
        or guidance != draft["guidance"]
        or tags != list(draft["tags"])
        or attribute_id != draft["suggested_attribute_id"]
    )
    note = (body.note or "").strip() or None
    if edited and not note:
        note = "Approved with edits to the drafted wording."

    question = await (
        await conn.execute(
            "insert into interview_question(org_id,prompt,guidance,tags,attribute_id,created_by)"
            " values(%s,%s,%s,%s,%s,%s) returning id",
            (caller.org_id, prompt, guidance, tags, attribute_id, caller.user_id),
        )
    ).fetchone()
    assert question

    await _record_review(
        conn,
        caller.org_id,
        caller.user_id,
        draft["model_run_id"],
        "overridden" if edited else "accepted",
        not edited,
        note,
    )
    await conn.execute(
        "update interview_question_draft set status='approved',question_id=%s,"
        "decided_by=%s,decided_at=now(),decided_note=%s where id=%s",
        (question["id"], caller.user_id, note, draft_id),
    )
    return {"id": question["id"]}


@router.post("/drafts/{draft_id}/discard")
async def discard_draft(
    draft_id: uuid.UUID, body: DraftDiscard, conn: Tx, caller: Caller, admin: Admin
) -> dict[str, str]:
    draft = await (
        await conn.execute(
            "select * from interview_question_draft where id=%s and status='pending' for update",
            (draft_id,),
        )
    ).fetchone()
    if not draft:
        raise HTTPException(404, "No such pending draft.")

    await _record_review(
        conn, caller.org_id, caller.user_id, draft["model_run_id"], "overridden", False, body.note
    )
    await conn.execute(
        "update interview_question_draft set status='discarded',decided_by=%s,"
        "decided_at=now(),decided_note=%s where id=%s",
        (caller.user_id, body.note, draft_id),
    )
    return {"status": "discarded"}
