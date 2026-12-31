"""The team inbox (migration 0097): candidate replies waiting on someone.

A thread waits when the newest message in it came from the candidate and
nobody has answered or marked it handled since. It waits on whoever it was
given to, else the recruiter on the candidate's newest open application. Only
threads with people the caller can see are listed, as everywhere else.
Answering from here is the same send as from the profile.
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Literal

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel

from ats.api.deps import Caller, Tx
from ats.core.inbox_queries import THREADS as _THREADS

router = APIRouter(prefix="/inbox", tags=["inbox"])


class InboxThread(BaseModel):
    conversation_id: uuid.UUID
    candidate_id: uuid.UUID
    candidate_name: str | None
    job_title: str | None
    subject: str | None
    # The newest message: its opening words, who it was from, when.
    preview: str | None
    from_candidate: bool
    last_at: dt.datetime
    # Since when the thread has waited on the team; null once answered or handled.
    waiting_since: dt.datetime | None
    messages: int
    assignee_id: uuid.UUID | None
    assignee_name: str | None
    # Given to someone by name, rather than to the job's recruiter.
    assigned: bool
    handled_at: dt.datetime | None
    handled_by_name: str | None


class InboxCounts(BaseModel):
    mine: int
    everyone: int



@router.get("", response_model=list[InboxThread])
async def inbox(
    conn: Tx,
    caller: Caller,
    show: Literal["mine", "waiting", "all"] = "mine",
) -> list[InboxThread]:
    """Threads waiting on the caller, waiting on anyone, or every recent thread."""
    where = {
        "mine": "where waiting_since is not null and assignee_id = current_user_id()",
        "waiting": "where waiting_since is not null",
        "all": "",
    }[show]
    order = "waiting_since" if show != "all" else "last_at desc"
    rows = await (
        await conn.execute(
            f"select * from ({_THREADS}) threads {where} order by {order} limit 200", ()
        )
    ).fetchall()
    return [InboxThread(**row) for row in rows]


@router.get("/count", response_model=InboxCounts)
async def inbox_count(conn: Tx, caller: Caller) -> InboxCounts:
    row = await (
        await conn.execute(
            f"""
            select count(*) filter (where assignee_id = current_user_id())::int as mine,
                   count(*)::int as everyone
              from ({_THREADS}) threads where waiting_since is not null
            """,
            (),
        )
    ).fetchone()
    return InboxCounts(mine=row["mine"] if row else 0, everyone=row["everyone"] if row else 0)


async def _thread(conn: Tx, conversation_id: uuid.UUID) -> InboxThread:
    row = await (
        await conn.execute(
            f"select * from ({_THREADS}) threads where conversation_id = %s", (conversation_id,)
        )
    ).fetchone()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such conversation.")
    return InboxThread(**row)


async def _require_write(conn: Tx, conversation_id: uuid.UUID) -> None:
    row = await (
        await conn.execute(
            "select can_access_candidate(candidate_id, true) as allowed from conversation"
            " where id = %s",
            (conversation_id,),
        )
    ).fetchone()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such conversation.")
    if not row["allowed"]:
        raise HTTPException(403, "You cannot act on this conversation.")


class Handled(BaseModel):
    handled: bool


@router.post("/{conversation_id}/handled", response_model=InboxThread)
async def mark_handled(
    conversation_id: uuid.UUID, body: Handled, conn: Tx, caller: Caller
) -> InboxThread:
    """Nothing to say back, or answered some other way: it stops waiting. Or waits again."""
    await _require_write(conn, conversation_id)
    if body.handled:
        await conn.execute(
            "update conversation set handled_at = now(), handled_by = current_user_id()"
            " where id = %s",
            (conversation_id,),
        )
    else:
        await conn.execute(
            "update conversation set handled_at = null, handled_by = null where id = %s",
            (conversation_id,),
        )
    return await _thread(conn, conversation_id)


class Assignee(BaseModel):
    # Null hands it back to the job's recruiter.
    user_id: uuid.UUID | None


@router.put("/{conversation_id}/assignee", response_model=InboxThread)
async def assign(
    conversation_id: uuid.UUID, body: Assignee, conn: Tx, caller: Caller
) -> InboxThread:
    await _require_write(conn, conversation_id)
    if body.user_id is not None:
        member = await (
            await conn.execute(
                "select 1 from membership m where m.user_id = %s"
                " and m.org_id = current_org_id() and m.is_active"
                " and m.role in ('owner', 'admin', 'recruiter', 'hiring_manager')",
                (body.user_id,),
            )
        ).fetchone()
        if member is None:
            raise HTTPException(422, "Choose a recruiter, hiring manager or administrator.")
    await conn.execute(
        "update conversation set assignee_id = %s where id = %s", (body.user_id, conversation_id)
    )
    return await _thread(conn, conversation_id)
