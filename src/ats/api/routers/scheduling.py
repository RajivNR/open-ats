"""Candidate self-scheduling: links that let a candidate choose an interview time.

A recruiter creates an interview without a time and sends the candidate a link.
The link offers either times the recruiter picked, or times worked out from the
panel's weekly hours less the interviews they already have. Choosing one gives
the interview its time, and from then on it is an ordinary interview: the same
calendar invitations, the same rescheduling, the same cancellation. The same
link lets the candidate move or cancel it, up to the notice the recruiter set.

The booking page has no session. Resolving the link names the member who issued
it, and everything after runs as that member under ordinary row-level security,
so a link can do nothing its issuer could not, and stops working the moment they
can no longer manage the job.
"""

from __future__ import annotations

import datetime as dt
import secrets
import uuid
from dataclasses import dataclass
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, status
from pydantic import AwareDatetime, BaseModel, Field, model_validator

from ats.api.deps import Caller, Tx
from ats.api.routers.interviews import (
    InterviewKind,
    NewInterview,
    _require_manage,
    _require_view,
    _validate_interview,
    create_interview,
)
from ats.api.routers.messaging import NewMessage, _queue_message
from ats.core.auth import token_hash
from ats.core.careers_site import PublicOrg
from ats.core.email_config import site_address
from ats.core.mail_delivery import deliver_message
from ats.core.scheduling import (
    Interval,
    WeeklyHours,
    busy_source,
    clashes,
    open_slots,
    valid_timezone,
    zone,
)
from ats.db import Conn, Principal, tenant_tx

router = APIRouter(prefix="/applications", tags=["scheduling"])
availability = APIRouter(prefix="/availability", tags=["scheduling"])

# Enough to fix a mistake or a clash, not enough to use the link as a way of
# holding a time open indefinitely.
MAX_CANDIDATE_CHANGES = 3
MAX_WINDOW = dt.timedelta(days=62)

SchedulingMode = Literal["offered_times", "availability"]
RequestState = Literal["awaiting_candidate", "booked", "cancelled", "expired"]


# Statuses after which a candidate can no longer book from a link.
CLOSED_STATUSES = frozenset({"hired", "rejected", "withdrawn"})


def _now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


# ---------------------------------------------------------------------------
# Shapes
# ---------------------------------------------------------------------------


class Slot(BaseModel):
    start: dt.datetime
    end: dt.datetime


class CheckedSlot(Slot):
    # Interviewers already busy at this time. A candidate is never shown these.
    busy: list[str] = []


class SchedulingOptions(BaseModel):
    mode: SchedulingMode
    duration_minutes: int = Field(ge=15, le=480)
    participant_user_ids: list[uuid.UUID] = Field(default_factory=list, max_length=20)
    # Recruiter-picked start times; each lasts `duration_minutes`.
    offered_starts: list[AwareDatetime] = Field(default_factory=list, max_length=20)
    window_start: AwareDatetime | None = None
    window_end: AwareDatetime | None = None
    min_notice_minutes: int = Field(default=240, ge=0, le=20160)
    buffer_minutes: int = Field(default=0, ge=0, le=120)
    timezone: str = Field(default="UTC", min_length=1, max_length=100)


class SchedulingPreview(BaseModel):
    slots: list[CheckedSlot]
    # Interviewers with no weekly hours, who make availability mode offer nothing.
    without_hours: list[str]
    # Interviewers whose connected calendar could not be read just now: the times
    # shown may clash with meetings there.
    unreadable_calendars: list[str] = []


class NewSchedulingRequest(SchedulingOptions):
    job_stage_id: uuid.UUID | None = None
    kind: InterviewKind
    title: str = Field(min_length=1, max_length=200)
    location_text: str | None = Field(default=None, max_length=300)
    video_url: str | None = Field(default=None, max_length=500)
    # A Google Meet or Teams link, made when the candidate books (0107).
    meeting: Literal["google_meet", "teams", "zoom", "jitsi"] | None = None
    send_invites: bool = True
    expires_in_days: int = Field(default=7, ge=1, le=60)
    email_candidate: bool = True
    # Added to the email above the link.
    note: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def _one_kind_of_link(self) -> NewSchedulingRequest:
        if self.meeting and self.video_url:
            raise ValueError("Paste a link or have one made, not both.")
        return self


