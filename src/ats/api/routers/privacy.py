"""Data subject requests, retention and consent.

Migration 0041 holds the rules: what erasure removes and what it keeps, when a
person is due under the retention policy, and who may see consent. This router
turns them into an administrator's workflow with a statutory clock on it.

Erasure is anonymization and cannot be undone, so every path to it asks for a
confirmation the caller has to type rather than a flag they can default.
"""

from __future__ import annotations

import datetime as dt
import json
import uuid
from typing import Annotated, Any, Literal

import psycopg
from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field, field_validator

from ats.api.deps import Caller, Tx, require_role
from ats.core.auth import SessionContext
from ats.core.candidate_creation import EMAIL_PATTERN as _EMAIL
from ats.core.storage_purges import purge_files
from ats.db import tenant_tx

router = APIRouter(prefix="/privacy", tags=["privacy"])
consent = APIRouter(prefix="/candidates", tags=["privacy"])
Admin = Annotated[SessionContext, Depends(require_role("owner", "admin"))]

RequestKind = Literal[
    "access", "erasure", "rectification", "portability", "objection", "restriction"
]
RequestStatus = Literal["received", "verifying", "in_progress", "completed", "refused", "withdrawn"]
Purpose = Literal[
    "application_processing",
    "talent_pool",
    "marketing",
    "background_check",
    "ai_assisted_screening",
]
CLOSED = {"completed", "refused", "withdrawn"}


def _refusal(exc: psycopg.Error) -> HTTPException:
    text = str(exc).split("\n")[0]
    if isinstance(exc, psycopg.errors.InsufficientPrivilege):
        return HTTPException(403, "This needs an owner or administrator.")
    if "dsr_due_limit" in text:
        return HTTPException(
            422, "A deadline can be extended to at most three months after receipt."
        )
    if "dsr_due_after_receipt" in text:
        return HTTPException(422, "A deadline cannot be before the request was received.")
    if "dsr_refused" in text:
        return HTTPException(422, "Refusing a request needs a reason the subject can be given.")
    if "is closed" in text:
        return HTTPException(409, "This request is closed.")
    if "completed by carrying out" in text:
        return HTTPException(409, "An erasure request is completed by carrying out the erasure.")
    if "not linked to a candidate" in text:
        return HTTPException(409, "Link the request to the candidate record before erasing.")
    if "not an erasure request" in text:
        return HTTPException(409, "Only an erasure request can erase a record.")
    if "withdrawal reason" in text:
        return HTTPException(
            409, "Activate a withdrawal reason so open applications can be closed first."
        )
    if isinstance(exc, psycopg.errors.NoDataFound):
        return HTTPException(404, "Not found.")
    return HTTPException(422, text)


# ---------------------------------------------------------------------------
# Data subject requests
# ---------------------------------------------------------------------------


class DataRequest(BaseModel):
    id: uuid.UUID
    subject_email: str
    kind: RequestKind
    status: RequestStatus
    received_at: dt.datetime
    due_at: dt.datetime
    completed_at: dt.datetime | None
    days_remaining: float
    is_overdue: bool
    candidate_id: uuid.UUID | None
    candidate_name: str | None
    candidate_redacted: bool
    handled_by_name: str | None
    refusal_reason: str | None
    method: str | None
    notes: str | None


class CandidateMatch(BaseModel):
    candidate_id: uuid.UUID
    name: str | None
    emails: list[str]
    applications: int
    redacted: bool


class DataRequestDetail(DataRequest):
    matches: list[CandidateMatch]


class NewDataRequest(BaseModel):
    subject_email: str = Field(max_length=320)
    kind: RequestKind
    received_at: dt.datetime | None = None
    notes: str | None = Field(default=None, max_length=10000)

    @field_validator("subject_email")
    @classmethod
    def _email(cls, value: str) -> str:
        # The same shape check as candidate creation. EmailStr refuses reserved
        # domains, and a request cannot be turned away over its address format.
        value = value.strip().lower()
        if not _EMAIL.fullmatch(value):
            raise ValueError("enter an email address")
        return value

    @field_validator("received_at")
    @classmethod
    def _not_future(cls, value: dt.datetime | None) -> dt.datetime | None:
        if value is not None:
            if value.tzinfo is None:
                raise ValueError("include a timezone")
            if value > dt.datetime.now(dt.UTC) + dt.timedelta(minutes=5):
                raise ValueError("cannot be in the future")
        return value


