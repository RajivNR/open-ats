"""The page a candidate books an interview time from, reached by a link (no session).

Split from scheduling.py, which issues the links.
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Any

from fastapi import APIRouter, HTTPException

from ats.api.routers.scheduling import (
    CLOSED_STATUSES,
    MAX_CANDIDATE_CHANGES,
    REQUEST_COLUMNS,
    BookSlot,
    CandidateCancel,
    Plan,
    PublicScheduling,
    Slot,
    _candidate,
    _now,
    _state,
    _times,
)
from ats.core.auth import token_hash
from ats.core.careers_site import brand_for_org
from ats.core.invites import queue_invites
from ats.core.scheduling import (
    Interval,
)
from ats.db import Conn, Principal, tenant_tx, unscoped_tx

public = APIRouter(prefix="/scheduling", tags=["scheduling"])

# ---------------------------------------------------------------------------
# The candidate's page
# ---------------------------------------------------------------------------

GONE = "This scheduling link is no longer active. Contact the person who sent it."


async def _resolve(token: str) -> tuple[uuid.UUID, Principal]:
    if len(token) > 200:
        raise HTTPException(404, "No such scheduling link.")
    async with unscoped_tx() as conn:
        found = await (
            await conn.execute("select * from scheduling_link(%s)", (token_hash(token),))
        ).fetchone()
    if found is None:
        raise HTTPException(404, "No such scheduling link.")
    if found["acting_user_id"] is None:
        raise HTTPException(410, GONE)
    return found["request_id"], Principal(found["org_id"], found["acting_user_id"])


async def _public_row(conn: Conn, request_id: uuid.UUID, *, lock: bool = False) -> dict[str, Any]:
    """The request as its issuer sees it, or gone if they no longer could act on it."""
    row = await (
        await conn.execute(
            f"""
            select {REQUEST_COLUMNS}, r.org_id, j.title as job_title, o.name as org_name,
                   can_manage_job(a.job_id) as can_manage, a.status::text as application_status
              from scheduling_request r
              join interview i on i.id = r.interview_id
              join application a on a.id = i.application_id
              join job j on j.id = a.job_id
              join organization o on o.id = r.org_id
             where r.id = %s
             {"for update of r" if lock else ""}
            """,  # noqa: S608
            (request_id,),
        )
    ).fetchone()
    if row is None or not row["can_manage"] or row["application_status"] in CLOSED_STATUSES:
        raise HTTPException(410, GONE)
    person = await _candidate(conn, row["application_id"])
    if person is None or person["redacted_at"] is not None or person["withdrawn"]:
        raise HTTPException(410, GONE)
    return {**row, "candidate_first_name": person["preferred_name"] or person["first_name"]}


def _plan_of(row: dict[str, Any], offered: list[Interval]) -> Plan:
    window = (
        Interval(row["window_start"], row["window_end"]) if row["mode"] == "availability" else None
    )
    return Plan(
        mode=row["mode"],
        duration=dt.timedelta(minutes=row["duration_minutes"]),
        offered=offered,
        window=window,
        min_notice=dt.timedelta(minutes=row["min_notice_minutes"]),
        buffer=dt.timedelta(minutes=row["buffer_minutes"]),
        timezone=row["timezone"],
    )


async def _bookable(conn: Conn, row: dict[str, Any]) -> list[Slot]:
    """Times the candidate can choose now: offered or available, and free for the whole panel."""
    offered = [
        Interval(t["starts_at"], t["ends_at"])
        for t in await (
            await conn.execute(
                "select starts_at, ends_at from scheduling_offered_time"
                " where request_id = %s order by starts_at",
                (row["id"],),
            )
        ).fetchall()
    ]
    panel = [
        r["user_id"]
        for r in await (
            await conn.execute(
                "select user_id from interview_participant where interview_id = %s",
                (row["interview_id"],),
            )
        ).fetchall()
    ]
    times = await _times(conn, _plan_of(row, offered), panel, ignore_interview=row["interview_id"])
    return [
        Slot(start=s.start, end=s.end)
        for s in times.slots
        if not s.busy and s.start != row["scheduled_start"]
    ]


def _can_change(row: dict[str, Any], now: dt.datetime) -> tuple[bool, dt.datetime | None]:
    if _state(row, now) != "booked" or row["scheduled_start"] is None:
        return False, None
    # In UTC: arithmetic on a time in the database's zone is wall-clock, so a
    # day's notice across a clock change would be 23 or 25 hours.
    start = row["scheduled_start"].astimezone(dt.UTC)
    deadline = start - dt.timedelta(minutes=row["min_notice_minutes"])
    return (now < deadline and row["candidate_changes"] < MAX_CANDIDATE_CHANGES), deadline


async def _public_view(conn: Conn, row: dict[str, Any]) -> PublicScheduling:
    now = _now()
    state = _state(row, now)
    can_change, deadline = _can_change(row, now)
    slots = await _bookable(conn, row) if state == "awaiting_candidate" or can_change else []
    return PublicScheduling(
        organization=row["org_name"],
        brand=await brand_for_org(row["org_id"]),
        job_title=row["job_title"],
        interview_title=row["interview_title"],
        kind=row["kind"],
        candidate_first_name=row["candidate_first_name"],
        duration_minutes=row["duration_minutes"],
        state="open" if state == "awaiting_candidate" else state,
        scheduled_start=row["scheduled_start"] if state == "booked" else None,
        scheduled_end=row["scheduled_end"] if state == "booked" else None,
        location_text=row["location_text"],
        video_url=row["video_url"] if state == "booked" else None,
        calendar_invitation=row["send_invites"],
        slots=slots,
        can_change=can_change,
        change_deadline=deadline,
        expires_at=row["expires_at"],
        organizer_timezone=row["timezone"],
    )


@public.get("/{token}", response_model=PublicScheduling)
async def open_link(token: str) -> PublicScheduling:
    request_id, principal = await _resolve(token)
    async with tenant_tx(principal) as conn:
        return await _public_view(conn, await _public_row(conn, request_id))


async def _lock_panel(conn: Conn, interview_id: uuid.UUID) -> None:
    """Serialize bookings that share an interviewer, so two candidates cannot
    both take the last free hour: the second waits, then sees the first's booking.
    """
    rows = await (
        await conn.execute(
            "select user_id from interview_participant where interview_id = %s order by user_id",
            (interview_id,),
        )
    ).fetchall()
    for row in rows:
        await conn.execute(
            "select pg_advisory_xact_lock(hashtextextended(%s, 7))",
            (f"interviewer-busy:{row['user_id']}",),
        )


@public.post("/{token}/book", response_model=PublicScheduling)
async def book(token: str, body: BookSlot) -> PublicScheduling:
    request_id, principal = await _resolve(token)
    async with tenant_tx(principal) as conn:
        row = await _public_row(conn, request_id, lock=True)
        now = _now()
        state = _state(row, now)
        rebooking, _ = _can_change(row, now)
        if state == "booked" and not rebooking:
            raise HTTPException(
                409, "This interview can no longer be moved from the link. Contact the recruiter."
            )
        if state in ("cancelled", "expired"):
            raise HTTPException(410, GONE)
        await _lock_panel(conn, row["interview_id"])
        wanted = body.start.astimezone(dt.UTC)
        choice = next((s for s in await _bookable(conn, row) if s.start == wanted), None)
        if choice is None:
            raise HTTPException(409, "That time is no longer available. Choose another.")
        await conn.execute(
            """
            update interview
               set scheduled_start = %s, scheduled_end = %s, timezone = coalesce(timezone, %s),
                   status = case when status = 'unscheduled' then 'scheduled'::interview_status
                                 else 'rescheduled'::interview_status end,
                   updated_at = now()
             where id = %s
            """,
            (choice.start, choice.end, row["timezone"], row["interview_id"]),
        )
        await conn.execute(
            "update scheduling_request set booked_at = coalesce(booked_at, now()),"
            " candidate_changes = candidate_changes + %s where id = %s",
            (1 if rebooking else 0, request_id),
        )
        await queue_invites(conn, principal, row["interview_id"])
        return await _public_view(conn, await _public_row(conn, request_id))


@public.post("/{token}/cancel", response_model=PublicScheduling)
async def candidate_cancel(token: str, body: CandidateCancel) -> PublicScheduling:
    """Cancel a booked interview, or say none of the times work. Either way the
    issuer gets a follow-up, and the interviewers' invitations are withdrawn.
    """
    request_id, principal = await _resolve(token)
    async with tenant_tx(principal) as conn:
        row = await _public_row(conn, request_id, lock=True)
        now = _now()
        state = _state(row, now)
        if state in ("cancelled", "expired"):
            raise HTTPException(410, GONE)
        if state == "booked" and row["scheduled_start"] <= now:
            raise HTTPException(409, "This interview has already started.")
        reason = " ".join((body.reason or "").split())
        booked = state == "booked"
        headline = (
            "The candidate cancelled from their scheduling link"
            if booked
            else "The candidate could not make any of the offered times"
        )
        await conn.execute(
            "update interview set status = 'cancelled', cancelled_reason = %s, updated_at = now()"
            " where id = %s",
            (f"{headline}: {reason}" if reason else f"{headline}.", row["interview_id"]),
        )
        await conn.execute(
            "update scheduling_request set status = 'cancelled' where id = %s", (request_id,)
        )
        await queue_invites(conn, principal, row["interview_id"])
        name = row["candidate_first_name"] or "The candidate"
        await conn.execute(
            "insert into follow_up_task (org_id, application_id, interview_id, assignee_id,"
            " title, due_at) values (%s,%s,%s,%s,%s, now())",
            (
                principal.org_id,
                row["application_id"],
                row["interview_id"],
                principal.user_id,
                (
                    f"{name} cancelled {row['interview_title']}"
                    if booked
                    else f"{name} could not make any time for {row['interview_title']}"
                )[:200],
            ),
        )
        return await _public_view(conn, await _public_row(conn, request_id))
