"""Correspondence with a candidate.

One thread per candidate for now, rather than exposing conversation_id: the
schema supports several conversations per candidate (a job-specific one
alongside a general one, say), but nothing in the product needs that
distinction yet, and a client that never sees the id cannot get it wrong.

Sending goes through the account the organization set up under Integrations
→ Email, or the server's own; with neither, messages wait in the outbox. What
is kept either way is the record: who sent what, to which address, and when,
exactly like a message a candidate could ask to see again.

A message can also wait (migration 0097): for a time the sender chose, in the
candidate's timezone, or, with the organization's quiet hours on, for the
next morning. Until it goes it can be cancelled. Nothing is sent with a
{{placeholder}} still in it.
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Annotated

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field, field_validator

from ats.api.deps import Caller, Tx
from ats.api.routers.candidates import NewCandidate
from ats.core.email_config import mail_status
from ats.core.mail_delivery import deliver_message
from ats.core.merge_fields import unfilled
from ats.core.send_times import QuietHours, local_to_utc, next_allowed, zone
from ats.db import tenant_tx

router = APIRouter(prefix="/candidates", tags=["messaging"])


class MessageRow(BaseModel):
    id: uuid.UUID
    direction: str
    status: str
    from_address: str
    to_addresses: list[str]
    subject: str | None
    body_text: str | None
    sent_by_name: str | None
    sent_at: dt.datetime | None
    created_at: dt.datetime
    failed_reason: str | None = None
    delivery_started_at: dt.datetime | None = None
    # Waiting to go at this time; null once it has gone or for one sent at once.
    send_after: dt.datetime | None = None
    cancelled_at: dt.datetime | None = None


class NewMessage(BaseModel):
    to: Annotated[list[str], Field(min_length=1, max_length=10)]
    subject: str | None = Field(default=None, max_length=300)
    body_text: str = Field(min_length=1, max_length=20_000)
    # A wall-clock time in the candidate's timezone to send at, rather than now.
    send_at_local: dt.datetime | None = None
    # Send now even inside quiet hours.
    send_now: bool = False

    @field_validator("body_text")
    @classmethod
    def nonblank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("A message needs some text.")
        return value.strip()

    @field_validator("to")
    @classmethod
    def addressed(cls, value: list[str]) -> list[str]:
        cleaned = [NewCandidate.valid_email(v) for v in value]
        if not cleaned:
            raise ValueError("At least one recipient is required.")
        return cleaned


async def _require_view(conn: Tx, candidate_id: uuid.UUID) -> None:
    row = await (
        await conn.execute("select can_access_candidate(%s) as allowed", (candidate_id,))
    ).fetchone()
    if not row or not row["allowed"]:
        raise HTTPException(403, "You cannot view this candidate.")


async def _require_write(conn: Tx, candidate_id: uuid.UUID) -> None:
    row = await (
        await conn.execute("select can_access_candidate(%s,true) as allowed", (candidate_id,))
    ).fetchone()
    if not row or not row["allowed"]:
        raise HTTPException(403, "You cannot message this candidate.")


@router.get("/{candidate_id}/messages", response_model=list[MessageRow])
async def list_messages(candidate_id: uuid.UUID, conn: Tx, caller: Caller) -> list[MessageRow]:
    await _require_view(conn, candidate_id)
    rows = await (
        await conn.execute(
            """
            select m.id, m.direction::text as direction, m.status::text as status,
                   m.from_address, m.to_addresses, m.subject, m.body_text,
                   u.full_name as sent_by_name, m.sent_at, m.created_at,
                   m.failed_reason, m.delivery_started_at,
                   case when m.status = 'queued' then m.send_after end as send_after,
                   m.cancelled_at
              from message m
              join conversation c on c.id = m.conversation_id
              left join app_user u on u.id = m.sent_by
             where c.candidate_id = any(candidate_family(%s))
             order by m.created_at
            """,
            (candidate_id,),
        )
    ).fetchall()
    return [MessageRow(**row) for row in rows]


@router.post(
    "/{candidate_id}/messages", response_model=MessageRow, status_code=status.HTTP_201_CREATED
)
async def send_message(candidate_id: uuid.UUID, body: NewMessage, caller: Caller) -> MessageRow:
    # This transaction finishes before external delivery starts.
    async with tenant_tx(caller) as conn:
        queued = await _queue_message(candidate_id, body, conn, caller)
    if queued.send_after is None:
        await deliver_message(caller, queued.id)
    async with tenant_tx(caller) as conn:
        messages = await list_messages(candidate_id, conn, caller)
        return next(message for message in messages if message.id == queued.id)


async def _queue_message(
    candidate_id: uuid.UUID, body: NewMessage, conn: Tx, caller: Caller
) -> MessageRow:
    """Send to the candidate's single running thread, creating it on the
    first message.
    """
    await _require_write(conn, candidate_id)
    left = unfilled(body.subject, body.body_text)
    if left:
        raise HTTPException(
            422,
            "Fill in or remove "
            + ", ".join("{{" + name + "}}" for name in left)
            + " before sending.",
        )
    send_after = await send_time(conn, candidate_id, body.send_at_local, body.send_now)

    candidate = await (
        await conn.execute("select id from candidate where id = %s for update", (candidate_id,))
    ).fetchone()
    if candidate is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such candidate.")

    conversation = await (
        await conn.execute(
            "select id from conversation where candidate_id = %s and not is_archived"
            " order by created_at desc limit 1",
            (candidate_id,),
        )
    ).fetchone()
    if conversation is None:
        conversation = await (
            await conn.execute(
                "insert into conversation (org_id, candidate_id, subject)"
                " values (%s,%s,%s) returning id",
                (caller.org_id, candidate_id, body.subject),
            )
        ).fetchone()
    assert conversation is not None
    conversation_id = conversation["id"]

    sender_row = await (
        await conn.execute("select email, full_name from app_user where id = %s", (caller.user_id,))
    ).fetchone()
    from_address = sender_row["email"] if sender_row else "unknown@invalid"

    created = await (
        await conn.execute(
            """
            insert into message (org_id, conversation_id, direction, status, from_address,
                                 to_addresses, subject, body_text, sent_by,
                                 provider_message_id, sent_at, send_after)
            values (%s,%s,'outbound','queued',%s,%s,%s,%s,%s,%s,null,%s)
            returning id, direction::text as direction, status::text as status,
                      from_address, to_addresses, subject, body_text, sent_at, created_at,
                      send_after
            """,
            (
                caller.org_id,
                conversation_id,
                from_address,
                body.to,
                body.subject,
                body.body_text,
                caller.user_id,
                None,
                send_after,
            ),
        )
    ).fetchone()
    assert created is not None
    # Answering a thread is handling it, for the team inbox.
    await conn.execute(
        "update conversation set handled_at = now(), handled_by = current_user_id()"
        " where id = %s",
        (conversation_id,),
    )

    return MessageRow(**created, sent_by_name=sender_row["full_name"] if sender_row else None)


@router.post("/{candidate_id}/messages/{message_id}/retry", response_model=MessageRow)
async def retry_message(
    candidate_id: uuid.UUID, message_id: uuid.UUID, caller: Caller
) -> MessageRow:
    async with tenant_tx(caller) as conn:
        _, problem = await mail_status(conn)
        if problem:
            raise HTTPException(409, problem)
        await _require_write(conn, candidate_id)
        changed = await (
            await conn.execute(
                "update message set status='queued',delivery_started_at=null,failed_reason=null"
                " where id=%s"
                " and conversation_id in (select id from conversation where candidate_id=%s)"
                " and status in ('failed','queued') and cancelled_at is null"
                " and (send_after is null or send_after <= now()) and (delivery_started_at is null"
                " or delivery_started_at < now()-interval '10 minutes') returning id",
                (message_id, candidate_id),
            )
        ).fetchone()
        if not changed:
            raise HTTPException(409, "Message is sent, unavailable or still being delivered.")
    await deliver_message(caller, message_id)
    async with tenant_tx(caller) as conn:
        return next(
            m for m in await list_messages(candidate_id, conn, caller) if m.id == message_id
        )


class SendTime(BaseModel):
    """What the composer says about when a message would go."""

    timezone: str
    local_now: dt.datetime
    # When a message written now would go, or null for straight away.
    would_send_at: dt.datetime | None
    quiet_hours: bool


async def _hours(conn: Tx, candidate_id: uuid.UUID) -> tuple[str, QuietHours | None]:
    row = await (
        await conn.execute(
            """
            select coalesce(nullif(c.timezone, ''), o.primary_timezone, 'UTC') as tz,
                   s.quiet_hours, s.quiet_start, s.quiet_end, s.skip_weekends
              from candidate c
              join organization o on o.id = c.org_id
              left join message_setting s on s.org_id = c.org_id
             where c.id = %s
            """,
            (candidate_id,),
        )
    ).fetchone()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such candidate.")
    hours = (
        QuietHours(row["quiet_start"], row["quiet_end"], row["skip_weekends"])
        if row["quiet_hours"]
        else None
    )
    return zone(row["tz"]).key, hours


async def send_time(
    conn: Tx, candidate_id: uuid.UUID, local: dt.datetime | None, send_now: bool
) -> dt.datetime | None:
    """When a message to this candidate goes: the time asked for, else after quiet hours."""
    tz_name, hours = await _hours(conn, candidate_id)
    now = dt.datetime.now(dt.UTC)
    if local is not None:
        at = local_to_utc(local, zone(tz_name))
        if at <= now + dt.timedelta(minutes=1):
            raise HTTPException(422, "Choose a time in the future.")
        if at > now + dt.timedelta(days=60):
            raise HTTPException(422, "Choose a time within the next 60 days.")
        return at
    if hours is None or send_now:
        return None
    return next_allowed(now, zone(tz_name), hours)


@router.get("/{candidate_id}/send-time", response_model=SendTime)
async def candidate_send_time(candidate_id: uuid.UUID, conn: Tx, caller: Caller) -> SendTime:
    await _require_view(conn, candidate_id)
    tz_name, hours = await _hours(conn, candidate_id)
    now = dt.datetime.now(dt.UTC)
    return SendTime(
        timezone=tz_name,
        local_now=now.astimezone(zone(tz_name)),
        would_send_at=next_allowed(now, zone(tz_name), hours) if hours else None,
        quiet_hours=hours is not None,
    )


@router.post("/{candidate_id}/messages/{message_id}/cancel", response_model=MessageRow)
async def cancel_message(
    candidate_id: uuid.UUID, message_id: uuid.UUID, conn: Tx, caller: Caller
) -> MessageRow:
    """Stop a message that is still waiting to go. It stays in the thread, marked."""
    await _require_write(conn, candidate_id)
    changed = await (
        await conn.execute(
            "update message set cancelled_at = now(), cancelled_by = current_user_id()"
            " where id = %s and direction = 'outbound' and status = 'queued'"
            " and delivery_started_at is null and cancelled_at is null"
            " and conversation_id in (select id from conversation"
            "  where candidate_id = any(candidate_family(%s))) returning id",
            (message_id, candidate_id),
        )
    ).fetchone()
    if changed is None:
        raise HTTPException(409, "That message has already gone, or was cancelled.")
    # It answered nothing after all: the thread waits again if it did before.
    await conn.execute(
        "update conversation c set handled_at = null, handled_by = null"
        " from message m where m.id = %s and c.id = m.conversation_id"
        " and c.handled_at >= m.created_at",
        (message_id,),
    )
    return next(m for m in await list_messages(candidate_id, conn, caller) if m.id == message_id)
