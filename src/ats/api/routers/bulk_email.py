"""One email to many candidates (migration 0097).

Chosen from the Candidates list, a talent pool or a job's pipeline. Each
person gets their own copy with the placeholders filled in for them, in their
own thread, through the same send as one message from their profile, quiet
hours and all. Anyone who cannot be written to is left out and named, with
why: no address, erased, asked not to be contacted, or a placeholder that
has nothing to fill it.
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.exceptions import RequestValidationError
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from ats.api.deps import Caller, Tx, require_role
from ats.api.routers.messaging import NewMessage, _queue_message, send_time
from ats.core.auth import SessionContext
from ats.core.merge_fields import first_name, render

router = APIRouter(prefix="/messages", tags=["messaging"])
Runner = Annotated[SessionContext, Depends(require_role("owner", "admin", "recruiter"))]

MAX_PEOPLE = 200


class BulkEmail(BaseModel):
    candidate_ids: list[uuid.UUID] = Field(min_length=1, max_length=MAX_PEOPLE)
    subject: str = Field(min_length=1, max_length=300)
    body_text: str = Field(min_length=1, max_length=20_000)
    template_id: uuid.UUID | None = None
    # A wall-clock time to send at, in each person's own timezone.
    send_at_local: dt.datetime | None = None
    send_now: bool = False


class BulkSkipped(BaseModel):
    candidate_id: uuid.UUID
    name: str | None
    reason: str


class BulkSample(BaseModel):
    candidate_id: uuid.UUID
    name: str | None
    to: str
    subject: str
    body_text: str


class BulkPreview(BaseModel):
    ready: int
    skipped: list[BulkSkipped]
    # The first few, as each will read.
    samples: list[BulkSample]


class BulkSent(BaseModel):
    batch_id: uuid.UUID
    sent: int
    # Of those sent, how many wait for a time (chosen, or after quiet hours).
    scheduled: int
    skipped: list[BulkSkipped]


async def _people(conn: Tx, ids: list[uuid.UUID]) -> list[dict[str, Any]]:
    rows = await (
        await conn.execute(
            """
            select c.id, c.redacted_at is not null as erased,
                   nullif(btrim(concat_ws(' ', coalesce(c.preferred_name, c.first_name),
                                          c.last_name)), '') as name,
                   coalesce(c.preferred_name, c.first_name) as first_name,
                   (select e.email::text from candidate_email e
                     where e.candidate_id = any(candidate_family(c.id))
                     order by e.is_primary desc, e.created_at limit 1) as email,
                   (select j.title from application a join job j on j.id = a.job_id
                     where a.candidate_id = any(candidate_family(c.id))
                       and a.status in ('active', 'on_hold')
                     order by a.applied_at desc limit 1) as job_title,
                   coalesce((select not r.granted from consent_record r
                              where r.candidate_id = any(candidate_family(c.id))
                                and r.purpose = 'marketing'
                              order by r.occurred_at desc, r.id desc limit 1), false)
                     as opted_out,
                   can_access_candidate(c.id, true) as writable
              from candidate c where c.id = any(%s)
            """,
            (ids,),
        )
    ).fetchall()
    found = {row["id"]: dict(row) for row in rows}
    return [found[i] for i in ids if i in found]


async def _sender(conn: Tx) -> dict[str, Any]:
    row = await (
        await conn.execute(
            "select u.full_name, o.name as organization_name from app_user u"
            " join organization o on o.id = current_org_id() where u.id = current_user_id()",
            (),
        )
    ).fetchone()
    return dict(row) if row else {"full_name": None, "organization_name": None}


def _prepared(
    body: BulkEmail, people: list[dict[str, Any]], sender: dict[str, Any]
) -> tuple[list[tuple[dict[str, Any], str, str]], list[BulkSkipped]]:
    """Each person's subject and text, or why they are left out."""
    ready: list[tuple[dict[str, Any], str, str]] = []
    skipped: list[BulkSkipped] = []
    for person in people:
        reason = None
        if not person["writable"]:
            reason = "You cannot write to this person."
        elif person["erased"]:
            reason = "Their details were erased."
        elif not person["email"]:
            reason = "No email address."
        elif person["opted_out"]:
            reason = "They asked not to be contacted."
        if reason is None:
            facts = {
                "candidate_first_name": person["first_name"],
                "candidate_name": person["name"],
                "job_title": person["job_title"],
                "organization_name": sender["organization_name"],
                "sender_name": sender["full_name"],
                "sender_first_name": first_name(sender["full_name"]),
            }
            subject, missing_subject = render(body.subject, facts)
            text, missing_text = render(body.body_text, facts)
            missing = list(dict.fromkeys(missing_subject + missing_text))
            if missing:
                reason = "Nothing to fill " + ", ".join("{{" + m + "}}" for m in missing) + "."
            else:
                ready.append((person, subject, text))
                continue
        skipped.append(BulkSkipped(candidate_id=person["id"], name=person["name"], reason=reason))
    return ready, skipped


@router.post("/bulk/preview", response_model=BulkPreview)
async def preview(body: BulkEmail, conn: Tx, caller: Caller, _: Runner) -> BulkPreview:
    people = await _people(conn, list(dict.fromkeys(body.candidate_ids)))
    ready, skipped = _prepared(body, people, await _sender(conn))
    return BulkPreview(
        ready=len(ready),
        skipped=skipped,
        samples=[
            BulkSample(
                candidate_id=person["id"],
                name=person["name"],
                to=person["email"],
                subject=subject,
                body_text=text,
            )
            for person, subject, text in ready[:3]
        ],
    )


@router.post("/bulk", response_model=BulkSent)
async def send_bulk(body: BulkEmail, conn: Tx, caller: Caller, _: Runner) -> BulkSent:
    """Queue one copy for each person; background work sends them."""
    people = await _people(conn, list(dict.fromkeys(body.candidate_ids)))
    ready, skipped = _prepared(body, people, await _sender(conn))
    if not ready:
        raise HTTPException(422, "Nobody chosen can be sent this email.")
    if body.send_at_local is not None:
        # A time in the past is refused for everyone, before anything is queued.
        await send_time(conn, ready[0][0]["id"], body.send_at_local, body.send_now)
    batch = await (
        await conn.execute(
            "insert into message_batch (org_id, created_by, subject, template_id)"
            " values (current_org_id(), current_user_id(), %s, %s) returning id",
            (body.subject, body.template_id),
        )
    ).fetchone()
    assert batch is not None
    sent = scheduled = 0
    for person, subject, text in ready:
        try:
            async with conn.transaction():
                message = await _queue_message(
                    person["id"],
                    NewMessage(
                        to=[person["email"]],
                        subject=subject,
                        body_text=text,
                        send_at_local=body.send_at_local,
                        send_now=body.send_now,
                    ),
                    conn,
                    caller,
                )
                await conn.execute(
                    "update message set batch_id = %s where id = %s", (batch["id"], message.id)
                )
        except (HTTPException, RequestValidationError, ValueError) as exc:
            detail = getattr(exc, "detail", None) or str(exc)
            skipped.append(
                BulkSkipped(candidate_id=person["id"], name=person["name"], reason=str(detail))
            )
            continue
        sent += 1
        scheduled += message.send_after is not None
    await conn.execute(
        "update message_batch set sent = %s, skipped = %s where id = %s",
        (sent, Jsonb([s.model_dump(mode="json") for s in skipped]), batch["id"]),
    )
    return BulkSent(batch_id=batch["id"], sent=sent, scheduled=scheduled, skipped=skipped)