class SchedulingRequestRow(BaseModel):
    id: uuid.UUID
    interview_id: uuid.UUID
    interview_title: str
    mode: SchedulingMode
    state: RequestState
    duration_minutes: int
    offered_times: list[Slot]
    window_start: dt.datetime | None
    window_end: dt.datetime | None
    min_notice_minutes: int
    buffer_minutes: int
    timezone: str
    expires_at: dt.datetime
    booked_at: dt.datetime | None
    scheduled_start: dt.datetime | None
    candidate_changes: int
    issued_by_name: str | None
    created_at: dt.datetime


class IssuedLink(BaseModel):
    request: SchedulingRequestRow
    # Shown once. Only its hash is stored, so a lost link is replaced, not recovered.
    link: str
    emailed: bool
    # Why the link was not emailed, when it was not.
    email_note: str | None = None


class ReissueLink(BaseModel):
    email_candidate: bool = True
    expires_in_days: int = Field(default=7, ge=1, le=60)
    note: str | None = Field(default=None, max_length=2000)


class WeeklyHoursRow(BaseModel):
    weekday: int = Field(ge=1, le=7)
    start: dt.time
    end: dt.time


class MyAvailability(BaseModel):
    timezone: str = Field(min_length=1, max_length=100)
    hours: list[WeeklyHoursRow] = Field(default_factory=list, max_length=50)


class PublicScheduling(BaseModel):
    organization: str
    # The organization's careers look, so the page is theirs (see careers_site).
    brand: PublicOrg | None = None
    job_title: str
    interview_title: str
    kind: str
    candidate_first_name: str | None
    duration_minutes: int
    state: Literal["open", "booked", "cancelled", "expired"]
    scheduled_start: dt.datetime | None
    scheduled_end: dt.datetime | None
    location_text: str | None
    # Only once booked: a link to a call is for the person with a time in it.
    video_url: str | None
    # Whether a calendar invitation follows by email once booked.
    calendar_invitation: bool
    slots: list[Slot]
    can_change: bool
    # Moving or cancelling from the link closes at this instant.
    change_deadline: dt.datetime | None
    expires_at: dt.datetime
    # The recruiter's zone, offered as a hint beside the candidate's own.
    organizer_timezone: str


class BookSlot(BaseModel):
    start: AwareDatetime


class CandidateCancel(BaseModel):
    reason: str | None = Field(default=None, max_length=500)


# ---------------------------------------------------------------------------
# Working out times
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Plan:
    """What a request offers, independent of whether it is saved yet."""

    mode: str
    duration: dt.timedelta
    offered: list[Interval]
    window: Interval | None
    min_notice: dt.timedelta
    buffer: dt.timedelta
    timezone: str


def _plan(options: SchedulingOptions) -> Plan:
    if not valid_timezone(options.timezone):
        raise HTTPException(422, "Choose a recognized time zone.")
    duration = dt.timedelta(minutes=options.duration_minutes)
    offered: list[Interval] = []
    window: Interval | None = None
    now = _now()
    if options.mode == "offered_times":
        starts = sorted(set(options.offered_starts))
        if not starts:
            raise HTTPException(422, "Offer at least one time.")
        if any(start <= now for start in starts):
            raise HTTPException(422, "Offered times must be in the future.")
        offered = [Interval(start, start + duration) for start in starts]
        for earlier, later in zip(offered, offered[1:], strict=False):
            if earlier.overlaps(later):
                raise HTTPException(422, "Offered times must not overlap.")
    else:
        if not options.participant_user_ids:
            raise HTTPException(422, "Add at least one interviewer to offer their available times.")
        if options.window_start is None or options.window_end is None:
            raise HTTPException(422, "Give the dates to offer times between.")
        if options.window_end <= options.window_start:
            raise HTTPException(422, "The date range must end after it starts.")
        if options.window_end <= now:
            raise HTTPException(422, "The date range must end in the future.")
        if options.window_end - options.window_start > MAX_WINDOW:
            raise HTTPException(422, "Offer times within about two months.")
        window = Interval(options.window_start, options.window_end)
    return Plan(
        mode=options.mode,
        duration=duration,
        offered=offered,
        window=window,
        min_notice=dt.timedelta(minutes=options.min_notice_minutes),
        buffer=dt.timedelta(minutes=options.buffer_minutes),
        timezone=options.timezone,
    )


