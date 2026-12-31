"""The AI register and the human review of what registered models produce.

Migration 0007 made these guarantees and 0040 tightened them: a model runs only
once a named person has approved it, and a decision driven by a high-risk model
cannot be recorded without a human review of that exact run. Until this router
the only way to satisfy either was to write rows by hand, so in practice a
high-risk model could not be used at all.

The register is an administrator's screen. Reviewing is for whoever could make
the decision, which row-level security already knows: a run is visible to anyone
who can see the application it ran on, and reviewable by anyone who can manage
that application's job.
"""

from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal
from typing import Annotated, Any, Literal

import psycopg
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, HttpUrl, field_validator

from ats.api.deps import Caller, Tx, require_role
from ats.api.routers.pipeline import DecisionResult
from ats.core import decisions
from ats.core.auth import SessionContext
from ats.core.decisions import DecisionRefused, DecisionType

router = APIRouter(prefix="/ai", tags=["ai oversight"])
Admin = Annotated[SessionContext, Depends(require_role("owner", "admin"))]

Purpose = Literal[
    "resume_parse", "match_score", "summarization", "question_generation", "translation",
    "transcription", "drafting",
]
RiskTier = Literal["high", "limited", "minimal"]


# ---------------------------------------------------------------------------
# Register
# ---------------------------------------------------------------------------


