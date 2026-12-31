"""Offer approval chains, the start checklist, and how offers end (migration 0095).

An organization sets its offer approvers in order under Settings: named
members or the job's hiring manager, each perhaps only above a base salary or
for one department. Submitting an offer builds its chain from those rules,
and each approver decides in turn from their Overview. With no rules, any
owner or administrator but the author approves, as before.
"""

from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal
from typing import Annotated, Literal

import psycopg
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, model_validator

from ats.api.deps import Caller, Tx, require_role
from ats.core.auth import SessionContext

router = APIRouter(tags=["offers"])
Admin = Annotated[SessionContext, Depends(require_role("owner", "admin"))]
Manager = Annotated[SessionContext, Depends(require_role("owner", "admin", "recruiter"))]


class OfferApprovalRule(BaseModel):
    label: str | None = Field(default=None, max_length=80)
    approver_kind: Literal["member", "hiring_manager"]
    approver_id: uuid.UUID | None = None
    min_base_salary: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=2)
    currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    department_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def _shape(self) -> OfferApprovalRule:
        if self.approver_kind == "member" and self.approver_id is None:
            raise ValueError("Choose who approves at this step.")
        if self.approver_kind == "hiring_manager":
            self.approver_id = None
        if (self.min_base_salary is None) != (self.currency is None):
            raise ValueError("A pay threshold needs both an amount and its currency.")
        return self


class OfferApprovalRuleRow(OfferApprovalRule):
    id: uuid.UUID
    position: int
    approver_name: str | None
    department_name: str | None


class OfferApprovalRules(BaseModel):
    rules: list[OfferApprovalRule] = Field(max_length=20)


class StepDecision(BaseModel):
    approve: bool
    note: str | None = Field(default=None, max_length=2000)