async def _weekly_hours(
    conn: Conn, user_ids: list[uuid.UUID]
) -> dict[uuid.UUID, list[WeeklyHours]]:
    rows = await (
        await conn.execute(
            "select user_id, weekday, start_time, end_time, timezone"
            " from interviewer_availability where user_id = any(%s)"
            " order by weekday, start_time",
            (user_ids,),
        )
    ).fetchall()
    hours: dict[uuid.UUID, list[WeeklyHours]] = {user_id: [] for user_id in user_ids}
    for row in rows:
        hours[row["user_id"]].append(
            WeeklyHours(row["weekday"], row["start_time"], row["end_time"], row["timezone"])
        )
    return hours


async def _names(conn: Conn, user_ids: list[uuid.UUID]) -> dict[uuid.UUID, str]:
    rows = await (
        await conn.execute(
            "select id, coalesce(full_name, email::text) as name from app_user where id = any(%s)",
            (user_ids,),
        )
    ).fetchall()
    return {row["id"]: row["name"] for row in rows}


@dataclass(slots=True)
class Times:
    slots: list[CheckedSlot]
    # Interviewers with no weekly hours, in availability mode.
    missing_hours: list[uuid.UUID]
    unreadable: dict[uuid.UUID, str]


async def _times(
    conn: Conn,
    plan: Plan,
    user_ids: list[uuid.UUID],
    *,
    ignore_interview: uuid.UUID | None = None,
) -> Times:
    """Every time the plan could offer from now, who has set no hours, and whose
    calendar could not be read.

    Offered times come back with who is busy at each; availability times are
    free for everyone by construction.
    """
    earliest = _now() + plan.min_notice
    source = busy_source()
    if plan.mode == "offered_times":
        candidates = [slot for slot in plan.offered if slot.start >= earliest]
        if not candidates:
            return Times([], [], {})
        span = Interval(candidates[0].start - plan.buffer, candidates[-1].end + plan.buffer)
        busy = await source.busy(conn, user_ids, span, ignore_interview=ignore_interview)
        padded = {
            user_id: [Interval(b.start - plan.buffer, b.end + plan.buffer) for b in blocks]
            for user_id, blocks in busy.blocks.items()
        }
        names = await _names(conn, user_ids)
        slots = [
            CheckedSlot(
                start=slot.start,
                end=slot.end,
                busy=[names.get(user_id, "An interviewer") for user_id in clashes(slot, padded)],
            )
            for slot in candidates
        ]
        return Times(slots, [], busy.unreadable)

    assert plan.window is not None
    window = Interval(max(plan.window.start, earliest), plan.window.end)
    hours = await _weekly_hours(conn, user_ids)
    missing = [user_id for user_id, rows in hours.items() if not rows]
    if window.start >= window.end or missing:
        return Times([], missing, {})
    busy = await source.busy(conn, user_ids, window, ignore_interview=ignore_interview)
    found = open_slots(
        hours=hours,
        busy=busy.blocks,
        window=window,
        duration=plan.duration,
        buffer=plan.buffer,
        timezone=plan.timezone,
    )
    return Times([CheckedSlot(start=s.start, end=s.end) for s in found], [], busy.unreadable)


# ---------------------------------------------------------------------------
# Reading requests
# ---------------------------------------------------------------------------


def _state(row: dict[str, Any], now: dt.datetime) -> RequestState:
    if row["status"] == "cancelled" or row["interview_status"] in (
        "cancelled",
        "no_show",
        "completed",
    ):
        return "cancelled"
    if row["scheduled_start"] is not None:
        return "booked"
    if row["expires_at"] <= now:
        return "expired"
    return "awaiting_candidate"


REQUEST_COLUMNS = """
    r.id, r.interview_id, r.mode::text as mode, r.status::text as status, r.duration_minutes,
    r.window_start, r.window_end, r.min_notice_minutes, r.buffer_minutes, r.timezone,
    r.expires_at, r.booked_at, r.candidate_changes, r.created_at, r.created_by,
    i.title as interview_title, i.status::text as interview_status,
    i.scheduled_start, i.scheduled_end, i.location_text, i.video_url, i.kind::text as kind,
    i.application_id, i.send_invites
"""


async def _request_rows(
    conn: Conn, application_id: uuid.UUID, request_id: uuid.UUID | None = None
) -> list[SchedulingRequestRow]:
    rows = await (
        await conn.execute(
            f"""
            select {REQUEST_COLUMNS}, u.full_name as issued_by_name,
                   coalesce((select jsonb_agg(jsonb_build_object('start', t.starts_at,
                                                                  'end', t.ends_at)
                                              order by t.starts_at)
                               from scheduling_offered_time t where t.request_id = r.id),
                            '[]') as offered_times
              from scheduling_request r
              join interview i on i.id = r.interview_id
              left join app_user u on u.id = r.created_by
             where i.application_id = %s and (%s::uuid is null or r.id = %s::uuid)
             order by r.created_at desc
            """,  # noqa: S608
            (application_id, request_id, request_id),
        )
    ).fetchall()
    now = _now()
    return [
        SchedulingRequestRow(
            **{k: v for k, v in row.items() if k in SchedulingRequestRow.model_fields},
            state=_state(row, now),
        )
        for row in rows
    ]


