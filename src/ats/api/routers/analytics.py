"""Hiring analytics: the numbers and series behind the Reports dashboard.

One call returns everything the dashboard draws for a period, so every chart
and headline number describes the same slice and they always agree.

It reads the same tables as the reporting views (0009_reporting.sql), under the
caller's row-level policies: a hiring manager sees their own jobs, an
administrator sees them all. Nothing here is precomputed; the decision log and
the stage entries it maintains already hold the facts. A finished answer is
reused for that same person and period for ANALYTICS_CACHE_SECONDS
(ats.api.report_cache), so it can be that much behind.

Periods are counted back from now. "Previous" is the period of the same length
just before, so a change can be shown against something comparable.
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Any

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel

from ats.api.capacity import admitted_read
from ats.api.deps import Caller
from ats.api.report_cache import TtlCache
from ats.db import Conn

router = APIRouter(tags=["analytics"])

# The order a candidate moves through, and what to call each kind of stage.
STAGE_ORDER = ["lead", "applied", "review", "screen", "assessment", "interview", "offer", "hired"]
STAGE_LABELS = {
    "lead": "Lead",
    "applied": "Applied",
    "review": "Review",
    "screen": "Screen",
    "assessment": "Assessment",
    "interview": "Interview",
    "offer": "Offer",
    "hired": "Hired",
}
# How long someone can sit in one stage before it counts as stalled.
STALLED_DAYS = 7


class Headline(BaseModel):
    applications: int
    applications_previous: int
    hires: int
    hires_previous: int
    active: int
    open_jobs: int
    median_days_to_hire: float | None
    offer_acceptance_pct: float | None
    offers_decided: int
    stalled: int


class Week(BaseModel):
    week_start: dt.date
    applications: int
    # Interviews set for that week and not cancelled, whether or not held yet.
    interviews: int
    hires: int
    # Rejections by the team; candidates who withdrew are not counted here.
    rejections: int


class FunnelStep(BaseModel):
    kind: str
    label: str
    reached: int


class StageNow(BaseModel):
    kind: str
    label: str
    applications: int
    avg_days: float


class StageTime(BaseModel):
    kind: str
    label: str
    avg_days: float
    median_days: float
    entries: int


class SourceRow(BaseModel):
    source: str
    applications: int
    # Reached an interview stage or beyond: a source's quality shows here long
    # before it shows in hires.
    interviewed: int = 0
    hires: int
    rejected: int


class CampaignRow(BaseModel):
    """Applications from one tracking link, or one campaign tag (0082)."""

    campaign: str
    source: str
    # A tracking link the team made, rather than a utm_campaign tag.
    tracking_link: bool
    applications: int
    interviewed: int
    hires: int


class ReasonRow(BaseModel):
    reason: str
    count: int


class JobRow(BaseModel):
    job_id: uuid.UUID
    reference: str
    title: str
    status: str
    active: int
    new_applications: int
    hires: int
    stalled: int
    days_open: int | None


class Analytics(BaseModel):
    days: int
    start: dt.datetime
    end: dt.datetime
    stalled_after_days: int
    headline: Headline
    weekly: list[Week]
    funnel: list[FunnelStep]
    stages_now: list[StageNow]
    time_in_stage: list[StageTime]
    sources: list[SourceRow]
    campaigns: list[CampaignRow] = []
    rejections: list[ReasonRow]
    jobs: list[JobRow]


# Every query takes the same parameters, so the scope is applied identically.
SCOPE = "(%(job)s::uuid is null or a.job_id = %(job)s::uuid)"
# An application that reached an interview stage, or went past one.
INTERVIEWED = "a.id in (select application_id from interviewed_applications)"


def _ordered(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(rows, key=lambda row: STAGE_ORDER.index(row["kind"]))


reports: TtlCache[Analytics] = TtlCache()


@router.get("/analytics", response_model=Analytics)
async def analytics(
    request: Request,
    caller: Caller,
    days: int = Query(default=90, ge=7, le=730),
    job_id: uuid.UUID | None = None,
) -> Analytics:
    # A repeat visit is answered without waiting for a read slot.
    key = (caller.org_id, caller.user_id, days, job_id)
    cached = reports.get(key)
    if cached is not None:
        return cached
    async with admitted_read(request, caller) as conn:
        # The same person may have asked twice; the first may have finished
        # while this one waited for its turn.
        cached = reports.get(key)
        if cached is not None:
            return cached
        report = await _report(conn, days, job_id)
    reports.put(key, report)
    return report


async def _report(conn: Conn, days: int, job_id: uuid.UUID | None) -> Analytics:
    now = await (await conn.execute("select now() as now")).fetchone()
    assert now is not None
    end: dt.datetime = now["now"]
    start = end - dt.timedelta(days=days)
    params = {
        "start": start,
        "previous": start - dt.timedelta(days=days),
        "end": end,
        "job": job_id,
        "stalled": STALLED_DAYS,
    }

    queries: dict[str, tuple[str, bool]] = {}

    def collect(name: str, single: bool, sql: str) -> None:
        queries[name] = (sql, single)

    collect(
        "applied",
        True,
        f"""
        select count(*) filter (where a.applied_at >= %(start)s) as applications,
               count(*) filter (where a.applied_at >= %(previous)s
                                  and a.applied_at < %(start)s) as applications_previous,
               count(*) filter (where a.status = 'active') as active
          from scoped_applications a
         where {SCOPE}
        """,
    )
    collect(
        "hired",
        True,
        """
        select count(*) filter (where d.occurred_at >= %(start)s) as hires,
               count(*) filter (where d.occurred_at >= %(previous)s
                                  and d.occurred_at < %(start)s) as hires_previous,
               percentile_cont(0.5) within group (
                 order by extract(epoch from (d.occurred_at - d.applied_at)) / 86400.0
               ) filter (where d.occurred_at >= %(start)s) as median_days_to_hire
          from scoped_decisions d
         where d.decision_type = 'hire'
        """,
    )
    collect(
        "offers",
        True,
        """
        select count(*) filter (where d.decision_type = 'offer_accept') as accepted,
               count(*) as decided
          from scoped_decisions d
         where d.decision_type in ('offer_accept', 'offer_decline')
           and d.occurred_at >= %(start)s
        """,
    )
    collect(
        "stalled",
        True,
        """
        select count(*) as stalled
          from scoped_entries e
         where e.application_status = 'active' and e.exited_at is null
           and e.entered_at < %(end)s - make_interval(days => %(stalled)s)
        """,
    )
    collect(
        "open_jobs",
        True,
        """
        select count(*) as open_jobs from job j
         where j.status = 'open' and (%(job)s::uuid is null or j.id = %(job)s::uuid)
        """,
    )

    collect(
        "weekly",
        False,
        f"""
        with weeks as (
          select generate_series(date_trunc('week', %(start)s::timestamptz),
                                 date_trunc('week', %(end)s::timestamptz),
                                 interval '1 week') as week_start
        ), applications as (
          select date_trunc('week', a.applied_at) as week_start, count(*) as n
            from scoped_applications a
           where a.applied_at >= %(start)s
             and a.applied_at < date_trunc('week', %(end)s::timestamptz) + interval '1 week'
             and {SCOPE}
           group by 1
        ), decisions as (
          select date_trunc('week', d.occurred_at) as week_start,
                 count(*) filter (where d.decision_type = 'hire') as hires,
                 count(*) filter (where d.decision_type = 'reject') as rejections
            from scoped_decisions d
           where d.decision_type in ('hire', 'reject') and d.occurred_at >= %(start)s
             and d.occurred_at < date_trunc('week', %(end)s::timestamptz) + interval '1 week'
           group by 1
        ), interviews as (
          select date_trunc('week', i.scheduled_start) as week_start, count(*) as n
            from interview i join scoped_applications a on a.id = i.application_id
           where i.status not in ('cancelled', 'unscheduled')
             and i.scheduled_start >= %(start)s
             and i.scheduled_start < date_trunc('week', %(end)s::timestamptz) + interval '1 week'
             and {SCOPE}
           group by 1
        )
        select w.week_start::date as week_start, coalesce(a.n, 0) as applications,
               coalesce(d.hires, 0) as hires, coalesce(i.n, 0) as interviews,
               coalesce(d.rejections, 0) as rejections
          from weeks w
          left join applications a using (week_start)
          left join decisions d using (week_start)
          left join interviews i using (week_start)
         order by w.week_start
        """,
    )

    # Of the people who applied in the period, how many reached each kind of
    # stage. A stage kind appears only if a job in scope has one.
    collect(
        "funnel",
        False,
        """
        select s.kind::text as kind,
               count(distinct e.application_id) filter (where e.applied_at >= %(start)s)
                 as reached
          from scoped_stages s
          join job j on j.id = s.job_id
          left join scoped_entries e on e.job_stage_id = s.id
         where s.kind::text <> 'archived'
           and (%(job)s::uuid is null or s.job_id = %(job)s::uuid)
         group by s.kind
        """,
    )
    collect(
        "stages_now",
        False,
        """
        select s.kind::text as kind, sum(e.applications)::bigint as applications,
               sum(e.total_days) / sum(e.applications) as avg_days
          from (
              select job_stage_id, count(*) as applications,
                     sum(extract(epoch from (%(end)s - entered_at)) / 86400.0) as total_days
                from scoped_entries
               where application_status = 'active' and exited_at is null
               group by job_stage_id
          ) e
          join scoped_stages s on s.id = e.job_stage_id
         group by s.kind
        """,
    )
    collect(
        "time_in_stage",
        False,
        """
        select s.kind::text as kind,
               avg(extract(epoch from (coalesce(e.exited_at, %(end)s) - e.entered_at)) / 86400.0)
                 as avg_days,
               percentile_cont(0.5) within group (
                 order by extract(epoch from (coalesce(e.exited_at, %(end)s) - e.entered_at))
                          / 86400.0
               ) as median_days,
               count(*) as entries
          from scoped_entries e
          join scoped_stages s on s.id = e.job_stage_id
         where coalesce(e.exited_at, %(end)s) >= %(start)s
           and s.kind::text not in ('hired', 'archived')
         group by s.kind
        """,
    )
    collect(
        "sources",
        False,
        f"""
        select coalesce(cs.name, 'Not recorded') as source,
               count(*) as applications,
               count(*) filter (where {INTERVIEWED}) as interviewed,
               count(*) filter (where a.status = 'hired') as hires,
               count(*) filter (where a.status = 'rejected') as rejected
          from scoped_applications a
          left join candidate_source cs on cs.id = a.source_id
         where a.applied_at >= %(start)s and {SCOPE}
         group by 1
         order by 2 desc, 1
        """,
    )
    collect(
        "campaigns",
        False,
        f"""
        select coalesce(l.label, att.utm_campaign) as campaign,
               coalesce(cs.name, 'Not recorded') as source,
               l.id is not null as tracking_link,
               count(*) as applications,
               count(*) filter (where {INTERVIEWED}) as interviewed,
               count(*) filter (where a.status = 'hired') as hires
          from scoped_applications a
          join application_attribution att on att.application_id = a.id
          left join tracking_link l on l.id = att.tracking_link_id
          left join candidate_source cs on cs.id = a.source_id
         where a.applied_at >= %(start)s and {SCOPE}
           and (l.id is not null or att.utm_campaign is not null)
         group by l.id, coalesce(l.label, att.utm_campaign), cs.name
         order by 4 desc, 1
         limit 50
        """,
    )
    collect(
        "rejections",
        False,
        """
        select coalesce(r.label, 'No reason recorded') as reason, count(*) as count
          from scoped_decisions d
          left join reason_code r on r.id = d.reason_code_id
         where d.decision_type in ('reject', 'withdraw')
           and d.occurred_at >= %(start)s
         group by 1
         order by 2 desc, 1
        """,
    )
    collect(
        "jobs",
        False,
        """
        select j.id as job_id, j.reference, j.title, j.status::text as status,
               count(a.id) filter (where a.status = 'active') as active,
               count(a.id) filter (where a.applied_at >= %(start)s) as new_applications,
               count(a.id) filter (where a.status = 'hired'
                                     and a.closed_at >= %(start)s) as hires,
               count(a.id) filter (
                 where a.status = 'active' and h.stalled
               ) as stalled,
               extract(day from (%(end)s - j.opened_at))::int as days_open
          from job j
          left join scoped_applications a on a.job_id = j.id
          left join application_history h on h.application_id = a.id
         where (j.status = 'open' or j.id = %(job)s::uuid)
           and (%(job)s::uuid is null or j.id = %(job)s::uuid)
         group by j.id
         order by count(a.id) filter (where a.status = 'active') desc, j.title
        """,
    )

    # Reuse permission-scoped history as well as applications. Otherwise every
    # chart repeats the history tables' application-visibility subplans.
    parts = []
    for name, (sql, single) in queries.items():
        aggregate = "to_jsonb(q)" if single else "coalesce(jsonb_agg(q), '[]'::jsonb)"
        parts.append(f"(select {aggregate} from ({sql}) q) as {name}")
    result = await (
        await conn.execute(
            "with scoped_applications as materialized ("
            "select id, job_id, status, applied_at, closed_at, source_id "
            "from application a where " + SCOPE + "), "
            "scoped_stages as materialized (select id, job_id, kind from job_stage), "
            "scoped_entries as materialized ("
            "select e.application_id, e.job_stage_id, e.entered_at, e.exited_at, "
            "a.status as application_status, a.applied_at "
            "from application_stage_entry e "
            "join scoped_applications a on a.id = e.application_id), "
            "scoped_decisions as materialized ("
            "select d.application_id, d.decision_type, d.occurred_at, d.reason_code_id, "
            "a.applied_at "
            "from decision d "
            "join scoped_applications a on a.id = d.application_id "
            "where d.decision_type in "
            "('hire', 'offer_accept', 'offer_decline', 'reject', 'withdraw') "
            "and d.occurred_at >= %(previous)s), "
            "application_history as materialized ("
            "select e.application_id, "
            "bool_or(e.exited_at is null and e.entered_at < "
            "%(end)s - make_interval(days => %(stalled)s)) as stalled, "
            "bool_or(s.kind in ('interview', 'offer', 'hired')) as interviewed "
            "from scoped_entries e join scoped_stages s on s.id = e.job_stage_id "
            "group by e.application_id), "
            "interviewed_applications as materialized ("
            "select application_id from application_history where interviewed) select "
            + ", ".join(parts),
            params,
        )
    ).fetchone()
    assert result is not None
    applied = result["applied"]
    hired = result["hired"]
    offers = result["offers"]
    stalled = result["stalled"]
    open_jobs = result["open_jobs"]
    weekly = result["weekly"]
    funnel = result["funnel"]
    stages_now = result["stages_now"]
    time_in_stage = result["time_in_stage"]
    sources = result["sources"]
    campaigns = result["campaigns"]
    rejections = result["rejections"]
    jobs = result["jobs"]

    decided = offers["decided"]
    return Analytics(
        days=days,
        start=start,
        end=end,
        stalled_after_days=STALLED_DAYS,
        headline=Headline(
            applications=applied["applications"],
            applications_previous=applied["applications_previous"],
            hires=hired["hires"],
            hires_previous=hired["hires_previous"],
            active=applied["active"],
            open_jobs=open_jobs["open_jobs"],
            median_days_to_hire=hired["median_days_to_hire"],
            offer_acceptance_pct=round(100.0 * offers["accepted"] / decided, 1)
            if decided
            else None,
            offers_decided=decided,
            stalled=stalled["stalled"],
        ),
        weekly=[Week(**row) for row in weekly],
        funnel=[
            FunnelStep(kind=row["kind"], label=STAGE_LABELS[row["kind"]], reached=row["reached"])
            for row in _ordered(funnel)
        ],
        stages_now=[
            StageNow(label=STAGE_LABELS[row["kind"]], **row) for row in _ordered(stages_now)
        ],
        time_in_stage=[
            StageTime(label=STAGE_LABELS[row["kind"]], **row) for row in _ordered(time_in_stage)
        ],
        sources=[SourceRow(**row) for row in sources],
        campaigns=[CampaignRow(**row) for row in campaigns],
        rejections=[ReasonRow(**row) for row in rejections],
        jobs=[JobRow(**row) for row in jobs],
    )
