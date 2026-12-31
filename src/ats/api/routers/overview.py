"""The Overview page: what needs the signed-in person today.

One call, answered under the caller's row-level policies, so an interviewer
sees their own panels and a recruiter sees the jobs they work. It answers four
questions:

- How is this week going? New applications against last week, interviews
  coming up, people waiting too long, and hires this month.
- Which interviews are coming up in the next seven days, and which am I on?
- Which interviews do I still owe feedback for?
- Who has waited longest in one stage?

Lists are short (the few that matter most) with a total, so the page can say
"and 12 more" and link to the full view.
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from ats.api.deps import Caller, Tx, require_role
from ats.api.routers.analytics import STALLED_DAYS
from ats.core.auth import SessionContext
from ats.core.email_config import mail_status

router = APIRouter(tags=["overview"])

LIST_SIZE = 6
UPCOMING_DAYS = 7
MENTION_DAYS = 14
EXCERPT = 160


class ThisWeek(BaseModel):
    applications: int
    applications_previous: int
    interviews_upcoming: int
    waiting: int
    hires_this_month: int
    offers_out: int
    # Of interviews_upcoming, the ones the caller sits on.
    interviews_mine: int = 0


class UpcomingInterview(BaseModel):
    interview_id: uuid.UUID
    candidate_id: uuid.UUID
    candidate_name: str
    job_title: str
    title: str
    kind: str
    starts_at: dt.datetime
    ends_at: dt.datetime | None
    video_url: str | None
    # The caller is on the panel or organizing it.
    mine: bool


class FeedbackDue(BaseModel):
    interview_id: uuid.UUID
    candidate_id: uuid.UUID
    candidate_name: str
    job_title: str
    title: str
    held_at: dt.datetime


class Waiting(BaseModel):
    application_id: uuid.UUID
    candidate_id: uuid.UUID
    candidate_name: str
    job_id: uuid.UUID
    job_title: str
    stage_name: str
    days_waiting: int


class NextStep(BaseModel):
    """An application whose next move is the caller's: they manage its job."""

    # new: arrived and not moved yet. decide: the panel's feedback is all in.
    # offer: approved, and waiting to be sent to the candidate.
    kind: Literal["new", "decide", "offer"]
    application_id: uuid.UUID
    candidate_id: uuid.UUID
    candidate_name: str
    job_id: uuid.UUID
    job_title: str
    since: dt.datetime


class FilledJob(BaseModel):
    """An open job the caller manages with every opening filled: close it next."""

    job_id: uuid.UUID
    title: str
    hires: int
    openings: int
    # Active applications the close will settle.
    still_in: int


class Mention(BaseModel):
    note_id: uuid.UUID
    candidate_id: uuid.UUID
    candidate_name: str
    author_name: str | None
    excerpt: str
    created_at: dt.datetime


class PipelineCounts(BaseModel):
    """Active applications on a job, by how far along they are."""

    new: int  # lead, applied, review
    screening: int  # screen, assessment
    interview: int
    offer: int


class JobPipeline(BaseModel):
    job_id: uuid.UUID
    title: str
    reference: str
    is_published: bool
    is_confidential: bool
    active: int
    new_this_week: int
    # Active applications in one stage longer than stalled_after_days.
    stalled: int
    stages: PipelineCounts


class WorkspaceOverview(BaseModel):
    can_review_candidates: bool = False
    can_schedule_interviews: bool = False
    stalled_after_days: int
    this_week: ThisWeek
    upcoming: list[UpcomingInterview]
    upcoming_total: int
    feedback_due: list[FeedbackDue]
    feedback_due_total: int
    waiting: list[Waiting]
    waiting_total: int
    # The first few of each kind, with how many there are of each.
    next_steps: list[NextStep] = Field(default_factory=list)
    next_steps_total: dict[str, int] = Field(default_factory=dict)
    # Open jobs with every opening filled, still taking applications.
    filled_jobs: list[FilledJob] = Field(default_factory=list)
    # Notes that mentioned the caller in the last fortnight, newest first.
    mentions: list[Mention] = Field(default_factory=list)
    mentions_total: int = 0
    # Open jobs the caller can see, busiest first, with where their people are.
    pipelines: list[JobPipeline] = Field(default_factory=list)
    open_jobs_total: int = 0


# Erased people keep their history but not their name.
NAME = (
    "case when c.redacted_at is not null then 'Removed candidate'"
    " else coalesce(nullif(trim(concat_ws(' ', coalesce(c.preferred_name, c.first_name),"
    " c.last_name)), ''), 'Unnamed candidate') end"
)