@router.get("/{application_id}/scheduling-requests", response_model=list[SchedulingRequestRow])
async def list_requests(
    application_id: uuid.UUID, conn: Tx, caller: Caller
) -> list[SchedulingRequestRow]:
    await _require_view(conn, application_id)
    return await _request_rows(conn, application_id)


@router.post("/{application_id}/scheduling-requests/preview", response_model=SchedulingPreview)
async def preview(
    application_id: uuid.UUID, body: SchedulingOptions, conn: Tx, caller: Caller
) -> SchedulingPreview:
    """The times a link with these settings would offer right now."""
    await _require_manage(conn, application_id)
    await _validate_interview(
        conn,
        application_id,
        {"title": "preview", "participant_user_ids": body.participant_user_ids},
    )
    plan = _plan(body)
    users = list(dict.fromkeys(body.participant_user_ids))
    times = await _times(conn, plan, users)
    names = await _names(conn, [*times.missing_hours, *times.unreadable])
    return SchedulingPreview(
        slots=times.slots,
        without_hours=[names.get(user_id, "An interviewer") for user_id in times.missing_hours],
        unreadable_calendars=[
            f"{names.get(user_id, 'An interviewer')}: {reason}"
            for user_id, reason in times.unreadable.items()
        ],
    )


# ---------------------------------------------------------------------------
# Issuing links
# ---------------------------------------------------------------------------


def _link(token: str) -> str:
    base = site_address()
    return f"{base}/schedule/{token}" if base else f"/schedule/{token}"


async def _candidate(conn: Conn, application_id: uuid.UUID) -> dict[str, Any] | None:
    """The person behind an application, whether they can be written to, and why not."""
    return await (
        await conn.execute(
            """
            select c.id, c.first_name, c.preferred_name, c.redacted_at,
                   (select e.email::text from candidate_email e
                     where e.candidate_id = any(candidate_family(c.id))
                     order by e.is_primary desc, e.email limit 1) as email,
                   coalesce((select cr.granted = false from consent_record cr
                     where cr.candidate_id = any(candidate_family(c.id))
                       and cr.purpose = 'application_processing'
                     order by cr.occurred_at desc, cr.id desc limit 1), false) as withdrawn
              from application a
              join candidate c on c.id = canonical_candidate(a.candidate_id)
             where a.id = %s
            """,
            (application_id,),
        )
    ).fetchone()


async def _queue_link_email(
    conn: Conn,
    caller: Principal,
    application_id: uuid.UUID,
    request_id: uuid.UUID,
    link: str,
    note: str | None,
) -> tuple[uuid.UUID | None, str | None]:
    """Queue the link to the candidate's thread. Returns the message, or why there is none."""
    if not site_address():
        return (
            None,
            "Set the site address under Integrations → Email so emailed links open the"
            " booking page. Copy the link instead.",
        )
    person = await _candidate(conn, application_id)
    if person is None or person["redacted_at"] is not None:
        return None, "This candidate's record has been erased."
    if person["withdrawn"]:
        return None, "The candidate withdrew consent to processing, so nothing was sent."
    if not person["email"]:
        return None, "The candidate has no email address. Copy the link instead."
    details = await (
        await conn.execute(
            """
            select i.title, i.kind::text as kind, j.title as job_title, o.name as org_name,
                   r.duration_minutes, r.expires_at, r.timezone,
                   (select full_name from app_user where id = %s) as sender
              from scheduling_request r
              join interview i on i.id = r.interview_id
              join application a on a.id = i.application_id
              join job j on j.id = a.job_id
              join organization o on o.id = r.org_id
             where r.id = %s
            """,
            (caller.user_id, request_id),
        )
    ).fetchone()
    assert details is not None
    first = person["preferred_name"] or person["first_name"]
    expires = details["expires_at"].astimezone(zone(details["timezone"]))
    body = (
        f"{'Hello ' + first if first else 'Hello'},\n\n"
        f"{details['org_name']} would like to arrange an interview with you for the"
        f" {details['job_title']} role: {details['title']}."
        f" Please choose a time that suits you:\n\n{link}\n\n"
        f"It lasts {details['duration_minutes']} minutes. The same link lets you change or"
        f" cancel the time later. It works until {expires:%A} {expires.day}"
        f" {expires:%B %Y}.\n"
    )
    if note and note.strip():
        body += f"\n{note.strip()}\n"
    if details["sender"]:
        body += f"\n{details['sender']}\n{details['org_name']}\n"
    message = await _queue_message(
        person["id"],
        NewMessage(
            to=[person["email"]],
            subject=f"Choose a time: {details['title']} with {details['org_name']}",
            body_text=body,
        ),
        conn,
        caller,
    )
    return message.id, None


