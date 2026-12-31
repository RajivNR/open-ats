"""Approving requisitions before they open.

The rules live in the database (migration 0052): who may submit, decide or
withdraw, the order approvers decide in, and that an unapproved job cannot
open. These routes read the state and translate the database's refusals.
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Annotated, Any, Literal

import psycopg
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from ats.api.deps import Caller, Tx, require_role
from ats.core.auth import SessionContext

router = APIRouter(tags=["requisition approvals"])
Admin = Annotated[SessionContext, Depends(require_role("owner", "admin"))]


def refusal(exc: psycopg.Error) -> HTTPException:
    """The database's reason, as the matching HTTP error."""
    message = str(exc).splitlines()[0].rstrip(".") + "."
    if isinstance(exc, psycopg.errors.InsufficientPrivilege):
        return HTTPException(status.HTTP_403_FORBIDDEN, message)
    if isinstance(exc, psycopg.errors.NoDataFound):
        return HTTPException(status.HTTP_404_NOT_FOUND, message)
    if isinstance(exc, psycopg.errors.CheckViolation):
        return HTTPException(422, message)
    if isinstance(exc, psycopg.errors.RestrictViolation):
        return HTTPException(status.HTTP_409_CONFLICT, message)
    raise exc


class Approver(BaseModel):
    user_id: uuid.UUID
    full_name: str | None
    email: str


class Policy(BaseModel):
    require_approval: bool
    approvers: list[Approver]


class PolicyChange(BaseModel):
    require_approval: bool
    approver_ids: list[uuid.UUID] = Field(default_factory=list, max_length=10)


async def _people(conn: Tx, ids: list[uuid.UUID]) -> list[Approver]:
    if not ids:
        return []
    rows = await (
        await conn.execute(
            "select u.id as user_id, u.full_name, u.email::text as email"
            " from unnest(%s::uuid[]) with ordinality as t(id, ord)"
            " join app_user u on u.id = t.id order by t.ord",
            (ids,),
        )
    ).fetchall()
    return [Approver(**row) for row in rows]


async def _policy(conn: Tx) -> Policy:
    row = await (
        await conn.execute(
            "select require_approval, default_approvers from requisition_approval_policy"
        )
    ).fetchone()
    if row is None:
        return Policy(require_approval=False, approvers=[])
    return Policy(
        require_approval=row["require_approval"],
        approvers=await _people(conn, row["default_approvers"]),
    )


@router.get("/settings/requisition-approvals", response_model=Policy)
async def get_policy(conn: Tx, caller: Caller) -> Policy:
    return await _policy(conn)


@router.put("/settings/requisition-approvals", response_model=Policy)
async def set_policy(body: PolicyChange, conn: Tx, caller: Caller, admin: Admin) -> Policy:
    try:
        async with conn.transaction():
            await conn.execute(
                "select set_requisition_approval_policy(%s, %s)",
                (body.require_approval, body.approver_ids),
            )
    except psycopg.Error as exc:
        raise refusal(exc) from None
    return await _policy(conn)


class Step(BaseModel):
    position: int
    approver: Approver
    status: Literal["pending", "approved", "rejected", "skipped"]
    decided_at: dt.datetime | None
    note: str | None
    # The step waiting for a decision now.
    is_current: bool


class Round(BaseModel):
    round: int
    outcome: Literal["pending", "approved", "rejected", "withdrawn"]
    submitted_by_name: str | None
    submitted_at: dt.datetime
    note: str | None
    decided_at: dt.datetime | None
    # The terms approvers were asked to agree to, as they stood at submission.
    snapshot: dict[str, Any]
    steps: list[Step]


class JobApproval(BaseModel):
    require_approval: bool
    default_approvers: list[Approver]
    # Whether an earlier round approved the job, so it may open without another.
    approved: bool
    rounds: list[Round]
    # What the caller may do now.
    can_submit: bool
    can_withdraw: bool
    can_decide: bool


