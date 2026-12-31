"""How many interviews each person carries, and how fast their feedback comes
back (migration 0094).

Owners and administrators see everyone who interviews; anyone else sees their
own line. The weekly limit is the one each person (or an administrator) sets
under interviewer pools (0077), and scheduling warns before booking someone
past it rather than refusing: a busy week is sometimes the right call.

Late feedback is also escalated, by background work, to the job's recruiters
and whoever booked the interview (escalate_late_feedback).
"""

from __future__ import annotations

import datetime as dt
import uuid

from fastapi import APIRouter, Query
from pydantic import AwareDatetime, BaseModel, Field

from ats.api.deps import Caller, Session, Tx
from ats.core.scheduling import Interval, busy_source, clashes

router = APIRouter(tags=["interviews"])

LOAD = """
with people as (
  select m.user_id, u.full_name, u.job_title
    from membership m join app_user u on u.id = m.user_id
   where m.org_id = current_org_id() and m.is_active and not u.is_service
     and (%(everyone)s or m.user_id = current_user_id())
),
seats as (
  select ip.user_id, i.id, i.status, i.scheduled_start,
         coalesce(i.scheduled_end, i.scheduled_start + interval '1 hour') as ended,
         a.status as application_status,
         exists (select 1 from scorecard sc where sc.interview_id = i.id
                  and sc.submitted_by = ip.user_id and sc.submitted_at is not null) as sent
    from interview_participant ip
    join interview i on i.id = ip.interview_id
    join application a on a.id = i.application_id
   where ip.role in ('interviewer', 'shadow')
     and i.status in ('scheduled', 'rescheduled', 'completed')
     and i.scheduled_start is not null
),
setting as (select * from job_health_setting(current_org_id()))
select p.user_id, p.full_name as name, p.job_title, l.weekly_limit,
       (select count(*) from seats s where s.user_id = p.user_id
          and s.scheduled_start >= %(start)s and s.scheduled_start < %(start)s + interval '7 days'
       )::int as this_week,
       (select count(*) from seats s where s.user_id = p.user_id
          and s.scheduled_start >= %(start)s + interval '7 days'
          and s.scheduled_start < %(start)s + interval '14 days')::int as next_week,
       (select count(*) from seats s where s.user_id = p.user_id and not s.sent
          and s.ended < now() and s.ended > now() - interval '30 days'
          and s.application_status in ('active', 'on_hold'))::int as owed,
       (select count(*) from seats s, setting st where s.user_id = p.user_id and not s.sent
          and s.ended < now() - make_interval(days => st.feedback_days)
          and s.ended > now() - interval '30 days'
          and s.application_status in ('active', 'on_hold'))::int as overdue,
       (select count(*) from scorecard sc where sc.submitted_by = p.user_id
          and sc.submitted_at > now() - interval '90 days')::int as sent_90_days,
       (select round(percentile_cont(0.5) within group (order by extract(epoch from
                 sc.submitted_at - coalesce(i.scheduled_end, i.scheduled_start + interval '1 hour'))
                 / 3600)::numeric, 1)
          from scorecard sc join interview i on i.id = sc.interview_id
         where sc.submitted_by = p.user_id and sc.submitted_at > now() - interval '90 days'
           and i.scheduled_start is not null) as median_hours_to_feedback,
       (select st.feedback_days from setting st) as feedback_days
  from people p
  left join interviewer_load_limit l on l.org_id = current_org_id() and l.user_id = p.user_id
"""


class LoadRow(BaseModel):
    user_id: uuid.UUID
    name: str | None
    job_title: str | None
    weekly_limit: int | None
    this_week: int
    next_week: int
    # Interviews in the last 30 days whose feedback they have not sent.
    owed: int
    # Of those, past the organization's own limit (Settings, Job health).
    overdue: int
    sent_90_days: int
    # Middle of the last 90 days: half came back faster, half slower.
    median_hours_to_feedback: float | None
    over_limit: bool


class Load(BaseModel):
    week_start: dt.date
    feedback_days: int
    everyone: bool
    people: list[LoadRow]


class LoadCheck(BaseModel):
    user_id: uuid.UUID
    name: str | None
    that_week: int
    weekly_limit: int | None
    # Booking this one would take them past their limit.
    over: bool
    # Already in another interview, or busy in a connected calendar, at that time.
    clash: bool = False


