"""Versioned offer actions and their corresponding immutable decisions."""

from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal
from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from psycopg.rows import DictRow
from pydantic import AwareDatetime, BaseModel, Field

from ats.api.deps import Caller, Tx
from ats.api.routers.pipeline import DispositionRequest, _disposition
from ats.core.decisions import DecisionType

router = APIRouter(prefix="/applications", tags=["offers"])


class OfferTerms(BaseModel):
    base_salary: Decimal = Field(ge=0, max_digits=12, decimal_places=2)
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    pay_interval: Literal["hour", "day", "week", "month", "year"] = "year"
    equity: str | None = Field(default=None, max_length=4000)
    bonus: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=2)
    start_date: dt.date | None = None
    expires_at: AwareDatetime | None = None


class OfferEdit(OfferTerms):
    # Why the terms changed, kept in the offer's history (0095).
    reason: str | None = Field(default=None, max_length=2000)


class ApprovalStep(BaseModel):
    position: int
    label: str | None
    approver_id: uuid.UUID
    approver_name: str | None
    status: str
    decided_at: dt.datetime | None
    note: str | None
    current: bool


class OfferRow(OfferTerms):
    id: uuid.UUID
    application_id: uuid.UUID
    status: str
    approved_by: uuid.UUID | None
    created_by: uuid.UUID | None
    extended_at: dt.datetime | None
    decided_at: dt.datetime | None
    created_at: dt.datetime
    # The latest submission's approval chain, if the organization has one (0095).
    approval_steps: list[ApprovalStep] = []


class OfferEventRow(BaseModel):
    kind: str
    changes: list[dict[str, Any]]
    note: str | None
    actor_name: str | None
    at: dt.datetime


class CandidateAsk(BaseModel):
    """What the candidate came back asking for."""

    ask: str = Field(min_length=1, max_length=2000)
    base_salary: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=2)
    start_date: dt.date | None = None
    # Return the offer to draft so it can be revised.
    revise: bool = False


async def _steps(conn: Tx, offer_id: uuid.UUID) -> list[ApprovalStep]:
    rows = await (
        await conn.execute(
            """
            select s.position, s.label, s.approver_id, u.full_name as approver_name,
                   s.status, s.decided_at, s.note,
                   s.status = 'pending' and s.position = (
                     select min(x.position) from offer_approval_step x
                      where x.offer_id = s.offer_id and x.round = s.round
                        and x.status = 'pending') as current
              from offer_approval_step s
              left join app_user u on u.id = s.approver_id
             where s.offer_id = %s
               and s.round = (select max(round) from offer_approval_step where offer_id = %s)
             order by s.position
            """,
            (offer_id, offer_id),
        )
    ).fetchall()
    return [ApprovalStep(**row) for row in rows]


async def _row(conn: Tx, row: DictRow) -> OfferRow:
    return OfferRow(**row, approval_steps=await _steps(conn, row["id"]))


class OfferAction(BaseModel):
    expected_status: str
    action: Literal[
        "submit", "approve", "return_to_draft", "extend", "accept", "decline", "rescind"
    ]
    reason_code_id: uuid.UUID | None = None
    note: str | None = Field(default=None, max_length=4000)


async def managed_application(conn: Tx, application_id: uuid.UUID) -> DictRow:
    row = await (
        await conn.execute(
            "select * from application where id=%s and can_manage_job(job_id) for update",
            (application_id,),
        )
    ).fetchone()
    if row is None:
        raise HTTPException(404, "No accessible application.")
    return row


@router.get("/{application_id}/offers", response_model=list[OfferRow])
async def list_offers(application_id: uuid.UUID, conn: Tx, caller: Caller) -> list[OfferRow]:
    await managed_application(conn, application_id)
    rows = await (
        await conn.execute(
            "select * from offer where application_id=%s order by created_at desc",
            (application_id,),
        )
    ).fetchall()
    return [await _row(conn, row) for row in rows]