@router.get("/jobs/{job_id}/approval", response_model=JobApproval)
async def job_approval(job_id: uuid.UUID, conn: Tx, caller: Caller) -> JobApproval:
    job = await (
        await conn.execute(
            "select status::text as status, can_manage_job(id) as can_manage"
            " from job where id = %s",
            (job_id,),
        )
    ).fetchone()
    if job is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such requisition.")
    policy = await _policy(conn)
    rounds = await (
        await conn.execute(
            "select r.id, r.round, r.outcome::text as outcome, u.full_name as submitted_by_name,"
            " r.submitted_at, r.note, r.decided_at, r.snapshot"
            " from requisition_approval_round r left join app_user u on u.id = r.submitted_by"
            " where r.job_id = %s order by r.round desc",
            (job_id,),
        )
    ).fetchall()
    steps = await (
        await conn.execute(
            "select s.round_id, s.position, s.status::text as status, s.decided_at, s.note,"
            " u.id as user_id, u.full_name, u.email::text as email"
            " from requisition_approval s join app_user u on u.id = s.approver_id"
            " where s.job_id = %s order by s.position",
            (job_id,),
        )
    ).fetchall()
    built: list[Round] = []
    can_decide = False
    for row in rounds:
        mine = [s for s in steps if s["round_id"] == row["id"]]
        current = next((s["position"] for s in mine if s["status"] == "pending"), None)
        round_steps = [
            Step(
                position=s["position"],
                approver=Approver(user_id=s["user_id"], full_name=s["full_name"], email=s["email"]),
                status=s["status"],
                decided_at=s["decided_at"],
                note=s["note"],
                is_current=row["outcome"] == "pending" and s["position"] == current,
            )
            for s in mine
        ]
        if row["outcome"] == "pending":
            can_decide = any(
                step.is_current and step.approver.user_id == caller.user_id for step in round_steps
            )
        built.append(Round(**{k: v for k, v in row.items() if k != "id"}, steps=round_steps))
    pending = any(r.outcome == "pending" for r in built)
    default_approvers = policy.approvers
    if not built:
        # A copy that has not been submitted yet starts from the chain that
        # approved its original (0074), less anyone who has since left. The
        # original's own policy decides whether the caller may read that chain.
        earlier = await (
            await conn.execute(
                """
                select s.approver_id
                  from job j
                  join requisition_approval_round r on r.job_id = j.copied_from_job_id
                   and r.outcome = 'approved'
                  join requisition_approval s on s.round_id = r.id
                  join membership m on m.org_id = s.org_id and m.user_id = s.approver_id
                   and m.is_active
                 where j.id = %s
                   and r.round = (select max(x.round) from requisition_approval_round x
                                   where x.job_id = r.job_id and x.outcome = 'approved')
                 order by s.position
                """,
                (job_id,),
            )
        ).fetchall()
        if earlier:
            default_approvers = await _people(conn, [row["approver_id"] for row in earlier])
    return JobApproval(
        require_approval=policy.require_approval,
        default_approvers=default_approvers,
        approved=any(r.outcome == "approved" for r in built),
        rounds=built,
        can_submit=bool(job["can_manage"]) and job["status"] == "draft",
        can_withdraw=bool(job["can_manage"]) and pending,
        can_decide=can_decide,
    )


class Submission(BaseModel):
    approver_ids: list[uuid.UUID] = Field(min_length=1, max_length=10)
    note: str | None = Field(default=None, max_length=2000)


class Decision(BaseModel):
    approve: bool
    note: str | None = Field(default=None, max_length=2000)


class Withdrawal(BaseModel):
    note: str | None = Field(default=None, max_length=2000)


@router.post("/jobs/{job_id}/approval/submit", response_model=JobApproval)
async def submit(job_id: uuid.UUID, body: Submission, conn: Tx, caller: Caller) -> JobApproval:
    """Send a draft job to its approvers, in the order given."""
    try:
        async with conn.transaction():
            await conn.execute(
                "select submit_requisition_for_approval(%s, %s, %s)",
                (job_id, body.approver_ids, body.note),
            )
    except psycopg.Error as exc:
        raise refusal(exc) from None
    return await job_approval(job_id, conn, caller)


@router.post("/jobs/{job_id}/approval/decision", response_model=JobApproval)
async def decide(job_id: uuid.UUID, body: Decision, conn: Tx, caller: Caller) -> JobApproval:
    """Approve or send back, when it is the caller's turn. Rejecting needs a reason."""
    try:
        async with conn.transaction():
            await conn.execute(
                "select decide_requisition(%s, %s, %s)", (job_id, body.approve, body.note)
            )
    except psycopg.Error as exc:
        raise refusal(exc) from None
    return await job_approval(job_id, conn, caller)


@router.post("/jobs/{job_id}/approval/withdraw", response_model=JobApproval)
async def withdraw(job_id: uuid.UUID, body: Withdrawal, conn: Tx, caller: Caller) -> JobApproval:
    """Take a job back to draft, for example to change its pay."""
    try:
        async with conn.transaction():
            await conn.execute("select withdraw_requisition_approval(%s, %s)", (job_id, body.note))
    except psycopg.Error as exc:
        raise refusal(exc) from None
    return await job_approval(job_id, conn, caller)


class AwaitingMe(BaseModel):
    job_id: uuid.UUID
    reference: str
    title: str
    round: int
    submitted_by_name: str | None
    submitted_at: dt.datetime
    position: int
    steps: int


@router.get("/approvals/requisitions", response_model=list[AwaitingMe])
async def awaiting_me(conn: Tx, caller: Caller) -> list[AwaitingMe]:
    """Jobs waiting for the caller's decision."""
    rows = await (
        await conn.execute(
            "select job_id, reference, title, round, submitted_by_name, submitted_at,"
            " step_position as position, steps from my_requisition_approvals()"
        )
    ).fetchall()
    return [AwaitingMe(**row) for row in rows]


class OfferAwaitingMe(BaseModel):
    offer_id: uuid.UUID
    application_id: uuid.UUID
    candidate_id: uuid.UUID
    candidate_name: str
    job_title: str
    base_salary: float | None
    currency: str | None
    pay_interval: str | None
    bonus: float | None = None
    equity: str | None = None
    start_date: dt.date | None = None
    drafted_by_name: str | None
    waiting_since: dt.datetime
    # In an approval chain (0095): this step, of how many.
    step_label: str | None = None
    step_position: int | None = None
    steps: int | None = None
    chained: bool = False


@router.get("/approvals/offers", response_model=list[OfferAwaitingMe])
async def offers_awaiting_me(conn: Tx, caller: Caller) -> list[OfferAwaitingMe]:
    """Offers waiting on the caller: their turn in an offer's approval chain or,
    for an offer with no chain, any owner or administrator but its author. The
    same people the offer_step and offer_approval team notices email."""
    rows = await (await conn.execute("select * from my_offer_approvals()")).fetchall()
    return [OfferAwaitingMe(**row) for row in rows]