@router.get("/overview", response_model=WorkspaceOverview)
async def overview(conn: Tx, caller: Caller) -> WorkspaceOverview:
    params: dict[str, Any] = {
        "user": caller.user_id,
        "stalled": STALLED_DAYS,
        "upcoming": UPCOMING_DAYS,
        "size": LIST_SIZE,
        "mention_days": MENTION_DAYS,
        "excerpt": EXCERPT,
    }

    async def one(sql: str) -> dict[str, Any]:
        row = await (await conn.execute(sql, params)).fetchone()
        assert row is not None
        return dict(row)

    async def rows(sql: str) -> list[dict[str, Any]]:
        return [dict(row) for row in await (await conn.execute(sql, params)).fetchall()]

    week = await one(
        """
        select
          (select count(*) from application a
            where a.applied_at >= now() - interval '7 days') as applications,
          (select count(*) from application a
            where a.applied_at >= now() - interval '14 days'
              and a.applied_at < now() - interval '7 days') as applications_previous,
          (select count(*) from decision d
            where d.decision_type = 'hire'
              and d.occurred_at >= date_trunc('month', now())) as hires_this_month,
          -- Out means the candidate has it, not that one is being prepared.
          (select count(*) from offer o join application a on a.id = o.application_id
            where o.status = 'extended' and a.status = 'active') as offers_out
        """
    )

    # Interviews in the next week, soonest first. `mine` marks the ones the
    # caller is on; the rest are visible because they work that job.
    upcoming_where = """
          from interview i
          join application a on a.id = i.application_id
          join candidate c on c.id = a.candidate_id
          join job j on j.id = a.job_id
         where i.status in ('scheduled', 'rescheduled')
           and coalesce(i.scheduled_end, i.scheduled_start + interval '1 hour') >= now()
           and i.scheduled_start < now() + make_interval(days => %(upcoming)s)
    """
    upcoming = await rows(
        f"""
        select i.id as interview_id, c.id as candidate_id, {NAME} as candidate_name,
               j.title as job_title, i.title, i.kind::text as kind,
               i.scheduled_start as starts_at, i.scheduled_end as ends_at, i.video_url,
               exists (select 1 from interview_participant p
                        where p.interview_id = i.id and p.user_id = %(user)s) as mine
        {upcoming_where}
         order by i.scheduled_start
         limit %(size)s
        """
    )
    upcoming_total = await one(
        f"""
        select count(*) as n,
               count(*) filter (where exists (
                 select 1 from interview_participant p
                  where p.interview_id = i.id and p.user_id = %(user)s)) as mine
        {upcoming_where}
        """
    )

    # Held interviews the caller sat on as an interviewer and has not yet
    # submitted a scorecard for, on an application still open. Oldest owed first
    # would bury today's, so the most recent come first.
    feedback_where = """
          from interview i
          join interview_participant p on p.interview_id = i.id
               and p.user_id = %(user)s and p.role = 'interviewer'
          join application a on a.id = i.application_id
          join candidate c on c.id = a.candidate_id
          join job j on j.id = a.job_id
         where i.status in ('scheduled', 'rescheduled', 'completed')
           and coalesce(i.scheduled_end, i.scheduled_start + interval '1 hour') < now()
           and a.status in ('active', 'on_hold')
           and not exists (
             select 1 from scorecard sc
              where sc.interview_id = i.id and sc.submitted_by = %(user)s
                and sc.submitted_at is not null)
    """
    feedback = await rows(
        f"""
        select i.id as interview_id, c.id as candidate_id, {NAME} as candidate_name,
               j.title as job_title, i.title,
               coalesce(i.scheduled_end, i.scheduled_start + interval '1 hour') as held_at
        {feedback_where}
         order by held_at desc
         limit %(size)s
        """
    )
    feedback_total = await one(f"select count(*) as n {feedback_where}")

    waiting_where = """
          from application a
          join application_stage_entry e on e.application_id = a.id and e.exited_at is null
          join job_stage s on s.id = e.job_stage_id
          join candidate c on c.id = a.candidate_id
          join job j on j.id = a.job_id
         where a.status = 'active'
           and e.entered_at < now() - make_interval(days => %(stalled)s)
    """
    waiting = await rows(
        f"""
        select a.id as application_id, c.id as candidate_id, {NAME} as candidate_name,
               j.id as job_id, j.title as job_title, s.name as stage_name,
               extract(day from now() - e.entered_at)::int as days_waiting
        {waiting_where}
         order by e.entered_at
         limit %(size)s
        """
    )
    waiting_total = await one(f"select count(*) as n {waiting_where}")

    # What the caller can move on now. Someone left in the first stage past the
    # stalled line is under `waiting` instead, so nobody is listed twice.
    steps = await rows(
        f"""
        with mine as materialized (
          select j.id, j.title from job j where j.status = 'open' and can_manage_job(j.id)
        ), current as materialized (
          select a.id, a.candidate_id, m.id as job_id, m.title as job_title,
                 e.job_stage_id, e.entered_at, s.kind::text as stage_kind
            from mine m
            join application a on a.job_id = m.id and a.status = 'active'
            join application_stage_entry e on e.application_id = a.id and e.exited_at is null
            join job_stage s on s.id = e.job_stage_id
        ), steps as (
          select 'new' as kind, c.*, c.entered_at as since from current c
           where c.stage_kind in ('lead', 'applied')
             and c.entered_at >= now() - make_interval(days => %(stalled)s)
          union all
          select 'decide', c.*, held.last_in
            from current c
            cross join lateral (
              select max(sc.submitted_at) as last_in
                from interview i join scorecard sc on sc.interview_id = i.id
               where i.application_id = c.id and sc.submitted_at is not null
                 and (i.job_stage_id = c.job_stage_id or sc.submitted_at >= c.entered_at)
            ) held
           where held.last_in is not null and c.stage_kind <> 'offer'
             -- Nothing more to come: no interview still to hold or book, no scorecard owed.
             and not exists (
               select 1 from interview i
                where i.application_id = c.id
                  and (i.status = 'unscheduled'
                       or (i.status in ('scheduled', 'rescheduled')
                           and coalesce(i.scheduled_end,
                                        i.scheduled_start + interval '1 hour') > now())
                       or (i.status in ('scheduled', 'rescheduled', 'completed') and exists (
                         select 1 from interview_participant p
                          where p.interview_id = i.id and p.role = 'interviewer'
                            and not exists (select 1 from scorecard sc
                                             where sc.interview_id = i.id
                                               and sc.submitted_by = p.user_id
                                               and sc.submitted_at is not null)))))
          union all
          select 'offer', c.*, o.updated_at
            from current c join offer o on o.application_id = c.id and o.status = 'approved'
        ), ranked as (
          select s.*, count(*) over (partition by s.kind) as total,
                 row_number() over (partition by s.kind order by s.since, s.id) as n
            from steps s
        )
        select r.kind, r.id as application_id, c.id as candidate_id, {NAME} as candidate_name,
               r.job_id, r.job_title, r.since, r.total
          from ranked r join candidate c on c.id = r.candidate_id
         where r.n <= %(size)s
         order by r.kind, r.n
        """
    )

    filled = await rows(
        """
        select j.id as job_id, j.title, j.openings, t.hires, t.still_in
          from job j
          cross join lateral (
            select count(*) filter (where a.status = 'hired')::int as hires,
                   count(*) filter (where a.status = 'active')::int as still_in
              from application a where a.job_id = j.id) t
         where j.status = 'open' and t.hires >= j.openings and can_manage_job(j.id)
         order by j.title, j.id
        """
    )

    # Notes that mention the caller. note_mention is readable only alongside a
    # note the caller can see, so a note they have since lost sight of drops out.
    mention_where = """
          from note_mention nm
          join note n on n.id = nm.note_id
          join candidate c on c.id = n.candidate_id
          left join app_user au on au.id = n.author_id
         where nm.user_id = %(user)s
           and nm.created_at > now() - make_interval(days => %(mention_days)s)
    """
    mentions = await rows(
        f"""
        select n.id as note_id, c.id as candidate_id, {NAME} as candidate_name,
               au.full_name as author_name, n.created_at,
               case when length(n.body_md) > %(excerpt)s
                    then rtrim(left(n.body_md, %(excerpt)s)) || '…' else n.body_md end as excerpt
        {mention_where}
         order by n.created_at desc
         limit %(size)s
        """
    )
    mentions_total = await one(f"select count(*) as n {mention_where}")

    # Open jobs and where their active applications stand, in four groups an
    # eye can tell apart: new, screening, interview, offer.
    pipelines = await rows(
        """
        with open_jobs as (
          select j.id, j.title, j.reference, j.is_confidential,
                 exists (select 1 from job_posting p
                           join posting_channel ch on ch.id = p.channel_id
                          where p.job_id = j.id and p.status = 'published'
                            and ch.kind = 'careers_site') as is_published
            from job j
           where j.status = 'open'
        ), current as (
          select a.job_id, s.kind::text as kind, e.entered_at
            from application a
            join application_stage_entry e on e.application_id = a.id and e.exited_at is null
            join job_stage s on s.id = e.job_stage_id
           where a.status = 'active' and a.job_id in (select id from open_jobs)
        )
        select o.id as job_id, o.title, o.reference, o.is_published, o.is_confidential,
               count(c.job_id) as active,
               count(c.job_id) filter (
                 where c.entered_at < now() - make_interval(days => %(stalled)s)) as stalled,
               count(c.job_id) filter (where c.kind in ('lead', 'applied', 'review')) as new,
               count(c.job_id) filter (where c.kind in ('screen', 'assessment')) as screening,
               count(c.job_id) filter (where c.kind = 'interview') as interview,
               count(c.job_id) filter (where c.kind = 'offer') as offer,
               (select count(*) from application a
                 where a.job_id = o.id and a.applied_at >= now() - interval '7 days')
                 as new_this_week
          from open_jobs o
          left join current c on c.job_id = o.id
         group by o.id, o.title, o.reference, o.is_published, o.is_confidential
         order by count(c.job_id) desc, o.title
         limit %(size)s
        """
    )
    open_jobs_total = await one("select count(*) as n from job where status = 'open'")

    capabilities = await one("""
        select exists(select 1 from job where can_manage_job(id)) as can_schedule,
               exists(select 1 from membership where org_id=current_org_id()
                 and user_id=current_user_id() and is_active
                 and role in ('owner','admin','recruiter','hiring_manager')) as can_review
    """)
    return WorkspaceOverview(
        can_review_candidates=capabilities["can_review"],
        can_schedule_interviews=capabilities["can_schedule"],
        stalled_after_days=STALLED_DAYS,
        this_week=ThisWeek(
            applications=week["applications"],
            applications_previous=week["applications_previous"],
            interviews_upcoming=upcoming_total["n"],
            waiting=waiting_total["n"],
            hires_this_month=week["hires_this_month"],
            offers_out=week["offers_out"],
            interviews_mine=upcoming_total["mine"],
        ),
        upcoming=[UpcomingInterview(**row) for row in upcoming],
        upcoming_total=upcoming_total["n"],
        feedback_due=[FeedbackDue(**row) for row in feedback],
        feedback_due_total=feedback_total["n"],
        waiting=[Waiting(**row) for row in waiting],
        waiting_total=waiting_total["n"],
        next_steps=[
            NextStep(**{k: v for k, v in row.items() if k != "total"}) for row in steps
        ],
        next_steps_total={row["kind"]: row["total"] for row in steps},
        filled_jobs=[FilledJob(**row) for row in filled],
        mentions=[Mention(**row) for row in mentions],
        mentions_total=mentions_total["n"],
        pipelines=[
            JobPipeline(
                **{k: row[k] for k in JobPipeline.model_fields if k != "stages"},
                stages=PipelineCounts(**{k: row[k] for k in PipelineCounts.model_fields}),
            )
            for row in pipelines
        ],
        open_jobs_total=open_jobs_total["n"],
    )