class RequestUpdate(BaseModel):
    status: RequestStatus | None = None
    candidate_id: uuid.UUID | None = None
    due_at: dt.datetime | None = None
    refusal_reason: str | None = Field(default=None, max_length=4000)
    notes: str | None = Field(default=None, max_length=10000)


class ErasureConfirmation(BaseModel):
    confirm_email: str = Field(max_length=320)


_REQUEST_SELECT = """
    select r.id, r.subject_email::text as subject_email, r.kind::text as kind,
           r.status::text as status, r.received_at, r.due_at, r.completed_at,
           extract(epoch from (r.due_at - now())) / 86400.0 as days_remaining,
           (r.status not in ('completed', 'refused', 'withdrawn') and now() > r.due_at)
             as is_overdue,
           r.candidate_id,
           nullif(trim(concat_ws(' ', c.first_name, c.last_name)), '') as candidate_name,
           c.redacted_at is not null as candidate_redacted,
           u.full_name as handled_by_name, r.refusal_reason, r.method::text as method, r.notes
      from dsr_request r
      left join candidate c on c.id = r.candidate_id
      left join app_user u on u.id = r.handled_by
"""


async def _request(conn: Tx, request_id: uuid.UUID) -> DataRequest:
    row = await (await conn.execute(_REQUEST_SELECT + " where r.id = %s", (request_id,))).fetchone()
    if row is None:
        raise HTTPException(404, "No such data request.")
    return DataRequest(**row)


@router.get("/requests", response_model=list[DataRequest])
async def list_requests(
    conn: Tx,
    caller: Caller,
    admin: Admin,
    state: Literal["open", "closed", "all"] = "open",
) -> list[DataRequest]:
    """Open requests are ordered by their deadline, which is the order to work them in."""
    where = {
        "open": "r.status not in ('completed', 'refused', 'withdrawn')",
        "closed": "r.status in ('completed', 'refused', 'withdrawn')",
        "all": "true",
    }[state]
    order = "r.due_at, r.id" if state == "open" else "r.received_at desc, r.id desc"
    rows = await (
        await conn.execute(_REQUEST_SELECT + f" where {where} order by {order} limit 500")
    ).fetchall()
    return [DataRequest(**row) for row in rows]


@router.post("/requests", response_model=DataRequestDetail, status_code=201)
async def create_request(
    body: NewDataRequest, conn: Tx, caller: Caller, admin: Admin
) -> DataRequestDetail:
    """Log a request the day it arrives. The one-month clock starts at receipt, not at logging."""
    try:
        async with conn.transaction():
            row = await (
                await conn.execute(
                    """
                    insert into dsr_request (org_id, subject_email, kind, received_at, due_at,
                                             notes, handled_by)
                    values (%s, %s, %s, coalesce(%s, now()),
                            coalesce(%s, now()) + interval '1 month', %s, %s)
                    returning id
                    """,
                    (
                        caller.org_id,
                        body.subject_email,
                        body.kind,
                        body.received_at,
                        body.received_at,
                        body.notes,
                        caller.user_id,
                    ),
                )
            ).fetchone()
    except psycopg.Error as exc:
        raise _refusal(exc) from None
    assert row is not None
    return await request_detail(row["id"], conn, caller, admin)


@router.get("/requests/{request_id}", response_model=DataRequestDetail)
async def request_detail(
    request_id: uuid.UUID, conn: Tx, caller: Caller, admin: Admin
) -> DataRequestDetail:
    """The request, and the records its email address points to.

    A match is a lead, not proof of identity. Linking is a separate act taken
    after verifying who asked, which is what the verifying status is for.
    """
    current = await _request(conn, request_id)
    matches = await (
        await conn.execute(
            """
            -- From the address to its records, rather than every candidate to
            -- its addresses: the family helpers run per row, and that was
            -- seconds on a workspace of a few hundred people.
            with hits as (
              select distinct canonical_candidate(e.candidate_id) as id
                from candidate_email e
               where e.email = %s::citext
            )
            select c.id as candidate_id,
                   nullif(trim(concat_ws(' ', c.first_name, c.last_name)), '') as name,
                   array(select e.email::text from candidate_email e
                          where e.candidate_id = any(candidate_family(c.id))
                          order by e.is_primary desc, e.email) as emails,
                   (select count(*) from application a
                     where a.candidate_id = any(candidate_family(c.id))) as applications,
                   c.redacted_at is not null as redacted
              from hits h
              join candidate c on c.id = h.id
             order by c.created_at
             limit 20
            """,
            (current.subject_email,),
        )
    ).fetchall()
    return DataRequestDetail(**current.model_dump(), matches=[CandidateMatch(**m) for m in matches])