@router.post("/{application_id}/offers", response_model=OfferRow, status_code=201)
async def create_offer(
    application_id: uuid.UUID,
    body: OfferTerms,
    conn: Tx,
    caller: Caller,
) -> OfferRow:
    application = await managed_application(conn, application_id)
    if application["status"] != "active":
        raise HTTPException(409, "An offer needs an active application.")
    existing = await (
        await conn.execute(
            "select id from offer"
            " where application_id=%s and status not in ('declined','rescinded')",
            (application_id,),
        )
    ).fetchone()
    if existing:
        raise HTTPException(409, "Resolve the existing offer before creating another.")
    if body.expires_at and body.expires_at <= dt.datetime.now(dt.UTC):
        raise HTTPException(422, "Expiry must be in the future.")
    fields = body.model_dump()
    row = await (
        await conn.execute(
            f"insert into offer(org_id,application_id,created_by,{','.join(fields)})"
            f" values(%s,%s,%s,{','.join(['%s'] * len(fields))}) returning *",
            [caller.org_id, application_id, caller.user_id, *fields.values()],
        )
    ).fetchone()
    assert row
    return await _row(conn, row)


@router.put("/{application_id}/offers/{offer_id}", response_model=OfferRow)
async def edit_offer(
    application_id: uuid.UUID,
    offer_id: uuid.UUID,
    body: OfferEdit,
    conn: Tx,
    caller: Caller,
) -> OfferRow:
    await managed_application(conn, application_id)
    if body.expires_at and body.expires_at <= dt.datetime.now(dt.UTC):
        raise HTTPException(422, "Expiry must be in the future.")
    # The history trigger records what changed, with this as why.
    await conn.execute(
        "select set_config('ats.offer_reason', %s, true)", ((body.reason or "").strip(),)
    )
    fields = body.model_dump(exclude={"reason"})
    row = await (
        await conn.execute(
            f"update offer set {','.join(f'{key}=%s' for key in fields)},updated_at=now()"
            " where id=%s and application_id=%s and status='draft' returning *",
            [*fields.values(), offer_id, application_id],
        )
    ).fetchone()
    if not row:
        raise HTTPException(409, "Only an existing draft offer can be edited.")
    return await _row(conn, row)


@router.post("/{application_id}/offers/{offer_id}/actions", response_model=OfferRow)
async def offer_action(
    application_id: uuid.UUID,
    offer_id: uuid.UUID,
    body: OfferAction,
    conn: Tx,
    caller: Caller,
) -> OfferRow:
    application = await managed_application(conn, application_id)
    offer = await (
        await conn.execute(
            "select * from offer where id=%s and application_id=%s for update",
            (offer_id, application_id),
        )
    ).fetchone()
    if not offer:
        raise HTTPException(404, "No such offer.")
    if offer["status"] != body.expected_status:
        raise HTTPException(409, "This offer changed. Refresh before acting.")
    transitions = {
        "submit": ({"draft"}, "pending_approval"),
        "approve": ({"pending_approval"}, "approved"),
        # From extended too: revising after the candidate asks for more (0095).
        "return_to_draft": ({"pending_approval", "approved", "extended"}, "draft"),
        "extend": ({"approved"}, "extended"),
        "accept": ({"extended"}, "accepted"),
        "decline": ({"extended"}, "declined"),
        "rescind": ({"draft", "pending_approval", "approved", "extended"}, "rescinded"),
    }
    allowed, target = transitions[body.action]
    if offer["status"] not in allowed:
        raise HTTPException(409, "This action is unavailable in the current offer state.")
    chained = await (
        await conn.execute(
            "select exists (select 1 from offer_approval_step where offer_id = %s"
            " and status = 'pending') as yes",
            (offer_id,),
        )
    ).fetchone()
    if body.action == "approve" and chained and chained["yes"]:
        raise HTTPException(
            409, "This offer has an approval chain: each approver decides in turn, under Approvals."
        )
    if body.action == "approve":
        admin = await (await conn.execute("select is_org_admin() as allowed")).fetchone()
        if not admin or not admin["allowed"]:
            raise HTTPException(403, "Offer approval needs an owner or administrator.")
        if offer["created_by"] == caller.user_id:
            raise HTTPException(403, "Someone other than the offer's author must approve it.")
    if body.action in {"extend", "accept", "decline"}:
        if application["status"] != "active":
            raise HTTPException(409, "The application must be active.")
        if (
            body.action != "decline"
            and offer["expires_at"]
            and (offer["expires_at"] <= dt.datetime.now(dt.UTC))
        ):
            raise HTTPException(409, "This offer has expired. Return it to draft or rescind it.")
        decision_type = {
            "extend": DecisionType.OFFER_EXTEND,
            "accept": DecisionType.OFFER_ACCEPT,
            "decline": DecisionType.OFFER_DECLINE,
        }[body.action]
        await _disposition(
            conn,
            caller,
            application_id,
            decision_type,
            DispositionRequest(
                reason_code_id=body.reason_code_id,
                note=body.note,
            ),
        )
    if body.action in {"return_to_draft", "rescind", "accept", "decline"}:
        # A letter still waiting for a signature must stop being signable once
        # the terms may change or the team records the outcome itself.
        await conn.execute(
            "update offer_letter set status = 'void', voided_at = now(), void_reason = %s"
            " where offer_id = %s and status in ('draft', 'sent')",
            (
                "Returned to draft"
                if body.action == "return_to_draft"
                else "Offer rescinded"
                if body.action == "rescind"
                else "Outcome recorded by the hiring team",
                offer_id,
            ),
        )
    # The history trigger keeps this note with the change of status.
    await conn.execute(
        "select set_config('ats.offer_note', %s, true)", ((body.note or "").strip(),)
    )
    if body.action in {"return_to_draft", "rescind"}:
        await conn.execute("select close_offer_approval(%s)", (offer_id,))
    row = await (
        await conn.execute(
            "update offer set status=%s, updated_at=now(),"
            " approved_by=case when %s='approve' then %s when %s='return_to_draft' then null"
            " else approved_by end,"
            " extended_at=case when %s='extend' then now() else extended_at end,"
            " decided_at=case when %s in ('accept','decline','rescind')"
            " then now() else decided_at end"
            " where id=%s returning *",
            (target, body.action, caller.user_id, body.action, body.action, body.action, offer_id),
        )
    ).fetchone()
    assert row
    if body.action == "submit":
        # The organization's chain, if it has one; otherwise any owner or
        # administrator but the author approves, as before.
        await conn.execute("select start_offer_approval(%s)", (offer_id,))
    return await _row(conn, row)


