"""Job alerts, the talent community, and counting visits to the careers site (0096).

A visitor leaves an address and what kind of job they want. Nothing is sent
until they follow the link in the confirmation email; after that the worker
emails them, at most once a day, the new jobs that match. Every email carries
a link of its own to change or stop the alert. Ticking "join our talent
community" also keeps them on file, with that consent, in the pool an
administrator chose.

The careers pages also report each step a visitor takes: the list, a job, the
apply form's steps, and applying. Only counts are kept, per day, job and where
the visitor came from. No cookie is set and nothing identifies anyone.
"""

from __future__ import annotations

import datetime as dt
import secrets
import uuid
from typing import Annotated, Literal

import psycopg
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field, field_validator

from ats.api.deps import Tx, require_role
from ats.api.routers.careers import _organization
from ats.core.attribution import Arrival, source_of
from ats.core.auth import SessionContext, token_hash
from ats.core.email_config import site_address
from ats.db import public_tx

public = APIRouter(prefix="/careers", tags=["careers"])
router = APIRouter(tags=["careers site"])
Admin = Annotated[SessionContext, Depends(require_role("owner", "admin"))]
Manager = Annotated[SessionContext, Depends(require_role("owner", "admin", "recruiter"))]


# ---------------------------------------------------------------------------
# On the careers site
# ---------------------------------------------------------------------------


class AlertDepartment(BaseModel):
    id: uuid.UUID
    name: str
    # The department this one sits inside, so the form can draw the tree it is
    # offering. An alert on a department covers everything inside it (0148),
    # which the form now says in as many words -- but a flat list of names
    # would not show what that sentence is promising.
    parent_id: uuid.UUID | None = None


class AlertOptions(BaseModel):
    enabled: bool
    departments: list[AlertDepartment]


class AlertSignUp(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    name: str | None = Field(default=None, max_length=200)
    department_id: uuid.UUID | None = None
    place: str | None = Field(default=None, max_length=100)
    keywords: str | None = Field(default=None, max_length=200)
    # Unticked by default, and separate from the alert: being kept on file is
    # its own consent.
    join_community: bool = False

    @field_validator("email")
    @classmethod
    def valid_email(cls, value: str) -> str:
        import re

        value = value.strip().lower()
        if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", value):
            raise ValueError("A valid email address is required.")
        return value


class AlertSignedUp(BaseModel):
    message: str


class AlertToken(BaseModel):
    token: str = Field(min_length=20, max_length=200)


class AlertConfirmed(BaseModel):
    confirmed: bool
    community: bool


class AlertView(BaseModel):
    email: str
    department_id: uuid.UUID | None
    department: str | None
    place: str | None
    keywords: str | None
    confirmed: bool
    in_community: bool


class AlertChange(AlertToken):
    department_id: uuid.UUID | None = None
    place: str | None = Field(default=None, max_length=100)
    keywords: str | None = Field(default=None, max_length=200)


async def _alert_options(org_id: uuid.UUID) -> AlertOptions:
    async with public_tx(org_id) as conn:
        setting = await (await conn.execute("select enabled from job_alert_setting", ())).fetchone()
        departments = await (
            await conn.execute(
                "select id, name, parent_id from department where is_active order by name", ()
            )
        ).fetchall()
    return AlertOptions(
        enabled=bool(setting["enabled"]) if setting else True,
        departments=[AlertDepartment(**row) for row in departments],
    )


@public.get("/{slug}/alerts", response_model=AlertOptions)
async def alert_options(slug: str) -> AlertOptions:
    """Whether visitors can sign up, and the departments they can choose from."""
    org = await _organization(slug)
    return await _alert_options(org["org_id"])


@public.post("/{slug}/alerts", response_model=AlertSignedUp, status_code=202)
async def sign_up(slug: str, body: AlertSignUp, request: Request) -> AlertSignedUp:
    """Ask for job alerts. The answer is the same whether or not the address is known."""
    org = await _organization(slug)
    if not site_address():
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "This site cannot email job alerts yet. Please check back later.",
        )
    async with public_tx(org["org_id"]) as conn:
        admitted = await (
            await conn.execute(
                "select admit_public_application(%s) as allowed",
                (f"alert:{org['org_id']}:{request.client.host if request.client else 'unknown'}",),
            )
        ).fetchone()
    if not admitted or not admitted["allowed"]:
        raise HTTPException(429, "Too many sign-ups. Please try again in a minute.")
    token = secrets.token_urlsafe(32)
    link = f"{site_address()}/careers/{slug}/alerts/confirm#{token}"
    wanted = [
        part
        for part in (
            body.keywords and f"mentioning {body.keywords.strip()}",
            body.place and f"in {body.place.strip()} or remote",
        )
        if part
    ]
    community = (
        "\n\nYou also asked to join our talent community: confirming keeps your name and "
        "address on file so our recruiters can tell you about roles that suit you. You can "
        "withdraw that at any time from the candidate portal."
        if body.join_community
        else ""
    )
    greeting = f" {body.name.strip()}" if body.name and body.name.strip() else ""
    try:
        async with public_tx(org["org_id"]) as conn:
            await conn.execute(
                "select job_alert_sign_up(%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (
                    org["org_id"],
                    body.email,
                    body.name,
                    body.department_id,
                    body.place,
                    body.keywords,
                    body.join_community,
                    token_hash(token),
                    f"Confirm your job alerts from {org['name']}",
                    (
                        f"Hello{greeting},\n\nSomeone, we hope you, asked to hear about new jobs"
                        f" at {org['name']}{' ' + ' and '.join(wanted) if wanted else ''}. To"
                        f" start, follow this link:\n\n{link}{community}\n\nIf you did not ask,"
                        " ignore this email and nothing will be sent. The request is forgotten"
                        " after a week."
                    ),
                ),
            )
    except psycopg.errors.InsufficientPrivilege:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, "Job alerts are not available here."
        ) from None
    return AlertSignedUp(
        message="Check your email: we have sent a link to confirm. Nothing is sent until you do."
    )


