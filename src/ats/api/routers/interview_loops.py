"""Interview days: several sessions back to back, scheduled as one (0094).

Each session is an ordinary interview with its own panel, scorecard and
interviewers' invitations; the day ties them together. Finding a time looks at
every panel's weekly interview hours, less what they are already busy with in
openATS and in connected calendars, and fits the sessions in order with a break
between them. The candidate is sent one invitation for the day, with its
itinerary, rather than one per session.
"""

from __future__ import annotations

import datetime as dt
import uuid

from fastapi import APIRouter, HTTPException
from pydantic import AwareDatetime, BaseModel, Field

from ats.api.deps import Caller, Tx
from ats.api.routers.interviews import (
    InterviewKind,
    InterviewRow,
    NewInterview,
    _check_pool,
    _interview_rows,
    _require_manage,
    _validate_interview,
    create_interview,
)
from ats.api.routers.scheduling import _names, _weekly_hours
from ats.core.invites import queue_loop_invites
from ats.core.scheduling import (
    Interval,
    busy_source,
    day_starts,
    expand,
    intersect,
    subtract,
    valid_timezone,
    zone,
)

router = APIRouter(prefix="/applications", tags=["interviews"])

MAX_WINDOW = dt.timedelta(days=42)
PER_DAY = 3
OPTIONS = 12


class SessionShape(BaseModel):
    duration_minutes: int = Field(ge=15, le=240)
    participant_user_ids: list[uuid.UUID] = Field(min_length=1, max_length=20)


class DaySearch(BaseModel):
    window_start: AwareDatetime
    window_end: AwareDatetime
    timezone: str = Field(max_length=100)
    break_minutes: int = Field(default=15, ge=0, le=120)
    sessions: list[SessionShape] = Field(min_length=2, max_length=8)


class SessionTime(BaseModel):
    start: dt.datetime
    end: dt.datetime


class DayOption(BaseModel):
    start: dt.datetime
    end: dt.datetime
    sessions: list[SessionTime]


class DayOptions(BaseModel):
    options: list[DayOption]
    # Interviewers who have set no weekly interview hours: nobody can be fitted round them.
    missing_hours: list[str]
    # Whose connected calendar could not be read, so only openATS interviews counted.
    unreadable: list[str]


class Session(SessionShape):
    title: str = Field(min_length=1, max_length=200)
    kind: InterviewKind = "onsite"
    job_stage_id: uuid.UUID | None = None
    pool_id: uuid.UUID | None = None


class NewDay(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    start: AwareDatetime
    timezone: str = Field(max_length=100)
    break_minutes: int = Field(default=15, ge=0, le=120)
    location_text: str | None = Field(default=None, max_length=300)
    video_url: str | None = Field(default=None, max_length=500)
    prep_notes: str | None = Field(default=None, max_length=4000)
    send_invites: bool = True
    sessions: list[Session] = Field(min_length=2, max_length=8)


@router.post("/{application_id}/interview-days/suggest", response_model=DayOptions)
async def suggest_days(
    application_id: uuid.UUID, body: DaySearch, conn: Tx, caller: Caller
) -> DayOptions:
    """Times when each session's panel is free, in order, with the breaks."""
    await _require_manage(conn, application_id)
    if not valid_timezone(body.timezone):
        raise HTTPException(422, "Choose a recognized time zone.")
    now = dt.datetime.now(dt.UTC)
    window = Interval(max(body.window_start, now), body.window_end)
    if window.end <= window.start:
        raise HTTPException(422, "Choose dates that end in the future.")
    if window.end - window.start > MAX_WINDOW:
        raise HTTPException(422, "Look within about six weeks.")
    everyone = list(dict.fromkeys(u for s in body.sessions for u in s.participant_user_ids))
    hours = await _weekly_hours(conn, everyone)
    names = await _names(conn, everyone)
    missing = [user for user, rows in hours.items() if not rows]
    if missing:
        return DayOptions(options=[], missing_hours=[names.get(u, "Someone") for u in missing],
                          unreadable=[])
    busy = await busy_source().busy(conn, everyone, window)
    free_by_person = {
        user: subtract(expand(hours[user], window.start, window.end), busy.blocks.get(user, []))
        for user in everyone
    }
    free: list[list[Interval]] = []
    for session in body.sessions:
        common: list[Interval] | None = None
        for user in session.participant_user_ids:
            mine = free_by_person[user]
            common = mine if common is None else intersect(common, mine)
        free.append(common or [])
    every = day_starts(
        free=free,
        durations=[dt.timedelta(minutes=s.duration_minutes) for s in body.sessions],
        gap=dt.timedelta(minutes=body.break_minutes),
        window=window,
        timezone=body.timezone,
        limit=200,
    )
    # A few a day across more days is a real choice; twenty on two days is not.
    tz = zone(body.timezone)
    per_day: dict[dt.date, int] = {}
    found = []
    for day in every:
        local = day[0].start.astimezone(tz).date()
        if per_day.get(local, 0) < PER_DAY:
            per_day[local] = per_day.get(local, 0) + 1
            found.append(day)
        if len(found) >= OPTIONS:
            break
    return DayOptions(
        options=[
            DayOption(start=day[0].start, end=day[-1].end,
                      sessions=[SessionTime(start=s.start, end=s.end) for s in day])
            for day in found
        ],
        missing_hours=[],
        unreadable=[names.get(u, "Someone") for u in busy.unreadable],
    )


@router.post("/{application_id}/interview-days", response_model=list[InterviewRow],
             status_code=201)
async def schedule_day(
    application_id: uuid.UUID, body: NewDay, conn: Tx, caller: Caller
) -> list[InterviewRow]:
    """The day and its sessions, one after another from `start`, with the breaks."""
    await _require_manage(conn, application_id)
    if not valid_timezone(body.timezone):
        raise HTTPException(422, "Choose a recognized time zone.")
    if body.start <= dt.datetime.now(dt.UTC):
        raise HTTPException(422, "Choose a start in the future.")
    loop = await (
        await conn.execute(
            "insert into interview_loop (org_id, application_id, title, break_minutes, created_by)"
            " select a.org_id, a.id, %s, %s, %s from application a where a.id = %s returning id",
            (body.title.strip(), body.break_minutes, caller.user_id, application_id),
        )
    ).fetchone()
    if loop is None:
        raise HTTPException(404, "No such application.")
    at = body.start
    for position, session in enumerate(body.sessions, start=1):
        end = at + dt.timedelta(minutes=session.duration_minutes)
        interview = NewInterview(
            job_stage_id=session.job_stage_id,
            kind=session.kind,
            title=session.title.strip(),
            scheduled_start=at,
            scheduled_end=end,
            timezone=body.timezone,
            location_text=body.location_text,
            video_url=body.video_url,
            participant_user_ids=session.participant_user_ids,
            send_invites=body.send_invites,
            pool_id=session.pool_id,
            prep_notes=body.prep_notes,
        )
        await _validate_interview(conn, application_id, interview.model_dump())
        if session.pool_id:
            await _check_pool(conn, session.pool_id, session.participant_user_ids, new=True)
        await create_interview(conn, caller, application_id, interview, loop=(loop["id"], position))
        at = end + dt.timedelta(minutes=body.break_minutes)
    # Interviewers get their own session; the candidate the day, on its first.
    await queue_loop_invites(conn, caller, loop["id"])
    return await _interview_rows(conn, application_id)