@router.patch("/requests/{request_id}", response_model=DataRequestDetail)
async def update_request(
    request_id: uuid.UUID, body: RequestUpdate, conn: Tx, caller: Caller, admin: Admin
) -> DataRequestDetail:
    current = await _request(conn, request_id)
    changes = body.model_fields_set
    if current.status in CLOSED and changes - {"notes"}:
        raise HTTPException(409, "This request is closed. Only notes can be added.")

    assignments: list[str] = []
    params: list[Any] = []
    if "candidate_id" in changes:
        if body.candidate_id is not None:
            found = await (
                await conn.execute(
                    "select canonical_candidate(id) as id from candidate where id = %s",
                    (body.candidate_id,),
                )
            ).fetchone()
            if found is None:
                raise HTTPException(422, "No accessible candidate with that id.")
            body.candidate_id = found["id"]
        assignments.append("candidate_id = %s")
        params.append(body.candidate_id)
    if "due_at" in changes:
        if body.due_at is None or body.due_at.tzinfo is None:
            raise HTTPException(422, "Give the new deadline with a timezone.")
        if body.due_at > current.due_at and not (body.notes or current.notes):
            raise HTTPException(
                422, "Extending a deadline needs a note of why, which the subject must be told."
            )
        assignments.append("due_at = %s")
        params.append(body.due_at)
    if "notes" in changes:
        assignments.append("notes = %s")
        params.append(body.notes)
    if body.status is not None and body.status != current.status:
        if body.status == "completed" and current.kind == "erasure":
            raise HTTPException(409, "An erasure request is completed by carrying out the erasure.")
        if body.status == "refused":
            reason = (body.refusal_reason or "").strip()
            if not reason:
                raise HTTPException(
                    422, "Refusing a request needs a reason the subject can be given."
                )
            assignments.append("refusal_reason = %s")
            params.append(reason)
        assignments.append("status = %s")
        params.append(body.status)
        assignments.append("completed_at = %s")
        params.append(dt.datetime.now(dt.UTC) if body.status == "completed" else None)

    if assignments:
        try:
            async with conn.transaction():
                await conn.execute(
                    f"update dsr_request set {', '.join(assignments)} where id = %s",
                    (*params, request_id),
                )
        except psycopg.Error as exc:
            raise _refusal(exc) from None
    return await request_detail(request_id, conn, caller, admin)


@router.get("/requests/{request_id}/export")
async def export_request(request_id: uuid.UUID, conn: Tx, caller: Caller, admin: Admin) -> Response:
    """A machine-readable copy of everything held about the linked person."""
    current = await _request(conn, request_id)
    if current.kind not in {"access", "portability"}:
        raise HTTPException(409, "Exports answer access and portability requests.")
    if current.candidate_id is None:
        raise HTTPException(409, "Link the request to the candidate record before exporting.")
    try:
        row = await (
            await conn.execute("select candidate_export(%s) as data", (current.candidate_id,))
        ).fetchone()
    except psycopg.Error as exc:
        raise _refusal(exc) from None
    assert row is not None
    document = {
        "request": {
            "id": str(current.id),
            "kind": current.kind,
            "received_at": current.received_at.isoformat(),
        },
        "data": row["data"],
    }
    return Response(
        content=json.dumps(document, indent=2, ensure_ascii=False, default=str),
        media_type="application/json",
        headers={
            "Content-Disposition": f'attachment; filename="data-request-{current.id}.json"',
            "Cache-Control": "no-store",
        },
    )


