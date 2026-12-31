"""Reports, continued (migration 0098): the hiring plan and its forecast, the
team's activity, and the weekly summary email.

The forecast is deliberately simple, so anyone can check it: each open job's
furthest-along candidate, and how long the organization's own hires have
taken from that kind of stage to a hire over the past year. A job with
nobody in it cannot be forecast, and says so. Team activity is a workload
view for administrators, counts of what each person did, never a ranking.
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from ats.api.deps import Caller, Tx, require_role
from ats.core.auth import SessionContext
from ats.core.weekly_summary import summary_for

router = APIRouter(prefix="/reports", tags=["reports"])
Admin = Annotated[SessionContext, Depends(require_role("owner", "admin"))]

# The kinds of stage in the order a candidate meets them.
ORDER = ["lead", "applied", "review", "screen", "assessment", "interview", "offer"]
# Fewer past hires than this and an estimate is not offered.
MIN_SAMPLES = 3

Outlook = Literal["filled", "late", "at_risk", "on_track", "no_pipeline", "unknown"]


class PlanJob(BaseModel):
    job_id: uuid.UUID
    title: str
    reference: str
    department: str | None
    openings: int
    hires: int
    to_hire: int
    opened_at: dt.datetime | None
    days_open: int | None
    target_filled_by: dt.date | None
    # Active candidates by kind of stage, and the furthest any has reached.
    pipeline: dict[str, int]
    furthest: str | None
    # When the next hire is likely, from the organization's own history.
    projected: dt.date | None
    outlook: Outlook
    # In words: how the projection was reached, or why there is none.
    why: str
    # The organization's (or department's) usual time to fill, to compare.
    usual_days_to_fill: float | None


class PlanDepartment(BaseModel):
    department: str
    open_jobs: int
    openings: int
    hires: int
    to_hire: int
    at_risk: int


class Benchmark(BaseModel):
    step: str
    median_days: float
    samples: int


class HiringPlan(BaseModel):
    jobs: list[PlanJob]
    departments: list[PlanDepartment]
    benchmarks: list[Benchmark]
    to_hire: int
    at_risk: int
    late: int
    median_days_to_fill: float | None


def project(
    job: dict[str, Any],
    pipeline: dict[str, int],
    benchmarks: dict[str, tuple[float, int]],
    usual: float | None,
    today: dt.date,
) -> tuple[str | None, dt.date | None, Outlook, str]:
    """The furthest stage, the projected next hire, the outlook, and why."""
    to_hire = job["openings"] - job["hires"]
    target = job["target_filled_by"]
    if to_hire <= 0:
        return None, None, "filled", "Every opening is filled."
    furthest = next((kind for kind in reversed(ORDER) if pipeline.get(kind)), None)
    if furthest is None:
        outlook: Outlook = "late" if target and target < today else "no_pipeline"
        return None, None, outlook, "Nobody is in the running yet, so there is nothing to forecast."
    median, samples = benchmarks.get(furthest, (0.0, 0))
    if samples < MIN_SAMPLES:
        if usual is not None and job["opened_at"]:
            projected = max(today, (job["opened_at"] + dt.timedelta(days=usual)).date())
            why = (
                f"Too few past hires from this stage to go on, so the usual {round(usual)} days"
                " to fill from opening."
            )
        else:
            outlook = "late" if target and target < today else "unknown"
            return furthest, None, outlook, "Not enough past hires yet to forecast from."
    else:
        projected = today + dt.timedelta(days=round(median))
        why = (
            f"Furthest candidate at {furthest}; past hires took about {round(median)} days from"
            f" there ({samples} hires)."
        )
    if target and target < today:
        outlook = "late"
    elif target and projected > target:
        outlook = "at_risk"
    else:
        outlook = "on_track"
    return furthest, projected, outlook, why


@router.get("/hiring-plan", response_model=HiringPlan)
async def hiring_plan(conn: Tx, caller: Caller) -> HiringPlan:
    """Open jobs against their openings and targets, with a forecast for each."""
    benchmarks = {
        row["step"]: (float(row["median_days"]), row["samples"])
        for row in await (await conn.execute("select * from hiring_benchmarks()", ())).fetchall()
    }
    by_department = {
        row["department_id"]: (float(row["median_days"]), row["samples"])
        for row in await (
            await conn.execute("select * from hiring_benchmarks_by_department()", ())
        ).fetchall()
    }
    rows = await (
        await conn.execute(
            """
            select j.id as job_id, j.title, j.reference, j.department_id, d.name as department,
                   j.openings, j.opened_at, j.target_filled_by,
                   (select count(*) from application a
                     where a.job_id = j.id and a.status = 'hired')::int as hires,
                   coalesce((select jsonb_object_agg(kind, n) from (
                       select s.kind::text as kind, count(*)::int as n
                         from application a join job_stage s on s.id = a.current_stage_id
                        where a.job_id = j.id and a.status = 'active'
                        group by s.kind) k), '{}'::jsonb) as pipeline
              from job j left join department d on d.id = j.department_id
             where j.status = 'open'
             order by j.target_filled_by nulls last, j.opened_at
            """,
            (),
        )
    ).fetchall()
    today = dt.date.today()
    overall = benchmarks.get("opened")
    org_usual = overall[0] if overall and overall[1] >= MIN_SAMPLES else None
    jobs: list[PlanJob] = []
    for row in rows:
        dept = by_department.get(row["department_id"])
        usual = dept[0] if dept and dept[1] >= MIN_SAMPLES else org_usual
        pipeline = dict(row["pipeline"])
        furthest, projected, outlook, why = project(row, pipeline, benchmarks, usual, today)
        opened = row["opened_at"]
        jobs.append(
            PlanJob(
                job_id=row["job_id"],
                title=row["title"],
                reference=row["reference"],
                department=row["department"],
                openings=row["openings"],
                hires=row["hires"],
                to_hire=max(0, row["openings"] - row["hires"]),
                opened_at=opened,
                days_open=(dt.datetime.now(dt.UTC) - opened).days if opened else None,
                target_filled_by=row["target_filled_by"],
                pipeline=pipeline,
                furthest=furthest,
                projected=projected,
                outlook=outlook,
                why=why,
                usual_days_to_fill=usual,
            )
        )
    departments: dict[str, PlanDepartment] = {}
    for job in jobs:
        name = job.department or "No department"
        dept_row = departments.setdefault(
            name,
            PlanDepartment(department=name, open_jobs=0, openings=0, hires=0, to_hire=0, at_risk=0),
        )
        dept_row.open_jobs += 1
        dept_row.openings += job.openings
        dept_row.hires += job.hires
        dept_row.to_hire += job.to_hire
        dept_row.at_risk += job.outlook in ("at_risk", "late")
    # Jobs with hiring left to do first; within them, as the query ordered them.
    jobs.sort(key=lambda j: j.outlook == "filled")
    return HiringPlan(
        jobs=jobs,
        departments=sorted(departments.values(), key=lambda d: (-d.to_hire, d.department)),
        benchmarks=[
            Benchmark(step=step, median_days=median, samples=samples)
            for step, (median, samples) in sorted(
                benchmarks.items(),
                key=lambda kv: (
                    -1
                    if kv[0] == "opened"
                    else (ORDER.index(kv[0]) if kv[0] in ORDER else len(ORDER))
                ),
            )
        ],
        to_hire=sum(j.to_hire for j in jobs),
        at_risk=sum(j.outlook == "at_risk" for j in jobs),
        late=sum(j.outlook == "late" for j in jobs),
        median_days_to_fill=org_usual,
    )


class MemberActivity(BaseModel):
    user_id: uuid.UUID
    name: str | None
    role: str
    advanced: int
    rejected: int
    interviews: int
    scorecards: int
    # Middle of the hours from an interview ending to its scorecard.
    feedback_hours: float | None
    feedback_owed: int
    offers: int
    emails: int
    # Middle of the hours from a candidate's reply to this person's answer.
    reply_hours: float | None
    replies_waiting: int
    open_jobs: int
    active_candidates: int


class TeamActivity(BaseModel):
    since: dt.datetime
    members: list[MemberActivity]


@router.get("/team-activity", response_model=TeamActivity)
async def team_activity(conn: Tx, _: Admin, days: int = 30) -> TeamActivity:
    """What each member of the team did over a period, and what is on their plate now."""
    from ats.core.inbox_queries import THREADS as _THREADS

    days = max(7, min(days, 365))
    since = dt.datetime.now(dt.UTC) - dt.timedelta(days=days)
    rows = await (
        await conn.execute(
            f"""
            with waiting as (
              select assignee_id, count(*)::int as n from ({_THREADS}) t
               where t.waiting_since is not null group by assignee_id
            )
            select m.user_id, u.full_name as name, m.role::text as role,
              (select count(*) from decision d where d.actor_user_id = m.user_id
                and d.decision_type = 'advance' and d.occurred_at >= %(since)s)::int as advanced,
              (select count(*) from decision d where d.actor_user_id = m.user_id
                and d.decision_type = 'reject' and d.occurred_at >= %(since)s)::int as rejected,
              (select count(*) from interview i
                 join interview_participant p on p.interview_id = i.id
                where p.user_id = m.user_id and p.role = 'interviewer'
                  and i.status in ('scheduled', 'rescheduled', 'completed')
                  and i.scheduled_start between %(since)s and now())::int as interviews,
              (select count(*) from scorecard s where s.submitted_by = m.user_id
                and s.submitted_at >= %(since)s)::int as scorecards,
              (select round((percentile_cont(0.5) within group (order by extract(epoch from
                        s.submitted_at - coalesce(i.scheduled_end, i.scheduled_start)) / 3600
                      ))::numeric, 1)
                 from scorecard s join interview i on i.id = s.interview_id
                where s.submitted_by = m.user_id and s.submitted_at >= %(since)s
                  and s.submitted_at > coalesce(i.scheduled_end, i.scheduled_start))
                as feedback_hours,
              (select count(*) from interview i
                 join interview_participant p on p.interview_id = i.id and p.role = 'interviewer'
                where p.user_id = m.user_id
                  and i.status in ('scheduled', 'rescheduled', 'completed')
                  and coalesce(i.scheduled_end, i.scheduled_start) < now()
                  and coalesce(i.scheduled_end, i.scheduled_start) > now() - interval '30 days'
                  and not exists (select 1 from scorecard s where s.interview_id = i.id
                                   and s.submitted_by = m.user_id
                                   and s.submitted_at is not null))::int as feedback_owed,
              (select count(*) from offer o where o.created_by = m.user_id
                and o.created_at >= %(since)s)::int as offers,
              (select count(*) from message x where x.sent_by = m.user_id
                and x.direction = 'outbound' and x.cancelled_at is null
                and x.created_at >= %(since)s)::int as emails,
              (select round((percentile_cont(0.5) within group (order by extract(epoch from
                        answer.created_at - x.created_at) / 3600))::numeric, 1)
                 from message x
                 join lateral (select y.created_at, y.sent_by from message y
                                where y.conversation_id = x.conversation_id
                                  and y.direction = 'outbound' and y.cancelled_at is null
                                  and y.created_at > x.created_at
                                order by y.created_at limit 1) answer on true
                where x.direction = 'inbound' and x.created_at >= %(since)s
                  and answer.sent_by = m.user_id) as reply_hours,
              coalesce((select n from waiting w where w.assignee_id = m.user_id), 0)
                as replies_waiting,
              (select count(*) from job j where j.status = 'open'
                and (j.hiring_manager_id = m.user_id or exists (
                     select 1 from job_team_member t where t.job_id = j.id
                        and t.user_id = m.user_id and t.role = 'recruiter')))::int as open_jobs,
              (select count(*) from application a join job j on j.id = a.job_id
                where a.status = 'active' and j.status = 'open'
                  and (j.hiring_manager_id = m.user_id or exists (
                       select 1 from job_team_member t where t.job_id = j.id
                          and t.user_id = m.user_id and t.role = 'recruiter')))::int
                as active_candidates
              from membership m
              join app_user u on u.id = m.user_id and not u.is_service
             where m.org_id = current_org_id() and m.is_active
             order by u.full_name
            """,
            {"since": since},
        )
    ).fetchall()
    return TeamActivity(since=since, members=[MemberActivity(**row) for row in rows])


class WeeklySummary(BaseModel):
    subscribed: bool
    # What this week's email would say now, or null for a week with nothing in it.
    preview_subject: str | None
    preview_body: str | None


class WeeklySummaryChange(BaseModel):
    subscribed: bool


async def _weekly(conn: Tx) -> WeeklySummary:
    row = await (
        await conn.execute(
            "select exists (select 1 from report_subscription) as subscribed,"
            " (select full_name from app_user where id = current_user_id()) as name",
            (),
        )
    ).fetchone()
    first = ((row["name"] if row else None) or "").split()
    summary = await summary_for(conn, first[0] if first else None)
    return WeeklySummary(
        subscribed=bool(row and row["subscribed"]),
        preview_subject=summary[0] if summary else None,
        preview_body=summary[1] if summary else None,
    )


@router.get("/weekly-summary", response_model=WeeklySummary)
async def weekly_summary(conn: Tx, caller: Caller) -> WeeklySummary:
    return await _weekly(conn)


@router.put("/weekly-summary", response_model=WeeklySummary)
async def change_weekly_summary(
    body: WeeklySummaryChange, conn: Tx, caller: Caller
) -> WeeklySummary:
    if body.subscribed:
        await conn.execute(
            "insert into report_subscription (org_id, user_id)"
            " values (current_org_id(), current_user_id()) on conflict do nothing",
            (),
        )
    else:
        await conn.execute("delete from report_subscription", ())
    return await _weekly(conn)