class ModelFields(BaseModel):
    key: str = Field(min_length=1, max_length=200, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:/-]*$")
    name: str = Field(min_length=1, max_length=200)
    provider: str = Field(min_length=1, max_length=200)
    version: str = Field(min_length=1, max_length=100)
    purpose: Purpose
    risk_tier: RiskTier = "high"
    documentation_url: HttpUrl | None = None

    @field_validator("key", "name", "provider", "version")
    @classmethod
    def _strip(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("must not be blank")
        return value


class RegisteredModel(BaseModel):
    id: uuid.UUID
    key: str
    name: str
    provider: str
    version: str
    purpose: Purpose
    risk_tier: RiskTier
    documentation_url: str | None
    status: Literal["draft", "active", "suspended", "retired"]
    approved_by_name: str | None
    approved_at: dt.datetime | None
    retired_at: dt.datetime | None
    created_at: dt.datetime
    runs: int
    last_run_at: dt.datetime | None
    reviews: int
    overrides: int
    awaiting_review: int


class ModelAction(BaseModel):
    action: Literal["approve", "suspend", "retire"]


_MODEL_SELECT = """
    select m.id, m.key, m.name, m.provider, m.version, m.purpose::text as purpose,
           m.risk_tier, m.documentation_url, m.approved_at, m.retired_at, m.created_at,
           case when m.retired_at is not null then 'retired'
                when m.is_active then 'active'
                when m.approved_at is not null then 'suspended'
                else 'draft' end as status,
           u.full_name as approved_by_name,
           (select count(*) from model_run r where r.ai_model_id = m.id) as runs,
           (select max(r.started_at) from model_run r where r.ai_model_id = m.id) as last_run_at,
           (select count(*) from human_review h join model_run r on r.id = h.model_run_id
             where r.ai_model_id = m.id) as reviews,
           (select count(*) from human_review h join model_run r on r.id = h.model_run_id
             where r.ai_model_id = m.id and h.action = 'overridden') as overrides,
           (select count(*) from model_run r
             where r.ai_model_id = m.id and m.risk_tier = 'high' and r.status = 'succeeded'
               and r.application_id is not null
               and not exists (select 1 from human_review h where h.model_run_id = r.id))
             as awaiting_review
      from ai_model m
      left join app_user u on u.id = m.approved_by
"""


async def _model(conn: Tx, model_id: uuid.UUID) -> RegisteredModel:
    row = await (await conn.execute(_MODEL_SELECT + " where m.id = %s", (model_id,))).fetchone()
    if row is None:
        raise HTTPException(404, "No such model in the register.")
    return RegisteredModel(**row)


def _refusal(exc: psycopg.Error) -> HTTPException:
    text = str(exc).split("\n")[0]
    if "has recorded runs" in text:
        return HTTPException(
            409,
            "This model has recorded runs, so its key, version, provider, purpose and "
            "risk tier are fixed. Register a new version instead.",
        )
    if "is retired" in text or "ai_model_retired_inactive" in text:
        return HTTPException(409, "This model is retired. Register a new version instead.")
    if isinstance(exc, psycopg.errors.UniqueViolation):
        return HTTPException(409, "A model with that key and version is already registered.")
    if isinstance(exc, psycopg.errors.InsufficientPrivilege):
        return HTTPException(403, "Only an owner or administrator can change the AI register.")
    return HTTPException(422, text)


@router.get("/models", response_model=list[RegisteredModel])
async def list_models(conn: Tx, caller: Caller, admin: Admin) -> list[RegisteredModel]:
    """The inventory the AI Act expects an operator to keep, with how it is used.

    The override rate is here on purpose. Reviewers who never disagree with a
    model are the warning sign, not the reassurance.
    """
    rows = await (
        await conn.execute(_MODEL_SELECT + " order by m.retired_at nulls first, m.name, m.version")
    ).fetchall()
    return [RegisteredModel(**row) for row in rows]


@router.post("/models", response_model=RegisteredModel, status_code=201)
async def register_model(
    body: ModelFields, conn: Tx, caller: Caller, admin: Admin
) -> RegisteredModel:
    """Registered inactive. Approval is a separate act by a named person."""
    try:
        async with conn.transaction():
            row = await (
                await conn.execute(
                    """
                    insert into ai_model (org_id, key, name, provider, version, purpose,
                                          risk_tier, documentation_url, is_active)
                    values (%s,%s,%s,%s,%s,%s,%s,%s,false)
                    returning id
                    """,
                    (
                        caller.org_id,
                        body.key,
                        body.name,
                        body.provider,
                        body.version,
                        body.purpose,
                        body.risk_tier,
                        str(body.documentation_url) if body.documentation_url else None,
                    ),
                )
            ).fetchone()
    except psycopg.Error as exc:
        raise _refusal(exc) from None
    assert row is not None
    return await _model(conn, row["id"])


@router.put("/models/{model_id}", response_model=RegisteredModel)
async def edit_model(
    model_id: uuid.UUID, body: ModelFields, conn: Tx, caller: Caller, admin: Admin
) -> RegisteredModel:
    try:
        async with conn.transaction():
            row = await (
                await conn.execute(
                    """
                    update ai_model
                       set key=%s, name=%s, provider=%s, version=%s, purpose=%s,
                           risk_tier=%s, documentation_url=%s
                     where id=%s
                    returning id
                    """,
                    (
                        body.key,
                        body.name,
                        body.provider,
                        body.version,
                        body.purpose,
                        body.risk_tier,
                        str(body.documentation_url) if body.documentation_url else None,
                        model_id,
                    ),
                )
            ).fetchone()
    except psycopg.Error as exc:
        raise _refusal(exc) from None
    if row is None:
        raise HTTPException(404, "No such model in the register.")
    return await _model(conn, model_id)


@router.post("/models/{model_id}/actions", response_model=RegisteredModel)
async def model_action(
    model_id: uuid.UUID, body: ModelAction, conn: Tx, caller: Caller, admin: Admin
) -> RegisteredModel:
    """Approve, suspend or retire. The database stamps who approved and when."""
    current = await _model(conn, model_id)
    if current.status == "retired":
        raise HTTPException(409, "This model is retired. Register a new version instead.")
    statement = {
        "approve": "update ai_model set is_active = true where id = %s",
        "suspend": "update ai_model set is_active = false where id = %s",
        "retire": "update ai_model set is_active = false, retired_at = now() where id = %s",
    }[body.action]
    try:
        async with conn.transaction():
            await conn.execute(statement, (model_id,))
    except psycopg.Error as exc:
        raise _refusal(exc) from None
    return await _model(conn, model_id)


# ---------------------------------------------------------------------------
# Review
# ---------------------------------------------------------------------------


class QueueItem(BaseModel):
    model_run_id: uuid.UUID
    application_id: uuid.UUID
    candidate_id: uuid.UUID
    candidate_name: str | None
    job_id: uuid.UUID
    job_title: str
    application_status: str
    stage_name: str | None
    model_name: str
    model_version: str
    purpose: Purpose
    risk_tier: RiskTier
    score: Decimal | None
    started_at: dt.datetime
    reviews: int
    last_review_action: str | None
    decided: bool
    can_review: bool


class ScoreFactor(BaseModel):
    factor_key: str
    factor_label: str
    weight: Decimal
    value: Decimal
    contribution: Decimal
    evidence: str | None


class ReviewRow(BaseModel):
    id: uuid.UUID
    reviewer_name: str | None
    action: Literal["accepted", "overridden", "ignored"]
    agreed: bool
    rationale: str | None
    reviewed_at: dt.datetime


class LinkedDecision(BaseModel):
    id: uuid.UUID
    decision_type: str
    is_automated: bool
    human_review_id: uuid.UUID | None
    occurred_at: dt.datetime
    reason_label: str | None
    to_stage: str | None


class RunDetail(QueueItem):
    model_id: uuid.UUID
    model_key: str
    documentation_url: str | None
    job_stage_id: uuid.UUID | None
    status: str
    status_reason: str | None
    output: Any
    factors: list[ScoreFactor]
    history: list[ReviewRow]
    decisions: list[LinkedDecision]


class ReviewDecision(BaseModel):
    """What happens to the application as a result of this review."""

    type: Literal["advance", "reject"]
    to_stage_id: uuid.UUID | None = None
    reason_code_id: uuid.UUID | None = None
    note: str | None = Field(default=None, max_length=4000)


class NewReview(BaseModel):
    action: Literal["accepted", "overridden", "ignored"]
    rationale: str | None = Field(default=None, max_length=4000)
    decision: ReviewDecision | None = None


class ReviewResult(BaseModel):
    review_id: uuid.UUID
    decision: DecisionResult | None


_RUN_SELECT = """
    select r.id as model_run_id, r.application_id, r.status::text as status,
           r.status_reason, r.output, r.score, r.started_at,
           a.candidate_id, a.job_id, a.status::text as application_status,
           a.current_stage_id as job_stage_id, s.name as stage_name,
           nullif(trim(concat_ws(' ', c.first_name, c.last_name)), '') as candidate_name,
           j.title as job_title,
           m.id as model_id, m.key as model_key, m.name as model_name,
           m.version as model_version, m.purpose::text as purpose, m.risk_tier,
           m.documentation_url,
           (select count(*) from human_review h where h.model_run_id = r.id) as reviews,
           (select h.action::text from human_review h where h.model_run_id = r.id
             order by h.reviewed_at desc, h.id desc limit 1) as last_review_action,
           exists (select 1 from decision d where d.model_run_id = r.id) as decided,
           can_manage_job(a.job_id) as can_review
      from model_run r
      join ai_model m on m.id = r.ai_model_id
      join application a on a.id = r.application_id
      join candidate c on c.id = a.candidate_id
      join job j on j.id = a.job_id
      left join job_stage s on s.id = a.current_stage_id
"""


@router.get("/reviews", response_model=list[QueueItem])
async def review_queue(
    conn: Tx,
    caller: Caller,
    state: Literal["pending", "reviewed", "all"] = "pending",
    limit: int = 100,
) -> list[QueueItem]:
    """Model output about applications the caller can see.

    Pending means a high-risk model scored a live application and nobody has
    reviewed it yet: exactly the set the database will not let anyone act on.
    """
    where = {
        "pending": "r.status = 'succeeded' and m.risk_tier = 'high' and a.status = 'active'"
        " and not exists (select 1 from human_review h where h.model_run_id = r.id)",
        "reviewed": "exists (select 1 from human_review h where h.model_run_id = r.id)",
        "all": "true",
    }[state]
    rows = await (
        await conn.execute(
            _RUN_SELECT + f" where {where} order by r.started_at desc, r.id desc limit %s",
            (max(1, min(limit, 500)),),
        )
    ).fetchall()
    return [QueueItem(**row) for row in rows]


async def _run(conn: Tx, run_id: uuid.UUID) -> RunDetail:
    row = await (await conn.execute(_RUN_SELECT + " where r.id = %s", (run_id,))).fetchone()
    if row is None:
        raise HTTPException(404, "No accessible model run.")
    factors = await (
        await conn.execute(
            "select factor_key, factor_label, weight, value, contribution, evidence"
            " from score_component where model_run_id = %s order by position, factor_key",
            (run_id,),
        )
    ).fetchall()
    history = await (
        await conn.execute(
            "select h.id, u.full_name as reviewer_name, h.action::text as action, h.agreed,"
            " h.rationale, h.reviewed_at"
            " from human_review h left join app_user u on u.id = h.reviewer_id"
            " where h.model_run_id = %s order by h.reviewed_at, h.id",
            (run_id,),
        )
    ).fetchall()
    linked = await (
        await conn.execute(
            "select d.id, d.decision_type::text as decision_type, d.is_automated,"
            " d.human_review_id, d.occurred_at, rc.label as reason_label, ts.name as to_stage"
            " from decision d"
            " left join reason_code rc on rc.id = d.reason_code_id"
            " left join job_stage ts on ts.id = d.to_stage_id"
            " where d.model_run_id = %s order by d.occurred_at, d.id",
            (run_id,),
        )
    ).fetchall()
    return RunDetail(
        **row,
        factors=[ScoreFactor(**f) for f in factors],
        history=[ReviewRow(**h) for h in history],
        decisions=[LinkedDecision(**d) for d in linked],
    )


@router.get("/runs/{run_id}", response_model=RunDetail)
async def run_detail(run_id: uuid.UUID, conn: Tx, caller: Caller) -> RunDetail:
    """Everything a reviewer needs to disagree: the score, why, and what was done."""
    return await _run(conn, run_id)


def _unprocessable(code: str, message: str) -> HTTPException:
    return HTTPException(422, detail={"code": code, "message": message})


@router.post("/runs/{run_id}/reviews", response_model=ReviewResult, status_code=201)
async def review_run(run_id: uuid.UUID, body: NewReview, conn: Tx, caller: Caller) -> ReviewResult:
    """Record a review and, optionally, the decision it leads to, atomically.

    Accepting lets the system's decision stand, so it is recorded as automated
    and cites the review that authorized it. Overriding records the reviewer's
    own decision, still linked to the run and review so the register can show
    what the model said and what a person did instead. Setting output aside
    decides nothing.
    """
    rationale = (body.rationale or "").strip() or None
    if body.action == "overridden" and rationale is None:
        raise _unprocessable("rationale_required", "Say why you are overriding the model.")
    if body.action == "ignored" and body.decision is not None:
        raise _unprocessable(
            "decision_not_allowed",
            "Setting the output aside records no decision. Move the candidate from the board.",
        )
    if body.decision and body.decision.type == "advance" and body.decision.to_stage_id is None:
        raise _unprocessable("stage_required", "Advancing needs a target stage.")

    # Serialize reviews of one run. The run itself is append-only, so it cannot
    # be locked with FOR UPDATE; an advisory lock on its id does the same job.
    await conn.execute("select pg_advisory_xact_lock(hashtextextended(%s, 0))", (str(run_id),))
    run = await _run(conn, run_id)
    if run.status != "succeeded":
        raise HTTPException(409, "This model run did not complete, so there is nothing to review.")
    if run.decided:
        raise HTTPException(409, "A decision has already been recorded from this model run.")
    if not run.can_review:
        raise HTTPException(403, "Reviewing needs permission to manage this job.")
    if body.decision and run.application_status != "active":
        raise HTTPException(409, "This application is closed. Reopen it before deciding.")

    try:
        async with conn.transaction():
            review = await (
                await conn.execute(
                    """
                    insert into human_review (org_id, model_run_id, reviewer_id, action,
                                              agreed, rationale)
                    values (%s,%s,%s,%s,%s,%s)
                    returning id
                    """,
                    (
                        caller.org_id,
                        run_id,
                        caller.user_id,
                        body.action,
                        body.action == "accepted",
                        rationale,
                    ),
                )
            ).fetchone()
            assert review is not None
            state: decisions.ApplicationState | None = None
            if body.decision is not None:
                state = await decisions.record(
                    conn,
                    caller,
                    application_id=run.application_id,
                    decision_type=DecisionType(body.decision.type),
                    to_stage_id=body.decision.to_stage_id,
                    reason_code_id=body.decision.reason_code_id,
                    note=body.decision.note,
                    is_automated=body.action == "accepted",
                    model_run_id=run_id,
                    human_review_id=review["id"],
                )
    except DecisionRefused as exc:
        raise _unprocessable(exc.code, str(exc)) from None
    except decisions.ApplicationNotFound:
        raise HTTPException(404, "No accessible application.") from None
    except psycopg.errors.InsufficientPrivilege:
        raise HTTPException(403, "Reviewing needs permission to manage this job.") from None

    return ReviewResult(
        review_id=review["id"],
        decision=(
            DecisionResult(
                application_id=state.application_id,
                decision_id=state.decision_id,
                status=state.status,
                current_stage_id=state.current_stage_id,
                current_stage_name=state.current_stage_name,
            )
            if state
            else None
        ),
    )