@router.post("/requests/{request_id}/erase", response_model=DataRequestDetail)
async def erase_request(
    request_id: uuid.UUID,
    body: ErasureConfirmation,
    caller: Caller,
    admin: Admin,
) -> DataRequestDetail:
    """Anonymize the linked person and complete the request, in one transaction.

    That transaction is committed here rather than by the request dependency,
    because the stored files can only be deleted once no committed row still
    refers to them.
    """
    async with tenant_tx(caller) as conn:
        current = await _request(conn, request_id)
        if body.confirm_email.strip().lower() != current.subject_email.lower():
            raise HTTPException(422, "Type the subject's email address exactly to confirm erasure.")
        try:
            await conn.execute("select erase_candidate_for_request(%s)", (request_id,))
        except psycopg.Error as exc:
            raise _refusal(exc) from None
    await purge_files()
    async with tenant_tx(caller) as conn:
        return await request_detail(request_id, conn, caller, admin)


# ---------------------------------------------------------------------------
# Retention
# ---------------------------------------------------------------------------


class RetentionPolicy(BaseModel):
    id: uuid.UUID
    subject: Literal["prospect", "active_applicant", "rejected", "withdrawn", "hired"]
    retain_days: int
    basis: str
    is_active: bool


class DueCandidate(BaseModel):
    candidate_id: uuid.UUID
    candidate_name: str | None
    subjects: list[str]
    erase_after: dt.datetime


class RetentionOverview(BaseModel):
    auto_erase: bool
    policies: list[RetentionPolicy]
    due: list[DueCandidate]
    due_total: int


class PolicyUpdate(BaseModel):
    retain_days: int = Field(ge=1, le=36500)
    basis: str = Field(min_length=1, max_length=2000)
    is_active: bool = True


class RetentionSettings(BaseModel):
    auto_erase: bool


class EraseDue(BaseModel):
    """The count the administrator saw, so a list that grew since is not erased blind."""

    expected: int = Field(ge=1, le=1000)


@router.get("/retention", response_model=RetentionOverview)
async def retention(conn: Tx, caller: Caller, admin: Admin) -> RetentionOverview:
    org = await (
        await conn.execute(
            "select retention_auto_erase from organization where id = %s", (caller.org_id,)
        )
    ).fetchone()
    policies = await (
        await conn.execute(
            "select id, subject::text as subject, retain_days, basis, is_active"
            " from retention_policy order by array_position(array['prospect','active_applicant',"
            "'rejected','withdrawn','hired'], subject::text)"
        )
    ).fetchall()
    due = await (await conn.execute("select * from retention_due_candidates()")).fetchall()
    return RetentionOverview(
        auto_erase=bool(org and org["retention_auto_erase"]),
        policies=[RetentionPolicy(**p) for p in policies],
        due=[DueCandidate(**d) for d in due[:200]],
        due_total=len(due),
    )


@router.put("/retention/policies/{policy_id}", response_model=RetentionPolicy)
async def update_policy(
    policy_id: uuid.UUID, body: PolicyUpdate, conn: Tx, caller: Caller, admin: Admin
) -> RetentionPolicy:
    row = await (
        await conn.execute(
            "update retention_policy set retain_days = %s, basis = %s, is_active = %s"
            " where id = %s returning id, subject::text as subject, retain_days, basis, is_active",
            (body.retain_days, body.basis.strip(), body.is_active, policy_id),
        )
    ).fetchone()
    if row is None:
        raise HTTPException(404, "No such retention policy.")
    return RetentionPolicy(**row)


@router.put("/retention/settings", response_model=RetentionSettings)
async def retention_settings(
    body: RetentionSettings, conn: Tx, caller: Caller, admin: Admin
) -> RetentionSettings:
    """Enforcement is off until an administrator turns it on, having seen what is due."""
    await conn.execute(
        "update organization set retention_auto_erase = %s where id = %s",
        (body.auto_erase, caller.org_id),
    )
    return body


@router.post("/retention/erase-due")
async def erase_due(body: EraseDue, caller: Caller, admin: Admin) -> dict[str, int]:
    """Committed before files are purged, for the same reason as a request erasure."""
    async with tenant_tx(caller) as conn:
        due = await (
            await conn.execute("select count(*) as n from retention_due_candidates()")
        ).fetchone()
        total = int(due["n"]) if due else 0
        if total != body.expected:
            raise HTTPException(
                409, f"{total} records are due now, not {body.expected}. Review the list again."
            )
        try:
            row = await (
                await conn.execute("select retention_erase_due(%s) as n", (body.expected,))
            ).fetchone()
        except psycopg.Error as exc:
            raise _refusal(exc) from None
    await purge_files()
    return {"erased": int(row["n"]) if row else 0}


