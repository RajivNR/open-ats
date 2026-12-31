"""Every interview the caller can see, in one list (the Interviews page).

Overview shows the next few and the feedback most recently owed; this is the
whole of each, so "and 103 more" has somewhere to go. Row-level security
decides which interviews a person sees, as it does on a candidate's profile:
an interviewer sees the ones they are on, a recruiter the jobs they work.
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from ats.api.deps import Caller, Tx
from ats.api.routers.overview import NAME

router = APIRouter(prefix="/interviews", tags=["interviews"])

InterviewView = Literal["upcoming", "feedback", "past", "unscheduled", "awaiting_feedback"]


class PanelSeat(BaseModel):
    user_id: uuid.UUID
    name: str
    role: str
    # Whether they have submitted a scorecard for this interview.
    submitted: bool


class InterviewListItem(BaseModel):
    interview_id: uuid.UUID
    application_id: uuid.UUID
    candidate_id: uuid.UUID
    candidate_name: str
    job_id: uuid.UUID
    job_title: str
    title: str
    kind: str
    status: str
    starts_at: dt.datetime | None
    ends_at: dt.datetime | None
    timezone: str | None
    location: str | None
    video_url: str | None
    panel: list[PanelSeat]
    # The caller sits on the panel.
    mine: bool
    # The caller interviewed, it has happened, and their scorecard is not in.
    feedback_owed: bool


class InterviewList(BaseModel):
    view: InterviewView
    total: int
    limit: int
    offset: int
    items: list[InterviewListItem]
    # How many are in each view, for the tabs, with the same job and who.
    counts: dict[str, int]


class InterviewNote(BaseModel):
    interview_id: uuid.UUID
    application_id: uuid.UUID
    candidate_id: uuid.UUID
    candidate_name: str
    job_title: str
    title: str
    status: str
    starts_at: dt.datetime
    ends_at: dt.datetime | None
    video_url: str | None
    content: str
    updated_at: dt.datetime | None


class InterviewNoteInput(BaseModel):
    content: str = Field(max_length=20000)


async def panel_interview(conn: Tx, interview_id: uuid.UUID, user_id: uuid.UUID) -> dict[str, Any]:
    """A scheduled interview the caller sits on, for their notes and recordings."""
    row = await (
        await conn.execute(
            f"""select i.id as interview_id, a.id as application_id,
                      c.id as candidate_id, {NAME} as candidate_name,
                      j.title as job_title, i.title, i.status::text as status,
                      i.scheduled_start as starts_at, i.scheduled_end as ends_at,
                      i.video_url
                 from interview i
                 join application a on a.id = i.application_id
                 join candidate c on c.id = a.candidate_id
                 join job j on j.id = a.job_id
                 join interview_participant p on p.interview_id = i.id
                where i.id = %s and p.user_id = %s
                  and can_view_job(a.job_id) and c.redacted_at is null""",
            (interview_id, user_id),
        )
    ).fetchone()
    if row is None:
        raise HTTPException(404, "No such interview on your panel.")
    if row["starts_at"] is None or row["status"] not in {"scheduled", "rescheduled", "completed"}:
        raise HTTPException(409, "Notes and recordings are available for scheduled interviews.")
    return dict(row)


class MeetingOptions(BaseModel):
    """Kinds of meeting link openATS can make here, besides Meet and Teams."""

    zoom: bool
    jitsi_base_url: str


@router.get("/meeting-options", response_model=MeetingOptions)
async def meeting_options(conn: Tx, caller: Caller) -> MeetingOptions:
    row = await (await conn.execute("select * from meeting_options()")).fetchone()
    assert row is not None
    return MeetingOptions(zoom=row["zoom"], jitsi_base_url=row["jitsi_base_url"])


@router.get("/{interview_id}/notes", response_model=InterviewNote)
async def get_interview_note(interview_id: uuid.UUID, conn: Tx, caller: Caller) -> InterviewNote:
    """The caller's private working note for a scheduled interview."""
    context = await panel_interview(conn, interview_id, caller.user_id)
    note = await (
        await conn.execute(
            "select content, updated_at from interview_note where interview_id=%s and author_id=%s",
            (interview_id, caller.user_id),
        )
    ).fetchone()
    return InterviewNote(
        **context,
        content=note["content"] if note else "",
        updated_at=note["updated_at"] if note else None,
    )


@router.put("/{interview_id}/notes", response_model=InterviewNote)
async def put_interview_note(
    interview_id: uuid.UUID, body: InterviewNoteInput, conn: Tx, caller: Caller
) -> InterviewNote:
    """Save only the caller's draft; this never submits a scorecard."""
    context = await panel_interview(conn, interview_id, caller.user_id)
    row = await (
        await conn.execute(
            """insert into interview_note (org_id, interview_id, author_id, content)
               values (%s,%s,%s,%s)
               on conflict (interview_id, author_id) do update
                 set content=excluded.content
               returning content, updated_at""",
            (caller.org_id, interview_id, caller.user_id, body.content),
        )
    ).fetchone()
    assert row is not None
    return InterviewNote(**context, content=row["content"], updated_at=row["updated_at"])