# ---------------------------------------------------------------------------
# Getting set up: what a new organization still lacks before hiring for real.
# ---------------------------------------------------------------------------

Admin = Annotated[SessionContext, Depends(require_role("owner", "admin"))]

SetupKey = Literal["email", "timezone", "team", "careers_brand", "first_job", "candidate_emails"]


class SetupStep(BaseModel):
    key: SetupKey
    done: bool


class SetupProgress(BaseModel):
    # In the order to do them. The wording, and where each is done, is the web app's.
    steps: list[SetupStep]
    # The organization's time zone, so the page can suggest the viewer's own.
    timezone: str


@router.get("/overview/setup", response_model=SetupProgress)
async def setup_progress(conn: Tx, caller: Caller, admin: Admin) -> SetupProgress:
    """Owners and administrators: the first things a new organization sets up.

    Each step is read from what exists, so it is done however it was done.
    """
    source, problem = await mail_status(conn)
    row = await (
        await conn.execute(
            """
            select o.primary_timezone as timezone,
                   o.primary_timezone <> 'UTC' as timezone_done,
                   (o.logo_url is not null or o.brand_color is not null
                    or o.careers_intro is not null) as careers_brand,
                   (select count(*) from membership m where m.is_active) > 1
                     or exists (select 1 from team_invitation) as team,
                   exists (select 1 from job_posting p
                            where p.status = 'published' or p.published_at is not null)
                     as first_job,
                   exists (select 1 from automation_rule r
                            where r.is_active and r.trigger = 'application_received'
                              and r.action = 'email_candidate') as candidate_emails
              from organization o
             where o.id = current_org_id()
            """
        )
    ).fetchone()
    assert row is not None
    done: dict[SetupKey, bool] = {
        "email": source is not None and problem is None,
        "timezone": row["timezone_done"],
        "team": row["team"],
        "careers_brand": row["careers_brand"],
        "first_job": row["first_job"],
        "candidate_emails": row["candidate_emails"],
    }
    return SetupProgress(
        steps=[SetupStep(key=key, done=bool(value)) for key, value in done.items()],
        timezone=row["timezone"],
    )