@public.post("/{slug}/alerts/confirm", response_model=AlertConfirmed)
async def confirm(slug: str, body: AlertToken) -> AlertConfirmed:
    org = await _organization(slug)
    async with public_tx(org["org_id"]) as conn:
        row = await (
            await conn.execute(
                "select job_alert_confirm(%s, %s) as ok", (org["org_id"], token_hash(body.token))
            )
        ).fetchone()
        view = await (
            await conn.execute(
                "select * from job_alert_view(%s, %s)", (org["org_id"], token_hash(body.token))
            )
        ).fetchone()
    if not row or not row["ok"]:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            "That link has expired or was already replaced. Please sign up again.",
        )
    return AlertConfirmed(confirmed=True, community=bool(view and view["in_community"]))


@public.post("/{slug}/alerts/manage", response_model=AlertView)
async def view_alert(slug: str, body: AlertToken) -> AlertView:
    """What an alert asks for, opened from a link in one of its emails."""
    org = await _organization(slug)
    async with public_tx(org["org_id"]) as conn:
        row = await (
            await conn.execute(
                "select * from job_alert_view(%s, %s)", (org["org_id"], token_hash(body.token))
            )
        ).fetchone()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "That alert has already been stopped.")
    return AlertView(**row)


@public.put("/{slug}/alerts/manage", response_model=AlertView)
async def change_alert(slug: str, body: AlertChange) -> AlertView:
    org = await _organization(slug)
    hashed = token_hash(body.token)
    async with public_tx(org["org_id"]) as conn:
        changed = await (
            await conn.execute(
                "select job_alert_change(%s, %s, %s, %s, %s) as ok",
                (org["org_id"], hashed, body.department_id, body.place, body.keywords),
            )
        ).fetchone()
        row = await (
            await conn.execute("select * from job_alert_view(%s, %s)", (org["org_id"], hashed))
        ).fetchone()
    if not changed or not changed["ok"] or row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "That alert has already been stopped.")
    return AlertView(**row)


@public.post("/{slug}/alerts/stop", status_code=status.HTTP_204_NO_CONTENT)
async def stop_alert(slug: str, body: AlertToken) -> Response:
    """Stop the alert and forget the address. Stopping twice is not an error."""
    org = await _organization(slug)
    async with public_tx(org["org_id"]) as conn:
        await conn.execute("select job_alert_stop(%s, %s)", (org["org_id"], token_hash(body.token)))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


SiteEvent = Literal["list_view", "job_view", "apply_start", "step_questions", "step_send"]


class CareersStep(BaseModel):
    event: SiteEvent
    job_id: uuid.UUID | None = None
    arrival: Arrival | None = None


@public.post("/{slug}/events", status_code=status.HTTP_204_NO_CONTENT)
async def count_step(slug: str, body: CareersStep, request: Request) -> Response:
    """One step of one visit, counted. The page sends each step once per visit.

    Applying is counted by the application itself, so it cannot be sent here.
    """
    org = await _organization(slug)
    async with public_tx(org["org_id"]) as conn:
        admitted = await (
            await conn.execute(
                "select admit_public_application(%s) as allowed",
                (f"step:{org['org_id']}:{request.client.host if request.client else 'unknown'}",),
            )
        ).fetchone()
    # Past the limit the count is simply not kept; the page needs no answer.
    if admitted and admitted["allowed"]:
        async with public_tx(org["org_id"]) as conn:
            await conn.execute(
                "select careers_count(%s, %s, %s, %s)",
                (
                    org["org_id"],
                    body.job_id if body.event != "list_view" else None,
                    source_of(body.arrival),
                    body.event,
                ),
            )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ---------------------------------------------------------------------------