@router.post(
    "/{application_id}/scheduling-requests",
    response_model=IssuedLink,
    status_code=status.HTTP_201_CREATED,
)
async def create_request(
    application_id: uuid.UUID, body: NewSchedulingRequest, caller: Caller
) -> IssuedLink:
    # Its own transaction, so the email is committed before delivery is tried.
    async with tenant_tx(caller) as conn:
        await _require_manage(conn, application_id)
        await _require_open(conn, application_id)
        await _validate_interview(conn, application_id, body.model_dump())
        plan = _plan(body)
        users = list(dict.fromkeys(body.participant_user_ids))
        times = await _times(conn, plan, users)
        slots, missing = times.slots, times.missing_hours
        if missing:
            names = await _names(conn, missing)
            raise HTTPException(
                422,
                "No times can be offered until these interviewers set their weekly hours: "
                + ", ".join(names.get(user_id, "an interviewer") for user_id in missing)
                + ".",
            )
        if not any(not slot.busy for slot in slots):
            raise HTTPException(
                422,
                "None of those times can be booked: each is too soon or clashes with an"
                " interviewer's other interviews."
                if plan.mode == "offered_times"
                else "The interviewers have no time free in that range.",
            )

        interview_id = await create_interview(
            conn,
            caller,
            application_id,
            NewInterview(
                job_stage_id=body.job_stage_id,
                kind=body.kind,
                title=body.title,
                timezone=body.timezone,
                location_text=body.location_text,
                video_url=body.video_url,
                meeting=body.meeting,
                participant_user_ids=users,
                send_invites=body.send_invites,
            ),
        )
        token = secrets.token_urlsafe(32)
        created = await (
            await conn.execute(
                """
                insert into scheduling_request (org_id, interview_id, mode, token_hash,
                    duration_minutes, window_start, window_end, min_notice_minutes,
                    buffer_minutes, timezone, expires_at, created_by)
                values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s, now() + make_interval(hours => 24 * %s), %s)
                returning id
                """,
                (
                    caller.org_id,
                    interview_id,
                    body.mode,
                    token_hash(token),
                    body.duration_minutes,
                    plan.window.start if plan.window else None,
                    plan.window.end if plan.window else None,
                    body.min_notice_minutes,
                    body.buffer_minutes,
                    body.timezone,
                    body.expires_in_days,
                    caller.user_id,
                ),
            )
        ).fetchone()
        assert created is not None
        for slot in plan.offered:
            await conn.execute(
                "insert into scheduling_offered_time (org_id, request_id, starts_at, ends_at)"
                " values (%s,%s,%s,%s)",
                (caller.org_id, created["id"], slot.start, slot.end),
            )
        link = _link(token)
        message_id, note = (
            await _queue_link_email(conn, caller, application_id, created["id"], link, body.note)
            if body.email_candidate
            else (None, None)
        )
        [row] = await _request_rows(conn, application_id, created["id"])

    if message_id is not None:
        await deliver_message(caller, message_id)
    return IssuedLink(request=row, link=link, emailed=message_id is not None, email_note=note)


CLOSED_APPLICATION = "This application is closed, so no interview can be booked for it."


async def _require_open(conn: Conn, application_id: uuid.UUID) -> None:
    """A hired, rejected or withdrawn application takes no new scheduling links."""
    row = await (
        await conn.execute(
            "select status::text as status from application where id = %s", (application_id,)
        )
    ).fetchone()
    if row is None or row["status"] in CLOSED_STATUSES:
        raise HTTPException(409, CLOSED_APPLICATION)


