"""Scheduling interviews and recording structured feedback on them.

A scorecard is rated attributes against criteria fixed before the interview
happened, not a free-text writeup: that is what makes a rejection defensible
when a candidate asks why, and what makes interviewer calibration reportable.

Scheduling needs management rights on the job. Interview feedback requires an
eligible panel assignment and an interview that has started.
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Any, Literal

import psycopg
from fastapi import APIRouter, HTTPException, Response, status
from pydantic import AwareDatetime, BaseModel, Field

from ats.api.deps import Caller, Tx
from ats.core.calendar import calendar_event
from ats.core.invites import queue_invites, queue_loop_invites

router = APIRouter(prefix="/applications", tags=["interviews"])
reference = APIRouter(tags=["interviews"])

InterviewKind = Literal[
    "phone_screen",
    "technical",
    "take_home",
    "onsite",
    "panel",
    "culture",
    "reference_check",
    "final",
]
InterviewStatus = Literal[
    "unscheduled",
    "scheduled",
    "rescheduled",
    "completed",
    "cancelled",
    "no_show",
]


async def _require_manage(conn: Tx, application_id: uuid.UUID) -> None:
    row = await (
        await conn.execute(
            "select exists(select 1 from application a where a.id=%s"
            " and can_manage_job(a.job_id)) as allowed",
            (application_id,),
        )
    ).fetchone()
    if not row or not row["allowed"]:
        raise HTTPException(403, "You cannot schedule interviews for this application.")


async def _require_view(conn: Tx, application_id: uuid.UUID) -> None:
    row = await (
        await conn.execute(
            "select exists(select 1 from application a where a.id=%s"
            " and can_view_job(a.job_id)) as allowed",
            (application_id,),
        )
    ).fetchone()
    if not row or not row["allowed"]:
        raise HTTPException(403, "You cannot view this application.")


# ---------------------------------------------------------------------------
# Shapes
# ---------------------------------------------------------------------------


async def _validate_interview(conn: Tx, application_id: uuid.UUID, values: dict[str, Any]) -> None:
    start, end = values.get("scheduled_start"), values.get("scheduled_end")
    if end and (not start or end <= start):
        raise HTTPException(422, "Interview end must follow its start.")
    if values.get("status") in {"scheduled", "rescheduled"} and not start:
        raise HTTPException(422, "A scheduled interview needs a start time.")
    if "status" in values and values["status"] is None:
        raise HTTPException(422, "Status cannot be empty.")
    if "send_invites" in values and values["send_invites"] is None:
        raise HTTPException(422, "Say whether to send calendar invitations.")
    if values.get("status") == "cancelled" and not (values.get("cancelled_reason") or "").strip():
        raise HTTPException(422, "Give a reason for cancellation.")
    if not (values.get("title") or "").strip():
        raise HTTPException(422, "An interview title is required.")
    if values.get("video_url") and not values["video_url"].startswith(("https://", "http://")):
        raise HTTPException(422, "Video links must use https:// or http://.")
    if values.get("meeting") and values.get("video_url_supplied"):
        raise HTTPException(422, "Paste a link or have one made, not both.")
    if values.get("job_stage_id"):
        stage = await (
            await conn.execute(
                "select s.id from job_stage s join application a on a.job_id=s.job_id"
                " where a.id=%s and s.id=%s",
                (application_id, values["job_stage_id"]),
            )
        ).fetchone()
        if stage is None:
            raise HTTPException(422, "The stage must belong to this application's job.")
    participants = values.get("participant_user_ids")
    if participants is not None:
        members = await (
            await conn.execute(
                "select user_id from membership where org_id=current_org_id() and is_active"
                " and user_id=any(%s)",
                (list(set(participants)),),
            )
        ).fetchall()
        if len(members) != len(set(participants)):
            raise HTTPException(422, "Every interviewer must be an active organization member.")


class ParticipantRow(BaseModel):
    user_id: uuid.UUID
    full_name: str | None
    role: str
    response: str
    # 'shadow' or 'reverse_shadow' for a trainee from the interview's pool (0077).
    training_stage: str | None = None


class ScorecardSummary(BaseModel):
    id: uuid.UUID
    submitted_by: uuid.UUID
    submitted_by_name: str | None
    overall: str | None
    summary: str | None
    submitted_at: dt.datetime | None
    # Someone else's, kept from a reader who still owes feedback of their own on
    # this application (0094): they see that it was sent, not what it says.
    hidden: bool = False


class AdjustmentRow(BaseModel):
    """Something the candidate asked for so they can do their best (0094)."""

    id: uuid.UUID
    kinds: list[str]
    note: str | None
    requested_at: dt.datetime
    acknowledged_at: dt.datetime | None
    acknowledged_by_name: str | None
    response_note: str | None


class InviteRow(BaseModel):
    """The latest invitation each person holds for an interview."""

    recipient: Literal["candidate", "interviewer"]
    name: str
    method: Literal["request", "cancel"]
    status: Literal["queued", "sent", "failed"]
    sequence: int
    sent_at: dt.datetime | None
    failed_reason: str | None


class CalendarEventSyncRow(BaseModel):
    user_id: uuid.UUID
    full_name: str | None
    provider: Literal["google", "microsoft"]
    action: Literal["upsert", "delete"]
    status: Literal["pending", "syncing", "synced", "failed"]
    last_error: str | None
    synced_at: dt.datetime | None


class InterviewRow(BaseModel):
    id: uuid.UUID
    application_id: uuid.UUID
    job_stage_id: uuid.UUID | None
    # The interviewer pool the panel comes from, if any.
    pool_id: uuid.UUID | None = None
    pool_name: str | None = None
    kind: str
    title: str
    status: str
    scheduled_start: dt.datetime | None
    scheduled_end: dt.datetime | None
    timezone: str | None
    location_text: str | None
    video_url: str | None
    # A Google Meet or Teams link openATS makes (0107): which, and why it isn't
    # there yet when it isn't.
    meeting_provider: Literal["google_meet", "teams", "zoom", "jitsi"] | None = None
    meeting_error: str | None = None
    cancelled_reason: str | None
    send_invites: bool = False
    # Set when the candidate asked in their portal for a different time; cleared
    # by the database once the time or the status moves.
    reschedule_asked_at: dt.datetime | None = None
    reschedule_note: str | None = None
    participants: list[ParticipantRow]
    scorecards: list[ScorecardSummary]
    can_submit_feedback: bool = False
    invites: list[InviteRow] = []
    calendar_events: list[CalendarEventSyncRow] = []
    # What the candidate is told to expect and prepare (0094).
    prep_notes: str | None = None
    adjustments: list[AdjustmentRow] = []
    # The interview day it is one session of, if any (0094).
    loop_id: uuid.UUID | None = None
    loop_title: str | None = None
    loop_position: int | None = None


class NewInterview(BaseModel):
    job_stage_id: uuid.UUID | None = None
    kind: InterviewKind
    title: str = Field(min_length=1, max_length=200)
    scheduled_start: AwareDatetime | None = None
    scheduled_end: AwareDatetime | None = None
    timezone: str | None = Field(default=None, max_length=100)
    location_text: str | None = Field(default=None, max_length=300)
    video_url: str | None = Field(default=None, max_length=500)
    # Have openATS make a Google Meet or Teams link through a panel member's
    # connected calendar, instead of pasting one (0107).
    meeting: Literal["google_meet", "teams", "zoom", "jitsi"] | None = None
    participant_user_ids: list[uuid.UUID] = Field(default_factory=list, max_length=20)
    # Email calendar invitations to the candidate and interviewers, and keep
    # them current as the interview changes.
    send_invites: bool = False
    # Trainees from the pool join in their training stage's part (0077).
    pool_id: uuid.UUID | None = None
    prep_notes: str | None = Field(default=None, max_length=4000)


class InterviewPatch(BaseModel):
    status: InterviewStatus | None = None
    scheduled_start: AwareDatetime | None = None
    scheduled_end: AwareDatetime | None = None
    timezone: str | None = Field(default=None, max_length=100)
    location_text: str | None = Field(default=None, max_length=300)
    video_url: str | None = Field(default=None, max_length=500)
    # Supplied, it asks for that kind of meeting; null stops asking and keeps
    # whatever link the interview has.
    meeting: Literal["google_meet", "teams", "zoom", "jitsi"] | None = None
    cancelled_reason: str | None = Field(default=None, max_length=500)
    send_invites: bool | None = None
    # Omitted leaves the roster alone; supplied replaces it outright, which is
    # simpler to reason about than incremental add/remove for a handful of
    # interviewers.
    participant_user_ids: list[uuid.UUID] | None = Field(default=None, max_length=20)
    # Supplied, it changes the pool, and with it each trainee's part; null clears it.
    pool_id: uuid.UUID | None = None
    prep_notes: str | None = Field(default=None, max_length=4000)


class AdjustmentAnswer(BaseModel):
    response_note: str | None = Field(default=None, max_length=2000)


class ScorecardResponseIn(BaseModel):
    attribute_id: uuid.UUID
    rating: int | None = None
    bool_value: bool | None = None
    text_value: str | None = Field(default=None, max_length=2000)
    note: str | None = Field(default=None, max_length=2000)


class NewScorecard(BaseModel):
    overall: Literal["strong_no", "no", "mixed", "yes", "strong_yes"]
    summary: str | None = Field(default=None, max_length=4000)
    responses: list[ScorecardResponseIn] = Field(default_factory=list, max_length=50)


class ScorecardAttributeRow(BaseModel):
    id: uuid.UUID
    name: str
    description: str | None
    kind: str
    scale_min: int
    scale_max: int
    is_required: bool
    position: int


class ScorecardDetail(BaseModel):
    id: uuid.UUID
    submitted_by: uuid.UUID
    submitted_by_name: str | None
    overall: str | None
    summary: str | None
    submitted_at: dt.datetime | None
    responses: list[ScorecardResponseIn]


# ---------------------------------------------------------------------------
# Interviews
# ---------------------------------------------------------------------------


def _visible(row: dict[str, Any], reads_feedback: bool, caller_id: object) -> ScorecardSummary:
    """A scorecard as this reader may see it: their own always, others' once
    their own feedback on the application is in."""
    if reads_feedback or row["submitted_by"] == caller_id:
        return ScorecardSummary(**row)
    redacted: dict[str, Any] = {**row, "overall": None, "summary": None}
    return ScorecardSummary(**redacted, hidden=True)


async def _interview_rows(conn: Tx, application_id: uuid.UUID) -> list[InterviewRow]:
    interviews = await (
        await conn.execute(
            """
            select i.id, i.application_id, i.job_stage_id, i.kind::text as kind, i.title,
                   i.status::text as status, i.scheduled_start, i.scheduled_end, i.timezone,
                   i.location_text, i.video_url, i.meeting_provider, i.meeting_error,
                   i.cancelled_reason, i.send_invites,
                   i.reschedule_asked_at, i.reschedule_note, i.pool_id,
                   ip.name::text as pool_name, i.prep_notes, i.loop_id,
                   l.title as loop_title, i.loop_position,
                   can_submit_interview_feedback(i.id) as can_submit_feedback
              from interview i
              left join interviewer_pool ip on ip.id = i.pool_id
              left join interview_loop l on l.id = i.loop_id
             where i.application_id = %s
             order by coalesce(i.scheduled_start, i.created_at)
            """,
            (application_id,),
        )
    ).fetchall()
    allowed = await (
        await conn.execute(
            "select can_read_panel_feedback(%s) as ok, current_user_id() as me", (application_id,)
        )
    ).fetchone()
    reads_feedback = bool(allowed and allowed["ok"])
    caller_id = allowed["me"] if allowed else None

    result: list[InterviewRow] = []
    for interview in interviews:
        participants = await (
            await conn.execute(
                """
                select p.user_id, u.full_name, p.role::text as role, p.response::text as response,
                       p.training_stage::text as training_stage
                  from interview_participant p
                  left join app_user u on u.id = p.user_id
                 where p.interview_id = %s
                 order by u.full_name
                """,
                (interview["id"],),
            )
        ).fetchall()
        scorecards = await (
            await conn.execute(
                """
                select s.id, s.submitted_by, u.full_name as submitted_by_name,
                       s.overall::text as overall, s.summary, s.submitted_at
                  from scorecard s
                  left join app_user u on u.id = s.submitted_by
                 where s.interview_id = %s
                 order by s.submitted_at
                """,
                (interview["id"],),
            )
        ).fetchall()
        invites = await (
            await conn.execute(
                """
                select distinct on (lower(v.email))
                       v.recipient_kind::text as recipient,
                       coalesce(u.full_name,
                                case when v.recipient_kind = 'candidate' then (
                                  select nullif(trim(concat_ws(' ', c.first_name, c.last_name)), '')
                                    from interview i
                                    join application a on a.id = i.application_id
                                    join candidate c on c.id = canonical_candidate(a.candidate_id)
                                   where i.id = v.interview_id)
                                end,
                                v.email::text) as name,
                       v.method::text as method, v.status::text as status, v.sequence,
                       v.sent_at, v.failed_reason
                  from interview_invite v
                  left join app_user u on u.id = v.user_id
                 where v.interview_id = %s
                 order by lower(v.email), v.created_at desc, v.id desc
                """,
                (interview["id"],),
            )
        ).fetchall()
        adjustments = await (
            await conn.execute(
                """
                select x.id, x.kinds, x.note, x.requested_at, x.acknowledged_at,
                       u.full_name as acknowledged_by_name, x.response_note
                  from interview_adjustment x
                  left join app_user u on u.id = x.acknowledged_by
                 where x.interview_id = %s
                 order by x.requested_at
                """,
                (interview["id"],),
            )
        ).fetchall()
        calendar_events = await (
            await conn.execute(
                """
                select c.user_id, u.full_name, c.provider::text as provider,
                       s.action::text as action, s.status::text as status,
                       s.last_error, s.synced_at
                  from calendar_event_sync s
                  join calendar_connection c on c.id = s.connection_id
                  left join app_user u on u.id = c.user_id
                 where s.interview_id = %s
                 order by u.full_name, c.user_id
                """,
                (interview["id"],),
            )
        ).fetchall()
        result.append(
            InterviewRow(
                **interview,
                participants=[ParticipantRow(**row) for row in participants],
                scorecards=[_visible(row, reads_feedback, caller_id) for row in scorecards],
                adjustments=[AdjustmentRow(**row) for row in adjustments],
                invites=sorted(
                    (InviteRow(**row) for row in invites),
                    key=lambda row: (row.recipient != "candidate", row.name.lower()),
                ),
                calendar_events=[CalendarEventSyncRow(**row) for row in calendar_events],
            )
        )
    return result


@router.get("/{application_id}/interviews", response_model=list[InterviewRow])
async def list_interviews(
    application_id: uuid.UUID, conn: Tx, caller: Caller
) -> list[InterviewRow]:
    await _require_view(conn, application_id)
    return await _interview_rows(conn, application_id)


@router.post(
    "/{application_id}/interviews",
    response_model=list[InterviewRow],
    status_code=status.HTTP_201_CREATED,
)
async def schedule_interview(
    application_id: uuid.UUID, body: NewInterview, conn: Tx, caller: Caller
) -> list[InterviewRow]:
    await _require_manage(conn, application_id)
    await _validate_interview(
        conn, application_id, {**body.model_dump(), "video_url_supplied": bool(body.video_url)}
    )
    if body.pool_id:
        await _check_pool(conn, body.pool_id, body.participant_user_ids, new=True)
    interview_id = await create_interview(conn, caller, application_id, body)
    await queue_invites(conn, caller, interview_id)
    return await _interview_rows(conn, application_id)


async def create_interview(
    conn: Tx,
    caller: Caller,
    application_id: uuid.UUID,
    body: NewInterview,
    loop: tuple[uuid.UUID, int] | None = None,
) -> uuid.UUID:
    """Insert an interview and its panel. The caller has already checked rights and values."""
    application = await (
        await conn.execute(
            "select org_id, status::text as status from application where id = %s",
            (application_id,),
        )
    ).fetchone()
    if application is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such application.")
    # A closed application's interviews were cancelled with it (0100); none are booked anew.
    if application["status"] in ("hired", "rejected", "withdrawn"):
        raise HTTPException(
            409, "This application is closed, so no interview can be booked for it."
        )

    interview_status = "scheduled" if body.scheduled_start else "unscheduled"
    created = await (
        await conn.execute(
            """
            insert into interview (org_id, application_id, job_stage_id, kind, title, status,
                                   scheduled_start, scheduled_end, timezone, location_text,
                                   video_url, created_by, send_invites, pool_id, prep_notes,
                                   loop_id, loop_position)
            values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            returning id
            """,
            (
                application["org_id"],
                application_id,
                body.job_stage_id,
                body.kind,
                body.title,
                interview_status,
                body.scheduled_start,
                body.scheduled_end,
                body.timezone,
                body.location_text,
                body.video_url,
                caller.user_id,
                body.send_invites,
                body.pool_id,
                (body.prep_notes or "").strip() or None,
                loop[0] if loop else None,
                loop[1] if loop else None,
            ),
        )
    ).fetchone()
    assert created is not None
    interview_id = created["id"]

    for user_id in dict.fromkeys(body.participant_user_ids):
        await conn.execute(
            "insert into interview_participant (org_id, interview_id, user_id)"
            " values (%s,%s,%s) on conflict (interview_id, user_id) do nothing",
            (application["org_id"], interview_id, user_id),
        )
    if body.meeting:
        await request_meeting(conn, caller, interview_id, body.meeting)
    return uuid.UUID(str(interview_id))


async def request_meeting(
    conn: Tx, caller: Caller, interview_id: object, provider: str | None
) -> None:
    """Ask for a Google Meet or Teams link, or with None stop asking."""
    try:
        await conn.execute(
            "select request_interview_meeting(%s, %s, %s)",
            (interview_id, provider, caller.user_id),
        )
    except psycopg.errors.CheckViolation as exc:
        raise HTTPException(422, str(exc).splitlines()[0]) from None


@router.patch("/{application_id}/interviews/{interview_id}", response_model=list[InterviewRow])
async def amend_interview(
    application_id: uuid.UUID,
    interview_id: uuid.UUID,
    body: InterviewPatch,
    conn: Tx,
    caller: Caller,
) -> list[InterviewRow]:
    await _require_manage(conn, application_id)
    existing_row = await (
        await conn.execute(
            "select * from interview where id=%s and application_id=%s for update",
            (interview_id, application_id),
        )
    ).fetchone()
    if existing_row is None:
        raise HTTPException(404, "No such interview on this application.")
    merged = {
        **existing_row,
        **body.model_dump(exclude_unset=True),
        "video_url_supplied": bool(body.video_url),
    }
    await _validate_interview(conn, application_id, merged)
    # The meeting is not a column: it is asked for below, once the panel is set.
    supplied = body.model_dump(exclude_unset=True, exclude={"participant_user_ids", "meeting"})
    if merged.get("pool_id") and ("pool_id" in supplied or body.participant_user_ids is not None):
        panel = body.participant_user_ids
        if panel is None:
            roster = await (
                await conn.execute(
                    "select user_id from interview_participant"
                    " where interview_id = %s and role <> 'organizer'",
                    (interview_id,),
                )
            ).fetchall()
            panel = [row["user_id"] for row in roster]
        await _check_pool(conn, merged["pool_id"], panel, new="pool_id" in supplied)

    if supplied:
        # Rescheduling with a new time and no explicit status moves it out of
        # 'unscheduled' or flags the change, rather than leaving a stale status.
        # Clearing a time is not a reschedule: only a start that is still set moves it.
        if (
            "status" not in supplied
            and ("scheduled_start" in supplied or "scheduled_end" in supplied)
            and merged.get("scheduled_start") is not None
        ):
            existing = await (
                await conn.execute(
                    "select status::text as status from interview where id=%s", (interview_id,)
                )
            ).fetchone()
            if existing and existing["status"] == "scheduled":
                supplied["status"] = "rescheduled"
            elif existing and existing["status"] == "unscheduled":
                supplied["status"] = "scheduled"
        assignments = ", ".join(f"{name} = %s" for name in supplied)
        params: list[object] = [*supplied.values(), interview_id, application_id]
        updated = await (
            await conn.execute(
                f"update interview set {assignments}, updated_at = now()"  # noqa: S608
                " where id = %s and application_id = %s returning id",
                params,
            )
        ).fetchone()
        if updated is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "No such interview.")

    if body.participant_user_ids is None and "pool_id" in supplied:
        await _refresh_training(conn, interview_id)
    if body.participant_user_ids is not None:
        await conn.execute(
            "delete from interview_participant where interview_id = %s", (interview_id,)
        )
        application = await (
            await conn.execute("select org_id from application where id = %s", (application_id,))
        ).fetchone()
        assert application is not None
        for user_id in dict.fromkeys(body.participant_user_ids):
            await conn.execute(
                "insert into interview_participant (org_id, interview_id, user_id)"
                " values (%s,%s,%s) on conflict (interview_id, user_id) do nothing",
                (application["org_id"], interview_id, user_id),
            )

    # A meeting asked for, stopped, or replaced by a pasted link; or, with a new
    # panel, hosted by someone still on it.
    if "meeting" in body.model_fields_set:
        await request_meeting(conn, caller, interview_id, body.meeting)
    elif body.video_url and existing_row["meeting_provider"]:
        await request_meeting(conn, caller, interview_id, None)
    elif body.participant_user_ids is not None and existing_row["meeting_provider"]:
        await request_meeting(conn, caller, interview_id, existing_row["meeting_provider"])

    # Whatever changed, the invitations now match it: revisions, cancellations
    # for anyone removed, or nothing at all. A session of an interview day
    # changes the candidate's itinerary, which travels with the day's first.
    await queue_invites(conn, caller, interview_id)
    if existing_row["loop_id"]:
        await queue_loop_invites(conn, caller, existing_row["loop_id"], skip=interview_id)
    return await _interview_rows(conn, application_id)


@router.post(
    "/{application_id}/interviews/{interview_id}/adjustments/{adjustment_id}/acknowledge",
    response_model=list[InterviewRow],
)
async def acknowledge_adjustment(
    application_id: uuid.UUID,
    interview_id: uuid.UUID,
    adjustment_id: uuid.UUID,
    body: AdjustmentAnswer,
    conn: Tx,
    caller: Caller,
) -> list[InterviewRow]:
    """Say the adjustment is in hand, with what will be done; the candidate sees it."""
    await _require_manage(conn, application_id)
    updated = await (
        await conn.execute(
            "update interview_adjustment x set acknowledged_by = %s, acknowledged_at = now(),"
            " response_note = %s"
            " from interview i where x.id = %s and x.interview_id = i.id and i.id = %s"
            " and i.application_id = %s returning x.id",
            (
                caller.user_id,
                (body.response_note or "").strip() or None,
                adjustment_id,
                interview_id,
                application_id,
            ),
        )
    ).fetchone()
    if updated is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such adjustment.")
    return await _interview_rows(conn, application_id)


async def _check_pool(conn: Tx, pool_id: uuid.UUID, panel: list[uuid.UUID], *, new: bool) -> None:
    """A pool in use, and a trainee from it never on a panel without a qualified member."""
    pool = await (
        await conn.execute("select is_active from interviewer_pool where id = %s", (pool_id,))
    ).fetchone()
    if pool is None:
        raise HTTPException(422, "No such interviewer pool.")
    if new and not pool["is_active"]:
        raise HTTPException(422, "That interviewer pool is switched off.")
    stages = await (
        await conn.execute(
            "select stage::text as stage from interviewer_pool_member"
            " where pool_id = %s and user_id = any(%s)",
            (pool_id, list(panel)),
        )
    ).fetchall()
    found = {row["stage"] for row in stages}
    if found - {"qualified"} and "qualified" not in found:
        raise HTTPException(
            422,
            "A trainee needs a qualified interviewer from the same pool on the panel,"
            " to shadow or to watch them lead.",
        )


async def _refresh_training(conn: Tx, interview_id: uuid.UUID) -> None:
    """Each panel member's part again, after the interview's pool changed."""
    await conn.execute(
        """
        update interview_participant p
           set training_stage = t.stage,
               role = case when t.stage = 'shadow' then 'shadow'::participant_role
                           else 'interviewer'::participant_role end
          from (select x.id,
                       (select case m.stage when 'shadow' then 'shadow'::interviewer_stage
                                            when 'reverse_shadow'
                                            then 'reverse_shadow'::interviewer_stage end
                          from interview i
                          join interviewer_pool_member m on m.pool_id = i.pool_id
                                                        and m.user_id = x.user_id
                         where i.id = x.interview_id) as stage
                  from interview_participant x
                 where x.interview_id = %s and x.role <> 'organizer') t
         where p.id = t.id
        """,
        (interview_id,),
    )


# ---------------------------------------------------------------------------
# Scorecards
# ---------------------------------------------------------------------------


async def _resolve_template(
    conn: Tx, job_stage_id: uuid.UUID | None, interview_id: uuid.UUID
) -> uuid.UUID | None:
    """The stage's assigned template if one is configured, else the org's
    first active template -- so submitting feedback works without first
    building a template editor.
    """
    used = await (
        await conn.execute(
            "select template_id from scorecard where interview_id=%s order by created_at limit 1",
            (interview_id,),
        )
    ).fetchone()
    if used:
        return uuid.UUID(str(used["template_id"]))
    if job_stage_id is not None:
        mapped = await (
            await conn.execute(
                "select m.template_id from job_stage_scorecard m"
                " join scorecard_template t on t.id=m.template_id and t.is_active"
                " where m.job_stage_id = %s order by t.created_at limit 1",
                (job_stage_id,),
            )
        ).fetchone()
        if mapped:
            return uuid.UUID(str(mapped["template_id"]))
    fallback = await (
        await conn.execute(
            "select id from scorecard_template where is_active order by created_at limit 1"
        )
    ).fetchone()
    return uuid.UUID(str(fallback["id"])) if fallback else None


@reference.get(
    "/applications/{application_id}/interviews/{interview_id}/scorecard-attributes",
    response_model=list[ScorecardAttributeRow],
)
async def scorecard_attributes(
    application_id: uuid.UUID, interview_id: uuid.UUID, conn: Tx, caller: Caller
) -> list[ScorecardAttributeRow]:
    """What the current scorecard template asks for, so the form can render
    itself without the criteria being hard-coded on the client.
    """
    await _require_view(conn, application_id)
    interview = await (
        await conn.execute(
            "select job_stage_id from interview where id = %s and application_id = %s",
            (interview_id, application_id),
        )
    ).fetchone()
    if interview is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such interview.")
    template_id = await _resolve_template(conn, interview["job_stage_id"], interview_id)
    if template_id is None:
        return []
    rows = await (
        await conn.execute(
            "select id, name, description, kind::text as kind, scale_min, scale_max,"
            " is_required, position from scorecard_attribute"
            " where template_id = %s order by position",
            (template_id,),
        )
    ).fetchall()
    return [ScorecardAttributeRow(**row) for row in rows]


@router.post(
    "/{application_id}/interviews/{interview_id}/scorecard",
    response_model=ScorecardDetail,
    status_code=status.HTTP_201_CREATED,
)
async def submit_scorecard(
    application_id: uuid.UUID,
    interview_id: uuid.UUID,
    body: NewScorecard,
    conn: Tx,
    caller: Caller,
) -> ScorecardDetail:
    await _require_view(conn, application_id)
    permission = await (
        await conn.execute("select can_submit_interview_feedback(%s) as allowed", (interview_id,))
    ).fetchone()
    if not permission or not permission["allowed"]:
        raise HTTPException(
            403,
            "Only an assigned interviewer or shadow can submit feedback "
            "after the interview starts.",
        )
    # An interviewer can submit feedback without UPDATE rights on interviews.
    await conn.execute("select pg_advisory_xact_lock(hashtextextended(%s,0))", (str(interview_id),))
    interview = await (
        await conn.execute(
            "select job_stage_id from interview where id = %s and application_id = %s",
            (interview_id, application_id),
        )
    ).fetchone()
    if interview is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such interview.")

    template_id = await _resolve_template(conn, interview["job_stage_id"], interview_id)
    if template_id is None:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "No scorecard template is configured for this org."
        )

    # Serialize criteria edits against feedback, so the submitted answers keep
    # the same meaning even if an administrator is editing concurrently.
    await conn.execute("select pg_advisory_xact_lock(hashtextextended(%s,1))", (str(template_id),))
    existing = await (
        await conn.execute(
            "select 1 from scorecard where interview_id = %s and submitted_by = %s",
            (interview_id, caller.user_id),
        )
    ).fetchone()
    if existing is not None:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "You have already submitted a scorecard for this interview."
        )

    attributes = await (
        await conn.execute(
            "select * from scorecard_attribute where template_id=%s",
            (template_id,),
        )
    ).fetchall()
    expected = {row["id"]: row for row in attributes}
    responses = {row.attribute_id: row for row in body.responses}
    if len(responses) != len(body.responses) or responses.keys() - expected.keys():
        raise HTTPException(422, "Use each attribute from this interview's template at most once.")
    for attribute_id, attribute in expected.items():
        response = responses.get(attribute_id)
        if response is None:
            if attribute["is_required"]:
                raise HTTPException(422, f"Feedback is required for {attribute['name']}.")
            continue
        values = {
            "rating": response.rating,
            "yes_no": response.bool_value,
            "text": response.text_value,
        }
        value = values[attribute["kind"]]
        if any(v is not None for k, v in values.items() if k != attribute["kind"]):
            raise HTTPException(422, "The response type does not match its attribute.")
        if value is None or (isinstance(value, str) and not value.strip()):
            if attribute["is_required"]:
                raise HTTPException(422, f"Feedback is required for {attribute['name']}.")
        elif attribute["kind"] == "rating" and response.rating is not None:
            if not attribute["scale_min"] <= response.rating <= attribute["scale_max"]:
                raise HTTPException(422, f"Rating is outside the scale for {attribute['name']}.")

    created = await (
        await conn.execute(
            """
            insert into scorecard (org_id, application_id, interview_id, template_id,
                                   submitted_by, overall, summary, submitted_at)
            select a.org_id, %s, %s, %s, %s, %s, %s, now()
              from application a where a.id = %s
            returning id, submitted_by, overall::text as overall, summary, submitted_at
            """,
            (
                application_id,
                interview_id,
                template_id,
                caller.user_id,
                body.overall,
                body.summary,
                application_id,
            ),
        )
    ).fetchone()
    if created is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such application.")
    scorecard_id = created["id"]

    for response in body.responses:
        await conn.execute(
            """
            insert into scorecard_response (org_id, scorecard_id, attribute_id, rating,
                                            bool_value, text_value, note)
            select a.org_id, %s, %s, %s, %s, %s, %s from application a where a.id = %s
            on conflict (scorecard_id, attribute_id) do update set
              rating = excluded.rating, bool_value = excluded.bool_value,
              text_value = excluded.text_value, note = excluded.note, updated_at = now()
            """,
            (
                scorecard_id,
                response.attribute_id,
                response.rating,
                response.bool_value,
                response.text_value,
                response.note,
                application_id,
            ),
        )

    sender_row = await (
        await conn.execute("select full_name from app_user where id = %s", (caller.user_id,))
    ).fetchone()

    return ScorecardDetail(
        **created,
        submitted_by_name=sender_row["full_name"] if sender_row else None,
        responses=body.responses,
    )


# ---------------------------------------------------------------------------
# Reference: who can be scheduled
# ---------------------------------------------------------------------------


class InterviewStageOption(BaseModel):
    id: uuid.UUID
    name: str
    # So the form can suggest the kind of interview the stage holds.
    kind: str | None = None


@reference.get(
    "/applications/{application_id}/interview-stages", response_model=list[InterviewStageOption]
)
async def interview_stages(
    application_id: uuid.UUID, conn: Tx, caller: Caller
) -> list[InterviewStageOption]:
    await _require_view(conn, application_id)
    rows = await (
        await conn.execute(
            "select s.id,s.name,s.kind::text as kind from job_stage s"
            " join application a on a.job_id=s.job_id"
            " where a.id=%s order by s.position",
            (application_id,),
        )
    ).fetchall()
    return [InterviewStageOption(**row) for row in rows]


class OrgMember(BaseModel):
    user_id: uuid.UUID
    full_name: str | None
    email: str
    role: str


@reference.get("/members", response_model=list[OrgMember])
async def members(conn: Tx, caller: Caller) -> list[OrgMember]:
    rows = await (
        await conn.execute(
            """
            select u.id as user_id, u.full_name, u.email, m.role::text as role
              from membership m join app_user u on u.id = m.user_id
             where m.org_id = %s and m.is_active and not u.is_service
             order by u.full_name
            """,
            (caller.org_id,),
        )
    ).fetchall()
    return [OrgMember(**row) for row in rows]


@reference.get("/applications/{application_id}/interviews/{interview_id}/calendar")
async def download_calendar(
    application_id: uuid.UUID,
    interview_id: uuid.UUID,
    conn: Tx,
    caller: Caller,
) -> Response:
    await _require_view(conn, application_id)
    interview = await (
        await conn.execute(
            "select * from interview where id=%s and application_id=%s",
            (interview_id, application_id),
        )
    ).fetchone()
    if not interview:
        raise HTTPException(404, "No such interview.")
    if not interview["scheduled_start"]:
        raise HTTPException(409, "Schedule a start time before exporting the calendar event.")
    return Response(
        calendar_event(interview),
        media_type="text/calendar",
        headers={"Content-Disposition": 'attachment; filename="interview.ics"'},
    )


@reference.get(
    "/applications/{application_id}/interviews/{interview_id}/scorecards/{scorecard_id}",
    response_model=ScorecardDetail,
)
async def scorecard_detail(
    application_id: uuid.UUID,
    interview_id: uuid.UUID,
    scorecard_id: uuid.UUID,
    conn: Tx,
    caller: Caller,
) -> ScorecardDetail:
    await _require_view(conn, application_id)
    row = await (
        await conn.execute(
            "select s.*,u.full_name as submitted_by_name from scorecard s"
            " left join app_user u on u.id=s.submitted_by"
            " where s.id=%s and s.application_id=%s and s.interview_id=%s",
            (scorecard_id, application_id, interview_id),
        )
    ).fetchone()
    if not row:
        raise HTTPException(404, "No such scorecard.")
    if row["submitted_by"] != caller.user_id:
        allowed = await (
            await conn.execute("select can_read_panel_feedback(%s) as ok", (application_id,))
        ).fetchone()
        if not allowed or not allowed["ok"]:
            raise HTTPException(403, "Send your own feedback first; then you can read the panel's.")
    responses = await (
        await conn.execute(
            "select attribute_id,rating,bool_value,text_value,note from scorecard_response"
            " where scorecard_id=%s order by attribute_id",
            (scorecard_id,),
        )
    ).fetchall()
    return ScorecardDetail(**row, responses=[ScorecardResponseIn(**r) for r in responses])