class ChecklistItem(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    for_candidate: bool = False
    due_days_before_start: int = Field(default=3, ge=0, le=90)


class ChecklistItemRow(ChecklistItem):
    id: uuid.UUID
    position: int


class Checklist(BaseModel):
    items: list[ChecklistItem] = Field(max_length=50)


class ReasonCount(BaseModel):
    label: str
    count: int


class OfferInsights(BaseModel):
    since: dt.date
    made: int
    accepted: int
    declined: int
    rescinded: int
    still_open: int
    # Of offers that reached the candidate and were answered.
    acceptance_rate: float | None
    # From extended to the candidate's answer.
    median_days_to_answer: float | None
    # Offers revised after they were first drafted, and asks recorded.
    revised: int
    asks: int
    decline_reasons: list[ReasonCount]


async def _rules(conn: Tx) -> list[OfferApprovalRuleRow]:
    rows = await (
        await conn.execute(
            """
            select r.id, r.position, r.label, r.approver_kind, r.approver_id,
                   u.full_name as approver_name, r.min_base_salary, r.currency::text as currency,
                   r.department_id, d.name as department_name
              from offer_approval_rule r
              left join app_user u on u.id = r.approver_id
              left join department d on d.id = r.department_id
             order by r.position
            """
        )
    ).fetchall()
    return [OfferApprovalRuleRow(**row) for row in rows]


@router.get("/settings/offer-approvals", response_model=list[OfferApprovalRuleRow])
async def offer_approval_rules(conn: Tx, caller: Caller) -> list[OfferApprovalRuleRow]:
    return await _rules(conn)


@router.put("/settings/offer-approvals", response_model=list[OfferApprovalRuleRow])
async def save_offer_approval_rules(
    body: OfferApprovalRules, conn: Tx, caller: Caller, admin: Admin
) -> list[OfferApprovalRuleRow]:
    """The whole chain, in order, replacing what was there. Offers already
    waiting keep the chain they were submitted with."""
    members = {r.approver_id for r in body.rules if r.approver_id}
    if members:
        found = await (
            await conn.execute(
                "select count(*)::int as n from membership where org_id = current_org_id()"
                " and is_active and user_id = any(%s)",
                (list(members),),
            )
        ).fetchone()
        if not found or found["n"] != len(members):
            raise HTTPException(422, "Every approver must be an active member.")
    await conn.execute("delete from offer_approval_rule")
    for position, rule in enumerate(body.rules, start=1):
        await conn.execute(
            """
            insert into offer_approval_rule (org_id, position, label, approver_kind, approver_id,
                                             min_base_salary, currency, department_id, created_by)
            values (current_org_id(), %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (position, (rule.label or "").strip() or None, rule.approver_kind, rule.approver_id,
             rule.min_base_salary, rule.currency, rule.department_id, caller.user_id),
        )
    return await _rules(conn)


@router.post("/approvals/offers/{offer_id}/decide")
async def decide_offer(
    offer_id: uuid.UUID, body: StepDecision, conn: Tx, caller: Caller
) -> dict[str, str]:
    """The approver whose turn it is approves, or sends the offer back with why."""
    try:
        row = await (
            await conn.execute(
                "select decide_offer_step(%s, %s, %s) as outcome",
                (offer_id, body.approve, body.note),
            )
        ).fetchone()
    except psycopg.errors.InsufficientPrivilege as exc:
        raise HTTPException(403, str(exc).splitlines()[0]) from None
    except (psycopg.errors.NoDataFound, psycopg.errors.CheckViolation) as exc:
        raise HTTPException(409, str(exc).splitlines()[0]) from None
    assert row is not None
    return {"outcome": str(row["outcome"])}


async def _checklist(conn: Tx) -> list[ChecklistItemRow]:
    await conn.execute("select onboarding_default_items(current_org_id())")
    rows = await (
        await conn.execute(
            "select id, position, title, for_candidate, due_days_before_start"
            " from onboarding_template_item order by position"
        )
    ).fetchall()
    return [ChecklistItemRow(**row) for row in rows]


@router.get("/settings/onboarding-checklist", response_model=list[ChecklistItemRow])
async def onboarding_checklist(conn: Tx, caller: Caller) -> list[ChecklistItemRow]:
    return await _checklist(conn)


@router.put("/settings/onboarding-checklist", response_model=list[ChecklistItemRow])
async def save_onboarding_checklist(
    body: Checklist, conn: Tx, caller: Caller, admin: Admin
) -> list[ChecklistItemRow]:
    """The checklist each new starter gets from now; anyone already being
    prepared keeps theirs."""
    if not body.items:
        raise HTTPException(422, "Keep at least one item.")
    await conn.execute("delete from onboarding_template_item")
    for position, item in enumerate(body.items, start=1):
        await conn.execute(
            "insert into onboarding_template_item (org_id, position, title, for_candidate,"
            " due_days_before_start) values (current_org_id(), %s, %s, %s, %s)",
            (position, item.title.strip(), item.for_candidate, item.due_days_before_start),
        )
    return await _checklist(conn)


@router.get("/offers/insights", response_model=OfferInsights)
async def offer_insights(
    conn: Tx, caller: Caller, manager: Manager, days: int = 365
) -> OfferInsights:
    """How offers ended over a period, across the jobs the caller manages."""
    days = max(7, min(days, 1095))
    since = dt.datetime.now(dt.UTC) - dt.timedelta(days=days)
    row = await (
        await conn.execute(
            """
            with mine as (
              select o.* from offer o join application a on a.id = o.application_id
               where can_manage_job(a.job_id) and o.created_at >= %(since)s
            )
            select count(*)::int as made,
                   count(*) filter (where status = 'accepted')::int as accepted,
                   count(*) filter (where status = 'declined')::int as declined,
                   count(*) filter (where status = 'rescinded')::int as rescinded,
                   count(*) filter (where status in ('draft', 'pending_approval', 'approved',
                                                     'extended'))::int as still_open,
                   (select percentile_cont(0.5) within group (order by
                           extract(epoch from decided_at - extended_at) / 86400)
                      from mine where status in ('accepted', 'declined')
                        and extended_at is not null and decided_at is not null)
                     as median_days_to_answer,
                   (select count(distinct e.offer_id)::int from offer_event e
                     where e.offer_id in (select id from mine) and e.kind = 'revised') as revised,
                   (select count(*)::int from offer_event e
                     where e.offer_id in (select id from mine) and e.kind = 'candidate_asked')
                     as asks
              from mine
            """,
            {"since": since},
        )
    ).fetchone()
    assert row is not None
    reasons = await (
        await conn.execute(
            """
            select coalesce(rc.label, 'No reason recorded') as label, count(*)::int as count
              from decision d
              join application a on a.id = d.application_id
              left join reason_code rc on rc.id = d.reason_code_id
             where d.decision_type = 'offer_decline' and d.occurred_at >= %s
               and can_manage_job(a.job_id)
             group by 1 order by 2 desc, 1
            """,
            (since,),
        )
    ).fetchall()
    answered = row["accepted"] + row["declined"]
    median = row["median_days_to_answer"]
    return OfferInsights(
        since=since.date(),
        made=row["made"],
        accepted=row["accepted"],
        declined=row["declined"],
        rescinded=row["rescinded"],
        still_open=row["still_open"],
        acceptance_rate=round(row["accepted"] / answered, 3) if answered else None,
        median_days_to_answer=round(float(median), 1) if median is not None else None,
        revised=row["revised"],
        asks=row["asks"],
        decline_reasons=[ReasonCount(**r) for r in reasons],
    )