# For the team
# ---------------------------------------------------------------------------


class JobAlertPerson(BaseModel):
    id: uuid.UUID
    email: str
    name: str | None
    department: str | None
    place: str | None
    keywords: str | None
    join_community: bool
    confirmed_at: dt.datetime | None
    last_sent_at: dt.datetime | None
    candidate_id: uuid.UUID | None


class JobAlertSettings(BaseModel):
    enabled: bool
    community_pool_id: uuid.UUID | None
    community_pool_name: str | None
    confirmed: int
    pending: int
    community: int
    # The most recent sign-ups, or those matching the search.
    people: list[JobAlertPerson]


class JobAlertSettingsChange(BaseModel):
    enabled: bool
    community_pool_id: uuid.UUID | None = None


async def _alert_settings(conn: Tx, q: str | None) -> JobAlertSettings:
    setting = await (
        await conn.execute(
            "select s.enabled, s.community_pool as community_pool_id,"
            "       p.name as community_pool_name"
            "  from job_alert_setting s left join talent_pool p on p.id = s.community_pool",
            (),
        )
    ).fetchone()
    counts = await (await conn.execute("select * from job_alert_counts()", ())).fetchone()
    pattern = f"%{q.strip()}%" if q and q.strip() else None
    people = await (
        await conn.execute(
            """
            select a.id, a.email::text as email, a.name, d.name as department, a.place,
                   a.keywords, a.join_community, a.confirmed_at, a.last_sent_at, a.candidate_id
              from job_alert a left join department d on d.id = a.department_id
             where %(p)s::text is null or a.email::text ilike %(p)s or a.name ilike %(p)s
             order by a.created_at desc
             limit 100
            """,
            {"p": pattern},
        )
    ).fetchall()
    assert counts is not None
    return JobAlertSettings(
        enabled=bool(setting["enabled"]) if setting else True,
        community_pool_id=setting["community_pool_id"] if setting else None,
        community_pool_name=setting["community_pool_name"] if setting else None,
        confirmed=counts["confirmed"],
        pending=counts["pending"],
        community=counts["community"],
        people=[JobAlertPerson(**row) for row in people],
    )


@router.get("/settings/job-alerts", response_model=JobAlertSettings)
async def job_alert_settings(conn: Tx, _: Admin, q: str | None = None) -> JobAlertSettings:
    return await _alert_settings(conn, q)


@router.put("/settings/job-alerts", response_model=JobAlertSettings)
async def change_job_alert_settings(
    body: JobAlertSettingsChange, conn: Tx, _: Admin
) -> JobAlertSettings:
    if body.community_pool_id is not None:
        pool = await (
            await conn.execute("select 1 from talent_pool where id = %s", (body.community_pool_id,))
        ).fetchone()
        if pool is None:
            raise HTTPException(422, "Choose one of your talent pools.")
    await conn.execute(
        """
        insert into job_alert_setting (org_id, enabled, community_pool, updated_by)
        values (current_org_id(), %s, %s, current_user_id())
        on conflict (org_id) do update
          set enabled = excluded.enabled, community_pool = excluded.community_pool,
              updated_by = excluded.updated_by, updated_at = now()
        """,
        (body.enabled, body.community_pool_id),
    )
    return await _alert_settings(conn, None)


