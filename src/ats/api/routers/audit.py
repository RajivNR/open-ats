"""The audit log: who changed what, and when, for administrators to read.

The log itself is written by database triggers and is append-only (see
0007_compliance.sql); this only reads it. Row-level policy already limits it to
owners and administrators, and the endpoint checks too, so a refusal is a
clear 403 rather than an empty page.

Entries record which fields changed rather than their values, so reading the
log never shows more about a person than the records themselves would. Each
row is given a readable name for what it is about (a candidate's name, a
job's title) when that record can still be read; an erased candidate reads as
"Removed candidate".

Paging is by position, newest first: the client passes the last row's time and
id to get the next page, which stays correct while new entries arrive.
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from ats.api.deps import Caller, Tx, require_role
from ats.core.auth import SessionContext

Admin = Annotated[SessionContext, Depends(require_role("owner", "admin"))]
router = APIRouter(prefix="/audit-log", tags=["audit"])

PAGE = 50

# What each kind of record is called on screen.
ENTITY_LABELS = {
    "application": "Application",
    "candidate": "Candidate",
    "job": "Job",
    "membership": "Team member",
    "offer": "Offer",
    "interview": "Interview",
    "decision": "Decision",
    "data_request": "Data request",
    "consent": "Consent",
    "api_key": "API key",
    "webhook": "Webhook",
    "referral": "Referral",
    "job_approval": "Job approval",
    "dsr_request": "Data request",
    "app_user": "Person's account",
    "consent_record": "Consent",
    "candidate_stage_message": "Stage wording for candidates",
    "job_board_feed": "Job board feed",
}


class AuditEntry(BaseModel):
    id: uuid.UUID
    occurred_at: dt.datetime
    actor_kind: str
    actor_name: str | None
    action: str
    entity_type: str
    entity_label: str
    entity_id: uuid.UUID | None
    # A readable name for the record, when it can still be read.
    subject: str | None
    # A link inside the app to the record, when there is a page for it.
    link: str | None
    before: dict[str, Any] | None
    after: dict[str, Any] | None
    ip_address: str | None


class AuditPage(BaseModel):
    entries: list[AuditEntry]
    # Pass these back as before_time / before_id for the next page.
    next_time: dt.datetime | None
    next_id: uuid.UUID | None


class AuditFacets(BaseModel):
    entity_types: list[dict[str, str]]
    actions: list[str]
    actors: list[dict[str, Any]]


def _entity_label(kind: str) -> str:
    return ENTITY_LABELS.get(kind, kind.replace("_", " ").capitalize())


@router.get("", response_model=AuditPage)
async def read_log(
    conn: Tx,
    caller: Caller,
    admin: Admin,
    entity_type: str | None = None,
    action: str | None = None,
    actor_id: uuid.UUID | None = None,
    entity_id: uuid.UUID | None = None,
    since: dt.date | None = None,
    until: dt.date | None = None,
    before_time: dt.datetime | None = None,
    before_id: uuid.UUID | None = None,
    limit: int = Query(default=PAGE, ge=1, le=200),
) -> AuditPage:
    if (before_time is None) != (before_id is None):
        raise HTTPException(422, "Pass both before_time and before_id, or neither.")
    if since and until and since > until:
        raise HTTPException(422, "The start date is after the end date.")
    rows = await (
        await conn.execute(
            """
            select l.id, l.occurred_at, l.actor_kind::text as actor_kind,
                   u.full_name as actor_name, l.action, l.entity_type, l.entity_id,
                   l.before, l.after, host(l.ip_address) as ip_address,
                   case l.entity_type
                     when 'candidate' then (
                       select case when c.redacted_at is not null then 'Removed candidate'
                                   else nullif(trim(concat_ws(' ', c.first_name, c.last_name)), '')
                              end
                         from candidate c where c.id = l.entity_id)
                     when 'application' then (
                       select concat_ws(' · ',
                                case when c.redacted_at is not null then 'Removed candidate'
                                     else nullif(trim(concat_ws(' ', c.first_name,
                                                                c.last_name)), '')
                                end, j.title)
                         from application a
                         join candidate c on c.id = a.candidate_id
                         join job j on j.id = a.job_id
                        where a.id = l.entity_id)
                     when 'job' then (select j.title from job j where j.id = l.entity_id)
                   end as subject,
                   case l.entity_type
                     when 'candidate' then (select c.id from candidate c where c.id = l.entity_id)
                     when 'application' then (select a.candidate_id from application a
                                               where a.id = l.entity_id)
                   end as candidate_id,
                   case when l.entity_type = 'job'
                        then (select j.id from job j where j.id = l.entity_id)
                   end as job_id
              from audit_log l
              left join app_user u on u.id = l.actor_user_id
             where (%(entity_type)s::text is null or l.entity_type = %(entity_type)s)
               and (%(action)s::text is null or l.action = %(action)s)
               and (%(actor)s::uuid is null or l.actor_user_id = %(actor)s)
               and (%(entity)s::uuid is null or l.entity_id = %(entity)s)
               and (%(since)s::date is null or l.occurred_at >= %(since)s::date)
               and (%(until)s::date is null or l.occurred_at < %(until)s::date + 1)
               and (%(before_time)s::timestamptz is null
                    or (l.occurred_at, l.id) < (%(before_time)s, %(before_id)s::uuid))
             order by l.occurred_at desc, l.id desc
             limit %(limit)s
            """,
            {
                "entity_type": entity_type,
                "action": action,
                "actor": actor_id,
                "entity": entity_id,
                "since": since,
                "until": until,
                "before_time": before_time,
                "before_id": before_id,
                "limit": limit + 1,
            },
        )
    ).fetchall()
    more = len(rows) > limit
    rows = rows[:limit]
    entries = []
    for row in rows:
        link = None
        if row["candidate_id"]:
            link = f"/candidates/{row['candidate_id']}"
        elif row["job_id"]:
            link = f"/jobs/{row['job_id']}"
        entries.append(
            AuditEntry(
                id=row["id"],
                occurred_at=row["occurred_at"],
                actor_kind=row["actor_kind"],
                actor_name=row["actor_name"],
                action=row["action"],
                entity_type=row["entity_type"],
                entity_label=_entity_label(row["entity_type"]),
                entity_id=row["entity_id"],
                subject=row["subject"],
                link=link,
                before=row["before"],
                after=row["after"],
                ip_address=row["ip_address"],
            )
        )
    last = rows[-1] if more and rows else None
    return AuditPage(
        entries=entries,
        next_time=last["occurred_at"] if last else None,
        next_id=last["id"] if last else None,
    )


@router.get("/facets", response_model=AuditFacets)
async def facets(conn: Tx, caller: Caller, admin: Admin) -> AuditFacets:
    """What the filters can offer: the kinds of record, actions and people in the log."""
    kinds = await (
        await conn.execute("select distinct entity_type from audit_log order by 1")
    ).fetchall()
    actions = await (
        await conn.execute("select distinct action from audit_log order by 1")
    ).fetchall()
    actors = await (
        await conn.execute(
            "select distinct u.id, u.full_name from audit_log l"
            " join app_user u on u.id = l.actor_user_id order by u.full_name"
        )
    ).fetchall()
    return AuditFacets(
        entity_types=[
            {"value": row["entity_type"], "label": _entity_label(row["entity_type"])}
            for row in kinds
        ],
        actions=[row["action"] for row in actions],
        actors=[{"id": row["id"], "name": row["full_name"]} for row in actors],
    )