# ---------------------------------------------------------------------------
# Consent
# ---------------------------------------------------------------------------


class ConsentState(BaseModel):
    purpose: Purpose
    granted: bool
    occurred_at: dt.datetime | None
    captured_via: str | None


class ConsentEvent(BaseModel):
    id: uuid.UUID
    purpose: Purpose
    granted: bool
    captured_via: str
    occurred_at: dt.datetime
    notice_version: str | None
    note: str | None
    recorded_by: str | None


class ConsentOverview(BaseModel):
    candidate_id: uuid.UUID
    redacted: bool
    current: list[ConsentState]
    history: list[ConsentEvent]


class ConsentChange(BaseModel):
    purpose: Purpose
    granted: bool
    note: str = Field(min_length=1, max_length=2000)


PURPOSES: tuple[Purpose, ...] = (
    "application_processing",
    "talent_pool",
    "marketing",
    "background_check",
    "ai_assisted_screening",
)


async def _consent(conn: Tx, candidate_id: uuid.UUID) -> ConsentOverview:
    person = await (
        await conn.execute(
            "select id, redacted_at from candidate where id = canonical_candidate(%s)",
            (candidate_id,),
        )
    ).fetchone()
    if person is None:
        raise HTTPException(404, "No accessible candidate.")
    history = await (
        await conn.execute(
            """
            select cr.id, cr.purpose::text as purpose, cr.granted, cr.captured_via,
                   cr.occurred_at, pn.version as notice_version,
                   cr.evidence ->> 'note' as note, u.full_name as recorded_by
              from consent_record cr
              left join privacy_notice pn on pn.id = cr.notice_id
              left join app_user u on u.id = nullif(cr.evidence ->> 'recorded_by', '')::uuid
             where cr.candidate_id = any(candidate_family(%s))
             order by cr.occurred_at desc, cr.id desc
            """,
            (person["id"],),
        )
    ).fetchall()
    events = [ConsentEvent(**h) for h in history]
    current = []
    for purpose in PURPOSES:
        latest = next((e for e in events if e.purpose == purpose), None)
        current.append(
            ConsentState(
                purpose=purpose,
                granted=bool(latest and latest.granted),
                occurred_at=latest.occurred_at if latest else None,
                captured_via=latest.captured_via if latest else None,
            )
        )
    return ConsentOverview(
        candidate_id=person["id"],
        redacted=person["redacted_at"] is not None,
        current=current,
        history=events,
    )


@consent.get("/{candidate_id}/consent", response_model=ConsentOverview)
async def candidate_consent(candidate_id: uuid.UUID, conn: Tx, caller: Caller) -> ConsentOverview:
    """What this person has agreed to now, and every change that led here."""
    return await _consent(conn, candidate_id)


@consent.post("/{candidate_id}/consent", response_model=ConsentOverview, status_code=201)
async def record_consent(
    candidate_id: uuid.UUID, body: ConsentChange, conn: Tx, caller: Caller
) -> ConsentOverview:
    """Record a change the person told us about: by email, on a call, in person.

    Withdrawal takes effect from now; it does not undo what was lawfully done
    before. A note of how it was communicated is required, because staff are
    recording someone else's decision.
    """
    current = await _consent(conn, candidate_id)
    if current.redacted:
        raise HTTPException(409, "This person's data has been erased.")
    state = next(s for s in current.current if s.purpose == body.purpose)
    if state.granted == body.granted:
        raise HTTPException(
            409,
            "That is already the current state for this purpose."
            if state.occurred_at
            else "Consent for this purpose has never been given.",
        )
    try:
        async with conn.transaction():
            await conn.execute(
                """
                insert into consent_record (org_id, candidate_id, purpose, granted, captured_via,
                                            evidence)
                values (%s, %s, %s, %s, 'staff', jsonb_build_object('note', %s::text,
                        'recorded_by', %s::text))
                """,
                (
                    caller.org_id,
                    current.candidate_id,
                    body.purpose,
                    body.granted,
                    body.note.strip(),
                    str(caller.user_id),
                ),
            )
    except psycopg.errors.InsufficientPrivilege:
        raise HTTPException(
            403, "Recording consent needs permission to edit this candidate."
        ) from None
    return await _consent(conn, candidate_id)