@router.delete("/settings/job-alerts/people/{alert_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_job_alert(alert_id: uuid.UUID, conn: Tx, _: Admin) -> Response:
    """Someone asked to stop hearing from you: their alert and address go."""
    deleted = await (
        await conn.execute("delete from job_alert where id = %s returning id", (alert_id,))
    ).fetchone()
    if deleted is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such job alert.")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


class CareersFunnelStep(BaseModel):
    event: str
    label: str
    count: int


class CareersSourceRow(BaseModel):
    source: str
    label: str
    job_views: int
    apply_starts: int
    applications: int
    hires: int


class CareersJobRow(BaseModel):
    job_id: uuid.UUID
    title: str
    job_views: int
    apply_starts: int
    applications: int
    hires: int


class CareersDayRow(BaseModel):
    day: dt.date
    visits: int
    applications: int


class CareersAnalytics(BaseModel):
    since: dt.date
    funnel: list[CareersFunnelStep]
    sources: list[CareersSourceRow]
    jobs: list[CareersJobRow]
    days: list[CareersDayRow]
    alerts_confirmed: int
    alerts_community: int


FUNNEL = [
    ("list_view", "Saw the job list"),
    ("job_view", "Opened a job"),
    ("apply_start", "Started applying"),
    ("step_questions", "Reached the questions"),
    ("step_send", "Reached the last step"),
    ("submitted", "Applied"),
]

BOARD_NAMES = {
    "direct": "Direct or unknown",
    "indeed": "Indeed",
    "linkedin": "LinkedIn",
    "glassdoor": "Glassdoor",
    "google_jobs": "Google for Jobs",
}


@router.get("/careers-site/analytics", response_model=CareersAnalytics)
async def careers_analytics(conn: Tx, _: Manager, days: int = 30) -> CareersAnalytics:
    """How visitors moved through the careers site, and where those who applied came from."""
    days = max(7, min(days, 365))
    since = dt.date.today() - dt.timedelta(days=days - 1)
    funnel = {
        row["event"]: row["n"]
        for row in await (
            await conn.execute(
                "select event, sum(count)::int as n from careers_metric where day >= %s"
                " group by event",
                (since,),
            )
        ).fetchall()
    }
    # Hires among careers site applications, by where they came from. One with
    # no attribution row came straight to the site.
    hires_by = """
        select coalesce(att.site_source, 'direct') as source, a.job_id,
               count(*) filter (where a.status = 'hired')::int as hires
          from application a
          left join application_attribution att on att.application_id = a.id
          left join candidate_source cs on cs.id = a.source_id
         where a.applied_at >= %(since)s
           and (att.site_source is not null
                or (att.application_id is null and cs.name = 'Careers site'))
         group by 1, 2
    """
    sources = await (
        await conn.execute(
            f"""
            with counted as (
              select source,
                     sum(count) filter (where event = 'job_view')::int as job_views,
                     sum(count) filter (where event = 'apply_start')::int as apply_starts,
                     sum(count) filter (where event = 'submitted')::int as applications
                from careers_metric where day >= %(since)s group by source
            ), hired as (
              select source, sum(hires)::int as hires from ({hires_by}) h group by source
            )
            select c.source, l.label as link_label,
                   coalesce(c.job_views, 0) as job_views,
                   coalesce(c.apply_starts, 0) as apply_starts,
                   coalesce(c.applications, 0) as applications,
                   coalesce(h.hires, 0) as hires
              from counted c
              left join hired h on h.source = c.source
              left join tracking_link l on c.source = 'link:' || l.code
             order by 5 desc, 3 desc, 1
             limit 50
            """,
            {"since": since},
        )
    ).fetchall()
    jobs = await (
        await conn.execute(
            f"""
            with counted as (
              select job_id,
                     sum(count) filter (where event = 'job_view')::int as job_views,
                     sum(count) filter (where event = 'apply_start')::int as apply_starts,
                     sum(count) filter (where event = 'submitted')::int as applications
                from careers_metric where day >= %(since)s and job_id is not null
               group by job_id
            ), hired as (
              select job_id, sum(hires)::int as hires from ({hires_by}) h group by job_id
            )
            select j.id as job_id, j.title,
                   coalesce(c.job_views, 0) as job_views,
                   coalesce(c.apply_starts, 0) as apply_starts,
                   coalesce(c.applications, 0) as applications,
                   coalesce(h.hires, 0) as hires
              from counted c
              join job j on j.id = c.job_id
              left join hired h on h.job_id = c.job_id
             where can_view_job(j.id)
             order by 3 desc, 1
             limit 50
            """,
            {"since": since},
        )
    ).fetchall()
    daily = await (
        await conn.execute(
            """
            select d::date as day,
                   coalesce(sum(m.count)
                              filter (where m.event in ('list_view', 'job_view')), 0)::int
                     as visits,
                   coalesce(sum(m.count) filter (where m.event = 'submitted'), 0)::int
                     as applications
              from generate_series(%s::date, current_date, interval '1 day') d
              left join careers_metric m on m.day = d::date
             group by 1 order by 1
            """,
            (since,),
        )
    ).fetchall()
    counts = await (await conn.execute("select * from job_alert_counts()", ())).fetchone()

    def label(source: str, link_label: str | None) -> str:
        if link_label:
            return f"{link_label} (tracking link)"
        if source.startswith("link:"):
            return "A tracking link since removed"
        return BOARD_NAMES.get(source, source)

    return CareersAnalytics(
        since=since,
        funnel=[
            CareersFunnelStep(event=e, label=text, count=funnel.get(e, 0)) for e, text in FUNNEL
        ],
        sources=[
            CareersSourceRow(
                source=row["source"],
                label=label(row["source"], row["link_label"]),
                job_views=row["job_views"],
                apply_starts=row["apply_starts"],
                applications=row["applications"],
                hires=row["hires"],
            )
            for row in sources
        ],
        jobs=[CareersJobRow(**row) for row in jobs],
        days=[CareersDayRow(**row) for row in daily],
        alerts_confirmed=counts["confirmed"] if counts else 0,
        alerts_community=counts["community"] if counts else 0,
    )