@router.get("/{application_id}/offers/{offer_id}/history", response_model=list[OfferEventRow])
async def offer_history(
    application_id: uuid.UUID, offer_id: uuid.UUID, conn: Tx, caller: Caller
) -> list[OfferEventRow]:
    """Everything that happened to the offer, oldest first."""
    await managed_application(conn, application_id)
    rows = await (
        await conn.execute(
            "select e.kind, e.changes, e.note, u.full_name as actor_name, e.at"
            " from offer_event e join offer o on o.id = e.offer_id"
            " left join app_user u on u.id = e.actor_id"
            " where e.offer_id = %s and o.application_id = %s order by e.at, e.id",
            (offer_id, application_id),
        )
    ).fetchall()
    return [OfferEventRow(**row) for row in rows]


@router.post("/{application_id}/offers/{offer_id}/asks", response_model=OfferRow)
async def candidate_asked(
    application_id: uuid.UUID, offer_id: uuid.UUID, body: CandidateAsk, conn: Tx, caller: Caller
) -> OfferRow:
    """Record what the candidate asked for; optionally return the offer to draft to revise it."""
    from psycopg.types.json import Jsonb

    await managed_application(conn, application_id)
    offer = await (
        await conn.execute(
            "select * from offer where id = %s and application_id = %s", (offer_id, application_id)
        )
    ).fetchone()
    if offer is None:
        raise HTTPException(404, "No such offer.")
    if offer["status"] not in ("pending_approval", "approved", "extended"):
        raise HTTPException(409, "Record an ask once the offer is on its way to the candidate.")
    asked = [
        {"field": field, "from": str(offer[field]) if offer[field] is not None else None,
         "to": str(value)}
        for field, value in (("base_salary", body.base_salary), ("start_date", body.start_date))
        if value is not None
    ]
    await conn.execute(
        "insert into offer_event (org_id, offer_id, kind, changes, note, actor_id)"
        " values (%s, %s, 'candidate_asked', %s, %s, %s)",
        (caller.org_id, offer_id, Jsonb(asked), body.ask.strip(), caller.user_id),
    )
    if body.revise:
        return await offer_action(
            application_id,
            offer_id,
            OfferAction(expected_status=offer["status"], action="return_to_draft",
                        note="To revise after the candidate's ask"),
            conn,
            caller,
        )
    return await _row(conn, offer)