END = "coalesce(i.scheduled_end, i.scheduled_start + interval '1 hour')"
HELD = f"{END} < now()"
MINE = (
    "exists (select 1 from interview_participant mp"
    " where mp.interview_id = i.id and mp.user_id = %(user)s)"
)
# Owed only while the application is still open: a scorecard for someone already
# hired, rejected or withdrawn changes nothing, and would bury the ones that do.
OWED = f"""(i.status in ('scheduled', 'rescheduled', 'completed') and {HELD}
    and a.status in ('active', 'on_hold')
    and exists (select 1 from interview_participant op
                 where op.interview_id = i.id and op.user_id = %(user)s
                   and op.role = 'interviewer')
    and not exists (select 1 from scorecard sc
                     where sc.interview_id = i.id and sc.submitted_by = %(user)s
                       and sc.submitted_at is not null))"""

VIEWS: dict[str, tuple[str, str]] = {
    # (where, order by)
    "upcoming": (
        f"i.status in ('scheduled', 'rescheduled') and {END} >= now()",
        "i.scheduled_start, i.id",
    ),
    "feedback": (OWED, f"{END} desc, i.id"),
    "past": (
        f"(i.status in ('completed', 'no_show', 'cancelled')"
        f" or (i.status in ('scheduled', 'rescheduled') and {HELD}))",
        "coalesce(i.scheduled_start, i.updated_at) desc, i.id",
    ),
    "unscheduled": ("i.status = 'unscheduled'", "i.created_at, i.id"),
    # Held interviews where any interviewer's scorecard is still out, oldest first:
    # who the team is waiting on, not only the caller (the panel says who).
    "awaiting_feedback": (
        f"""i.status in ('scheduled', 'rescheduled', 'completed') and {HELD}
        and a.status in ('active', 'on_hold')
        and exists (select 1 from interview_participant wp
                     where wp.interview_id = i.id and wp.role = 'interviewer'
                       and not exists (select 1 from scorecard sc
                                        where sc.interview_id = i.id
                                          and sc.submitted_by = wp.user_id
                                          and sc.submitted_at is not null))""",
        f"{END}, i.id",
    ),
}


@router.get("", response_model=InterviewList)
async def list_interviews(
    conn: Tx,
    caller: Caller,
    view: InterviewView = "upcoming",
    who: Literal["mine", "everyone"] = "mine",
    job_id: uuid.UUID | None = None,
    limit: int = 25,
    offset: int = 0,
) -> InterviewList:
    """Interviews by view: coming up, feedback the caller owes, held, or still to schedule."""
    limit = max(1, min(limit, 100))
    offset = max(0, offset)
    args: dict[str, Any] = {
        "user": caller.user_id,
        "job": job_id,
        "limit": limit,
        "offset": offset,
    }
    scope = """
          from interview i
          join application a on a.id = i.application_id
          join candidate c on c.id = a.candidate_id
          join job j on j.id = a.job_id
         where (%(job)s::uuid is null or a.job_id = %(job)s::uuid)
    """
    # Feedback owed is always the caller's own.
    scoped = scope + (f" and {MINE}" if who == "mine" else "")

    counts_sql = ", ".join(
        f"count(*) filter (where {where}) as {name}" for name, (where, _) in VIEWS.items()
    )
    counted = await (await conn.execute(f"select {counts_sql} {scoped}", args)).fetchone()
    owed = await (await conn.execute(f"select count(*) as n {scope} and {OWED}", args)).fetchone()
    assert counted is not None and owed is not None
    counts = {name: int(counted[name]) for name in VIEWS}
    counts["feedback"] = int(owed["n"])

    where, order = VIEWS[view]
    base = scope if view == "feedback" else scoped
    rows = await (
        await conn.execute(
            f"""
            select i.id as interview_id, a.id as application_id, c.id as candidate_id,
                   {NAME} as candidate_name, j.id as job_id, j.title as job_title,
                   i.title, i.kind::text as kind, i.status::text as status,
                   i.scheduled_start as starts_at, i.scheduled_end as ends_at, i.timezone,
                   i.location_text as location, i.video_url,
                   coalesce((
                     select jsonb_agg(jsonb_build_object(
                              'user_id', p.user_id,
                              'name', coalesce(u.full_name, u.email::text),
                              'role', p.role,
                              'submitted', exists (
                                select 1 from scorecard sc
                                 where sc.interview_id = i.id and sc.submitted_by = p.user_id
                                   and sc.submitted_at is not null))
                            order by p.role, u.full_name)
                       from interview_participant p
                       join app_user u on u.id = p.user_id
                      where p.interview_id = i.id), '[]'::jsonb) as panel,
                   {MINE} as mine,
                   {OWED} as feedback_owed
            {base} and {where}
             order by {order}
             limit %(limit)s offset %(offset)s
            """,
            args,
        )
    ).fetchall()
    return InterviewList(
        view=view,
        total=counts[view],
        limit=limit,
        offset=offset,
        items=[InterviewListItem(**row) for row in rows],
        counts=counts,
    )