async def _manageable_request(
    conn: Conn, application_id: uuid.UUID, request_id: uuid.UUID
) -> dict[str, Any]:
    await _require_manage(conn, application_id)
    row = await (
        await conn.execute(
            f"select {REQUEST_COLUMNS} from scheduling_request r"  # noqa: S608
            " join interview i on i.id = r.interview_id"
            " where r.id = %s and i.application_id = %s for update of r",
            (request_id, application_id),
        )
    ).fetchone()
    if row is None:
        raise HTTPException(404, "No such scheduling request on this application.")
    return dict(row)


@router.post("/{application_id}/scheduling-requests/{request_id}/link", response_model=IssuedLink)
async def reissue_link(
    application_id: uuid.UUID, request_id: uuid.UUID, body: ReissueLink, caller: Caller
) -> IssuedLink:
    """Replace the link. The old one stops working, and the new one acts for whoever issued it."""
    async with tenant_tx(caller) as conn:
        row = await _manageable_request(conn, application_id, request_id)
        if _state(row, _now()) == "cancelled":
            raise HTTPException(409, "This request was cancelled. Create a new one instead.")
        await _require_open(conn, application_id)
        token = secrets.token_urlsafe(32)
        await conn.execute(
            "update scheduling_request set token_hash = %s, created_by = %s,"
            " expires_at = greatest(expires_at, now() + make_interval(hours => 24 * %s))"
            " where id = %s",
            (token_hash(token), caller.user_id, body.expires_in_days, request_id),
        )
        link = _link(token)
        message_id, note = (
            await _queue_link_email(conn, caller, application_id, request_id, link, body.note)
            if body.email_candidate
            else (None, None)
        )
        [result] = await _request_rows(conn, application_id, request_id)
    if message_id is not None:
        await deliver_message(caller, message_id)
    return IssuedLink(request=result, link=link, emailed=message_id is not None, email_note=note)


@router.post(
    "/{application_id}/scheduling-requests/{request_id}/cancel",
    response_model=list[SchedulingRequestRow],
)
async def cancel_request(
    application_id: uuid.UUID, request_id: uuid.UUID, conn: Tx, caller: Caller
) -> list[SchedulingRequestRow]:
    """Stop the link working. An interview not yet booked is cancelled with it;
    a booked one stays, and is cancelled from the interview if that is the intent.
    """
    row = await _manageable_request(conn, application_id, request_id)
    await conn.execute(
        "update scheduling_request set status = 'cancelled' where id = %s", (request_id,)
    )
    if row["interview_status"] == "unscheduled":
        await conn.execute(
            "update interview set status = 'cancelled', updated_at = now(),"
            " cancelled_reason = 'Scheduling link withdrawn.' where id = %s",
            (row["interview_id"],),
        )
    return await _request_rows(conn, application_id)


# ---------------------------------------------------------------------------
# Interviewers' own weekly hours
# ---------------------------------------------------------------------------


@availability.get("/me", response_model=MyAvailability)
async def my_availability(conn: Tx, caller: Caller) -> MyAvailability:
    rows = await (
        await conn.execute(
            "select weekday, start_time as start, end_time as end, timezone"
            " from interviewer_availability where user_id = %s order by weekday, start_time",
            (caller.user_id,),
        )
    ).fetchall()
    if rows:
        timezone = rows[0]["timezone"]
    else:
        org = await (
            await conn.execute(
                "select primary_timezone from organization where id = %s", (caller.org_id,)
            )
        ).fetchone()
        timezone = (org or {}).get("primary_timezone") or "UTC"
    return MyAvailability(
        timezone=timezone,
        hours=[WeeklyHoursRow(weekday=r["weekday"], start=r["start"], end=r["end"]) for r in rows],
    )


@availability.put("/me", response_model=MyAvailability)
async def set_my_availability(body: MyAvailability, conn: Tx, caller: Caller) -> MyAvailability:
    """Replace the whole week. Overlapping stretches on a day merge when times are worked out."""
    if not valid_timezone(body.timezone):
        raise HTTPException(422, "Choose a recognized time zone.")
    for row in body.hours:
        if row.end <= row.start:
            raise HTTPException(422, "Each stretch of hours must end after it starts.")
    await conn.execute("delete from interviewer_availability where user_id = %s", (caller.user_id,))
    for row in body.hours:
        await conn.execute(
            "insert into interviewer_availability"
            " (org_id, user_id, weekday, start_time, end_time, timezone)"
            " values (%s,%s,%s,%s,%s,%s)",
            (caller.org_id, caller.user_id, row.weekday, row.start, row.end, body.timezone),
        )
    return await my_availability(conn, caller)