class PublicProfile(BaseModel):
    """How a member is introduced to the candidates they will meet."""

    job_title: str | None = Field(default=None, max_length=120)


@router.get("/interviewer-load", response_model=Load)
async def interviewer_load(
    conn: Tx, caller: Caller, session: Session, week_start: dt.date | None = None
) -> Load:
    today = dt.datetime.now(dt.UTC).date()
    start = week_start or today - dt.timedelta(days=today.weekday())
    everyone = session.role in ("owner", "admin")
    rows = await (
        await conn.execute(
            LOAD + " order by p.full_name",  # noqa: S608 - a constant
            {"everyone": everyone,
             "start": dt.datetime.combine(start, dt.time(), tzinfo=dt.UTC)},
        )
    ).fetchall()
    people = [
        LoadRow(**{k: v for k, v in row.items() if k != "feedback_days"},
                over_limit=bool(row["weekly_limit"] and row["this_week"] > row["weekly_limit"]))
        for row in rows
        # Everyone is listed for themselves; across the team, only people who interview.
        if not everyone or row["this_week"] or row["next_week"] or row["owed"]
        or row["sent_90_days"] or row["weekly_limit"]
    ]
    days = rows[0]["feedback_days"] if rows else 2
    return Load(week_start=start, feedback_days=days, everyone=everyone, people=people)


@router.get("/interviewer-load/check", response_model=list[LoadCheck])
async def check_load(
    conn: Tx,
    caller: Caller,
    at: AwareDatetime,
    user_ids: list[uuid.UUID] = Query(default=[]),  # noqa: B008 - FastAPI's own idiom
    until: AwareDatetime | None = None,
    ignore_interview: uuid.UUID | None = None,
) -> list[LoadCheck]:
    """For a panel about to be booked from `at` until `until` (an hour, if not
    said): how many interviews each already has that week, whether this one takes
    them past their limit, and whether they are already busy then."""
    if not user_ids:
        return []
    rows = await (
        await conn.execute(
            """
            select u.id as user_id, u.full_name as name, l.weekly_limit,
                   (select count(*) from interview_participant ip
                      join interview i on i.id = ip.interview_id
                     where ip.user_id = u.id and ip.role in ('interviewer', 'shadow')
                       and i.status in ('scheduled', 'rescheduled', 'completed')
                       and i.id is distinct from %(ignore)s
                       and i.scheduled_start >= date_trunc('week', %(at)s::timestamptz)
                       and i.scheduled_start < date_trunc('week', %(at)s::timestamptz)
                                               + interval '7 days')::int as that_week
              from app_user u
              join membership m on m.user_id = u.id and m.org_id = current_org_id()
              left join interviewer_load_limit l on l.org_id = current_org_id()
                                                and l.user_id = u.id
             where u.id = any(%(users)s)
             order by u.full_name
            """,
            {"users": user_ids, "at": at, "ignore": ignore_interview},
        )
    ).fetchall()
    # Free or busy is for people who book interviews, not anyone with an account.
    books = await (
        await conn.execute("select exists (select 1 from job where can_manage_job(id)) as yes")
    ).fetchone()
    clashing: set[uuid.UUID] = set()
    if books and books["yes"]:
        slot = Interval(at, until if until and until > at else at + dt.timedelta(hours=1))
        members = [row["user_id"] for row in rows]
        busy = await busy_source().busy(conn, members, slot, ignore_interview=ignore_interview)
        clashing = set(clashes(slot, busy.blocks))
    return [
        LoadCheck(
            **row,
            over=bool(row["weekly_limit"]) and row["that_week"] >= row["weekly_limit"],
            clash=row["user_id"] in clashing,
        )
        for row in rows
    ]


@router.get("/account/profile", response_model=PublicProfile)
async def my_profile(conn: Tx, caller: Caller) -> PublicProfile:
    row = await (
        await conn.execute("select job_title from app_user where id = %s", (caller.user_id,))
    ).fetchone()
    return PublicProfile(job_title=row["job_title"] if row else None)


@router.put("/account/profile", response_model=PublicProfile)
async def save_my_profile(body: PublicProfile, conn: Tx, caller: Caller) -> PublicProfile:
    title = (body.job_title or "").strip() or None
    await conn.execute(
        "select set_my_job_title(%s)", (title,)
    )
    return PublicProfile(job_title=title)
