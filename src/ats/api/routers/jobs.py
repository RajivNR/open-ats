"""Creating, listing and publishing jobs.

Until now a job could only be created by the seed script, which meant the
careers site had exactly one role on it and no way to add a second.

Publishing is separate from opening on purpose. A requisition can be open and
being worked internally without appearing on the careers site, which is what a
confidential search is, and closing a role has to pull the posting down whether
or not anyone remembers.

Each job also says how it is doing (migration 0092): days open, hires against
openings, a date it should be filled by, and what needs someone's attention,
by the organization's own measure. Closing one is a single step that also
settles everyone still in its pipeline.
"""

from __future__ import annotations

import datetime as dt
import re
import uuid
from typing import Annotated, Any, Literal

import psycopg
from fastapi import APIRouter, Depends, HTTPException, status
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field, field_validator

from ats.api.deps import Caller, Session, Tx, require_role
from ats.core.auth import SessionContext
from ats.core.email_config import site_address

router = APIRouter(prefix="/jobs", tags=["jobs"])
settings_router = APIRouter(prefix="/settings/job-health", tags=["administration"])
Admin = Annotated[SessionContext, Depends(require_role("owner", "admin"))]

# Who may create or publish a requisition. Deliberately narrow: an interviewer
# with a login should not be able to put a role on the company's careers page.
Manager = Annotated[SessionContext, Depends(require_role("owner", "admin", "recruiter"))]

PayInterval = Literal["hour", "day", "week", "month", "year"]

SALARY_INVALID = {
    "code": "salary_invalid",
    "message": "A salary range needs a currency and an interval, and the "
    "maximum cannot be below the minimum.",
}


def _salary_violation(exc: psycopg.Error) -> bool:
    return "job_salary_range" in str(exc) or "job_salary_complete" in str(exc)


AttentionKind = Literal[
    "filled", "quiet", "stuck", "feedback_overdue", "past_target", "target_soon"
]


class Attention(BaseModel):
    """Something about a job that needs someone to look at it."""

    kind: AttentionKind
    label: str


class JobSummary(BaseModel):
    job_id: uuid.UUID
    reference: str
    title: str
    status: str
    department: str | None
    employment_type: str
    openings: int
    is_remote: bool
    is_confidential: bool
    is_published: bool
    active_applications: int
    opened_at: dt.datetime | None
    created_at: dt.datetime
    closed_at: dt.datetime | None = None
    target_filled_by: dt.date | None = None
    hires: int = 0
    # Since it opened, until it closed if it has.
    days_open: int | None = None
    last_applied_at: dt.datetime | None = None
    # Only while the job is open: a closed job needs no chasing.
    attention: list[Attention] = []


async def _require_manage(conn: Tx, job_id: uuid.UUID) -> None:
    row = await (
        await conn.execute("select can_manage_job(%s) as allowed", (job_id,))
    ).fetchone()
    if not row or not row["allowed"]:
        raise HTTPException(403, "You cannot manage this requisition.")


class JobLocation(BaseModel):
    """Where the work is or, for a remote job, a place its hires may live.

    The country is required because a posting without one is refused by Google
    for Jobs, and a place nobody can put in a country is not much of a place.
    """

    city: str | None = Field(default=None, max_length=100)
    region: str | None = Field(default=None, max_length=100)
    country_code: str = Field(pattern=r"^[A-Za-z]{2}$", description="ISO 3166-1 alpha-2.")

    @field_validator("city", "region")
    @classmethod
    def blank_is_none(cls, value: str | None) -> str | None:
        return (value.strip() or None) if value is not None else None

    @field_validator("country_code")
    @classmethod
    def upper_country(cls, value: str) -> str:
        return value.upper()


LOCATION_CONFLICT = {
    "code": "location_conflict",
    "message": "Another saved location already uses that name with different "
    "details. An administrator can rename or correct it.",
}


async def _set_locations(conn: Tx, job_id: uuid.UUID, locations: list[JobLocation]) -> None:
    try:
        await conn.execute(
            "select set_job_locations(%s, %s)",
            (job_id, Jsonb([place.model_dump() for place in locations])),
        )
    except psycopg.errors.UniqueViolation:
        raise HTTPException(status.HTTP_409_CONFLICT, detail=LOCATION_CONFLICT) from None


class JobOrigin(BaseModel):
    """The requisition a job was copied from, when the caller can see it."""

    job_id: uuid.UUID
    reference: str
    title: str


class TemplateOrigin(BaseModel):
    """The template a job was started from, for those who keep templates (0092)."""

    id: uuid.UUID
    name: str


class JobDetail(JobSummary):
    description_md: str | None
    requirements_md: str | None
    salary_min: float | None
    salary_max: float | None
    salary_currency: str | None
    salary_interval: str | None
    locations: list[JobLocation]
    stages: list[str]
    posting_body_md: str | None
    # Acting on the pipeline, as distinct from viewing it. Editing and publishing
    # the requisition additionally need a recruiter, administrator or owner role.
    can_manage: bool = False
    copied_from: JobOrigin | None = None
    from_template: TemplateOrigin | None = None
    closed_reason: str | None = None
    experience_min_years: int | None = None
    experience_max_years: int | None = None


class NewJob(BaseModel):
    reference: str = Field(min_length=1, max_length=50)
    title: str = Field(min_length=1, max_length=200)
    employment_type: str = "full_time"
    openings: int = Field(default=1, ge=1, le=999)
    is_remote: bool = False
    is_confidential: bool = False
    department_id: uuid.UUID | None = None
    # A department named on the form rather than chosen from it. Used only when
    # no `department_id` is given, and matched against the existing names
    # before anything is created, so the form cannot quietly make a second
    # "Engineering" (see `_department_named`).
    department_name: str | None = Field(default=None, min_length=1, max_length=200)
    pipeline_template_id: uuid.UUID | None = None
    description_md: str | None = None
    requirements_md: str | None = None
    salary_min: float | None = None
    salary_max: float | None = None
    salary_currency: str | None = Field(default=None, max_length=3)
    salary_interval: PayInterval | None = None
    locations: list[JobLocation] = Field(default_factory=list, max_length=20)
    target_filled_by: dt.date | None = None
    # Joins the hiring team as its hiring manager (0099).
    hiring_manager_id: uuid.UUID | None = None

    @field_validator("employment_type")
    @classmethod
    def known_employment_type(cls, value: str) -> str:
        allowed = {
            "full_time",
            "part_time",
            "contract",
            "temporary",
            "internship",
            "apprenticeship",
        }
        if value not in allowed:
            raise ValueError(f"employment_type must be one of {', '.join(sorted(allowed))}")
        return value


class JobPatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    status: str | None = None
    openings: int | None = Field(default=None, ge=1, le=999)
    is_remote: bool | None = None
    is_confidential: bool | None = None
    description_md: str | None = None
    requirements_md: str | None = None
    closed_reason: str | None = None
    # Pay can change after posting. The database still insists a range carries
    # a currency and an interval, checked against the row as it ends up.
    salary_min: float | None = Field(default=None, ge=0)
    salary_max: float | None = Field(default=None, ge=0)
    salary_currency: str | None = Field(default=None, pattern=r"^[A-Za-z]{3}$")
    salary_interval: PayInterval | None = None
    # The complete list, replacing what was there. Omit it to leave places alone.
    locations: list[JobLocation] | None = Field(default=None, max_length=20)
    # Null clears it.
    target_filled_by: dt.date | None = None
    # Years of experience asked for, as Indian job boards show them (0122).
    experience_min_years: int | None = Field(default=None, ge=0, le=50)
    experience_max_years: int | None = Field(default=None, ge=0, le=50)


class PublishRequest(BaseModel):
    """What the public sees, which is not always the internal description."""

    title: str | None = None
    body_md: str = Field(min_length=1)
    locale: str = "en"


SUMMARY_SQL = """
    with permitted_jobs as materialized (select * from job),
    health as materialized (select * from job_health_setting(current_org_id())),
    nonterminal_stages as materialized (select id from job_stage where not is_terminal),
    applications as materialized (
        select a.id, a.job_id, a.status, a.applied_at, a.is_prospect
          from application a join permitted_jobs j on j.id = a.job_id
    ), application_totals as (
        select job_id, count(*) filter (where status = 'active')::int as active,
               count(*) filter (where status = 'hired')::int as hires,
               max(applied_at) filter (where not is_prospect) as last_applied_at
          from applications group by job_id
    ), stuck_totals as (
        select a.job_id, count(*)::int as stuck
          from applications a
          join application_stage_entry e on e.application_id = a.id and e.exited_at is null
          join nonterminal_stages s on s.id = e.job_stage_id
          cross join health hs
         where a.status = 'active'
           and e.entered_at < now() - make_interval(days => hs.stuck_days)
         group by a.job_id
    ), feedback_totals as (
        select a.job_id, count(*)::int as feedback_overdue
          from applications a
          join interview i on i.application_id = a.id
          join interview_participant ip on ip.interview_id = i.id and ip.role = 'interviewer'
          cross join health hs
         where a.status in ('active', 'on_hold')
           and i.status in ('scheduled', 'rescheduled', 'completed')
           and coalesce(i.scheduled_end, i.scheduled_start)
               < now() - make_interval(days => hs.feedback_days)
           and not exists (
               select 1 from scorecard sc
                where sc.interview_id = i.id and sc.submitted_by = ip.user_id
                  and sc.submitted_at is not null)
         group by a.job_id
    ), published as (
        select distinct job_id from job_posting where status = 'published'
    )
    select j.id as job_id, j.reference, j.title, j.status::text as status,
           d.name as department, j.employment_type::text as employment_type,
           j.openings, j.is_remote, j.is_confidential, j.opened_at, j.created_at,
           j.closed_at, j.target_filled_by,
           (now() at time zone coalesce(o.primary_timezone, 'UTC'))::date as org_today,
           p.job_id is not null as is_published,
           coalesce(t.active, 0) as active_applications,
           coalesce(t.hires, 0) as hires, t.last_applied_at,
           coalesce(st.stuck, 0) as stuck,
           coalesce(f.feedback_overdue, 0) as feedback_overdue,
           hs.quiet_days, hs.stuck_days, hs.feedback_days
      from permitted_jobs j
      left join organization o on o.id = j.org_id
      left join department d on d.id = j.department_id
      left join application_totals t on t.job_id = j.id
      left join stuck_totals st on st.job_id = j.id
      left join feedback_totals f on f.job_id = j.id
      left join published p on p.job_id = j.id
      cross join health hs
"""

# How soon before the fill-by date a job is flagged.
TARGET_SOON_DAYS = 7


def _plural(n: int, one: str, many: str | None = None) -> str:
    return f"{n} {one if n == 1 else (many or one + 's')}"


def _health(row: dict[str, Any]) -> dict[str, Any]:
    """The summary's own fields, the internal counts turned into what needs attention."""
    row = dict(row)
    stuck = row.pop("stuck")
    feedback = row.pop("feedback_overdue")
    quiet_days = row.pop("quiet_days")
    stuck_days = row.pop("stuck_days")
    feedback_days = row.pop("feedback_days")
    now = dt.datetime.now(dt.UTC)
    today: dt.date = row.pop("org_today")
    opened = row["opened_at"]
    if opened:
        row["days_open"] = max(0, ((row["closed_at"] or now) - opened).days)
    attention: list[Attention] = []
    if row["status"] == "open":
        quiet_since = now - dt.timedelta(days=quiet_days)
        last = row["last_applied_at"]
        filled = row["hires"] >= row["openings"]
        if filled:
            # Still open, so still taking applications: closing it is the next step.
            attention.append(Attention(kind="filled", label="Every opening is filled"))
        elif opened and opened < quiet_since and (last is None or last < quiet_since):
            attention.append(Attention(
                kind="quiet", label=f"No new applicants in {_plural(quiet_days, 'day')}"))
        if stuck:
            attention.append(Attention(
                kind="stuck",
                label=f"{_plural(stuck, 'person', 'people')} in one stage over "
                f"{_plural(stuck_days, 'day')}"))
        if feedback:
            attention.append(Attention(
                kind="feedback_overdue",
                label=f"{_plural(feedback, 'scorecard')} overdue by over "
                f"{_plural(feedback_days, 'day')}"))
        target = row["target_filled_by"]
        to_hire = row["openings"] - row["hires"]
        if target and to_hire > 0:
            left = (target - today).days
            if left < 0:
                attention.append(Attention(
                    kind="past_target",
                    label=f"Past its fill-by date with {_plural(to_hire, 'hire')} to make"))
            elif left <= TARGET_SOON_DAYS:
                attention.append(Attention(
                    kind="target_soon",
                    label=f"Fill-by date in {_plural(left, 'day')}, "
                    f"{_plural(to_hire, 'hire')} to make"))
    row["attention"] = attention
    return row


@router.get("", response_model=list[JobSummary])
async def list_jobs(conn: Tx, caller: Caller, status_filter: str | None = None) -> list[JobSummary]:
    """Every requisition this organization has, newest first."""
    rows = await (
        await conn.execute(
            SUMMARY_SQL
            + """
             where (%s::text is null or j.status::text = %s::text)
             order by j.created_at desc
            """,
            (status_filter, status_filter),
        )
    ).fetchall()
    return [JobSummary(**_health(row)) for row in rows]


@router.post("", response_model=JobDetail, status_code=status.HTTP_201_CREATED)
async def create_job(body: NewJob, conn: Tx, caller: Caller, manager: Manager) -> JobDetail:
    """Create a requisition. Its stages come with it, from migration 0018."""
    if body.hiring_manager_id is not None:
        member = await (
            await conn.execute(
                "select 1 from membership m join app_user u on u.id = m.user_id"
                " where m.org_id = %s and m.user_id = %s and m.is_active and not u.is_service",
                (caller.org_id, body.hiring_manager_id),
            )
        ).fetchone()
        if member is None:
            raise HTTPException(
                422, "Only an active member of this workspace can be the hiring manager."
            )
    department_id = body.department_id
    if department_id is None and body.department_name:
        department_id = await _department_named(conn, caller.org_id, body.department_name)
    try:
        created = await (
            await conn.execute(
                """
                insert into job (org_id, reference, title, employment_type, openings,
                                 is_remote, is_confidential, department_id,
                                 pipeline_template_id, description_md, requirements_md,
                                 salary_min, salary_max, salary_currency, salary_interval,
                                 target_filled_by, hiring_manager_id, status, created_by)
                values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'draft',%s)
                returning id
                """,
                (
                    caller.org_id,
                    body.reference.strip(),
                    body.title.strip(),
                    body.employment_type,
                    body.openings,
                    body.is_remote,
                    body.is_confidential,
                    department_id,
                    body.pipeline_template_id,
                    body.description_md,
                    body.requirements_md,
                    body.salary_min,
                    body.salary_max,
                    (body.salary_currency or "").upper()[:3] or None,
                    body.salary_interval,
                    body.target_filled_by,
                    body.hiring_manager_id,
                    caller.user_id,
                ),
            )
        ).fetchone()
    except psycopg.Error as exc:
        raise _creation_refused(exc, body.reference) from None

    assert created is not None
    job_id = uuid.UUID(str(created["id"]))
    if body.locations:
        await _set_locations(conn, job_id, body.locations)
    return await _detail(conn, job_id)


async def _department_named(conn: Tx, org_id: uuid.UUID, name: str) -> uuid.UUID:
    """The department with this name, created if the organization has none.

    A new organization starts with nine departments (0147), but no list of nine
    covers everyone: an agency hires for Clinical, a retailer for Warehouse.
    Making someone leave a half-filled requisition, find Settings → Reference
    data, add the department and come back is how a job ends up filed under
    nothing instead -- and a job under nothing is missing from the hiring plan,
    the careers filter and every department-scoped alert and access role.

    So the name is taken here, in the same transaction as the job: if the
    requisition is refused, the department is not created either.

    Two things it deliberately does not do. It does not create a second
    department whose name differs only in case -- "engineering" beside
    "Engineering" is a reporting split nobody asked for, and the unique
    constraint on (org_id, name) would not catch it. And it does not revive a
    retired department silently: it returns the existing row, whatever its
    state, so a name an administrator switched off does not come back through a
    side door. The caller sees the department it asked for either way.

    Whoever may create a requisition may do this: they can already file a job
    under any department in the workspace, and naming one is the same decision.
    """
    name = name.strip()
    if not name:
        raise HTTPException(422, "A department needs a name.")
    existing = await (
        await conn.execute(
            "select id from department where lower(name) = lower(%s) limit 1", (name,)
        )
    ).fetchone()
    if existing is not None:
        return uuid.UUID(str(existing["id"]))
    try:
        made = await (
            await conn.execute(
                "insert into department (org_id, name) values (%s, %s) returning id",
                (org_id, name),
            )
        ).fetchone()
    except psycopg.errors.UniqueViolation:
        # Two requisitions naming the same new department at once: the other
        # one won, and its row is the answer to this one as well.
        raise HTTPException(409, "That department was just added. Try again.") from None
    assert made is not None
    return uuid.UUID(str(made["id"]))


def _creation_refused(exc: psycopg.Error, reference: str) -> HTTPException:
    """What to tell someone whose new requisition the database turned down."""
    if isinstance(exc, psycopg.errors.UniqueViolation):
        return HTTPException(
            status.HTTP_409_CONFLICT,
            detail={
                "code": "reference_taken",
                "message": f"A requisition already uses the reference {reference!r}.",
            },
        )
    # The pipeline trigger refuses rather than create an unusable job.
    if "would have no stages" in str(exc):
        return HTTPException(
            status.HTTP_409_CONFLICT,
            detail={
                "code": "no_pipeline",
                "message": "This organization has no default pipeline, so a job "
                "created now would have no stages to move anyone through.",
            },
        )
    if _salary_violation(exc):
        return HTTPException(422, detail=SALARY_INVALID)
    raise exc


async def _detail(conn: Tx, job_id: uuid.UUID) -> JobDetail:
    row = await (
        await conn.execute(
            SUMMARY_SQL
            + """
             where j.id = %s
            """,
            (job_id,),
        )
    ).fetchone()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such requisition.")

    extra = await (
        await conn.execute(
            """
            select description_md, requirements_md, salary_min, salary_max,
                   salary_currency, salary_interval::text as salary_interval,
                   experience_min_years, experience_max_years,
                   can_manage_job(id) as can_manage, closed_reason
              from job where id = %s
            """,
            (job_id,),
        )
    ).fetchone()
    stages = await (
        await conn.execute(
            "select name from job_stage where job_id = %s order by position", (job_id,)
        )
    ).fetchall()
    # A place with no country predates this form and cannot be expressed in it.
    locations = await (
        await conn.execute(
            """
            select l.city, l.region, l.country_code
              from job_location jl join location l on l.id = jl.location_id
             where jl.job_id = %s and l.country_code is not null
             order by l.name
            """,
            (job_id,),
        )
    ).fetchall()
    posting = await (
        await conn.execute(
            "select body_md from job_posting where job_id = %s order by published_at desc"
            " nulls last limit 1",
            (job_id,),
        )
    ).fetchone()
    # The original's own policy decides whether the caller sees where it came from.
    origin = await (
        await conn.execute(
            "select o.id as job_id, o.reference, o.title"
            "  from job j join job o on o.id = j.copied_from_job_id where j.id = %s",
            (job_id,),
        )
    ).fetchone()
    # Templates are seen only by those who keep them; for anyone else this is nothing.
    template = await (
        await conn.execute(
            "select t.id, t.name from job j join job_template t on t.id = j.template_id"
            " where j.id = %s",
            (job_id,),
        )
    ).fetchone()

    assert extra is not None
    return JobDetail(
        **_health(row),
        **extra,
        locations=[JobLocation(**place) for place in locations],
        stages=[str(s["name"]) for s in stages],
        posting_body_md=str(posting["body_md"]) if posting else None,
        copied_from=JobOrigin(**origin) if origin else None,
        from_template=TemplateOrigin(**template) if template else None,
    )


@router.get("/{job_id}", response_model=JobDetail)
async def job_detail(job_id: uuid.UUID, conn: Tx, caller: Caller) -> JobDetail:
    return await _detail(conn, job_id)


@router.patch("/{job_id}", response_model=JobDetail)
async def amend_job(
    job_id: uuid.UUID, body: JobPatch, conn: Tx, caller: Caller, manager: Manager
) -> JobDetail:
    """Edit a requisition, including opening and closing it."""
    await _require_manage(conn, job_id)
    supplied: dict[str, Any] = body.model_dump(exclude_unset=True)
    # Places live in their own table, and an explicit null means leave them be.
    supplied.pop("locations", None)
    if body.locations is not None:
        await _set_locations(conn, job_id, body.locations)
    if supplied.get("is_remote", False) is None:
        del supplied["is_remote"]
    if not supplied:
        return await _detail(conn, job_id)

    if "status" in supplied:
        allowed = {"draft", "pending_approval", "open", "on_hold", "filled", "closed", "cancelled"}
        if supplied["status"] not in allowed:
            raise HTTPException(
                422,
                f"status must be one of {', '.join(sorted(allowed))}.",
            )
    if supplied.get("salary_currency"):
        supplied["salary_currency"] = supplied["salary_currency"].upper()

    assignments = ", ".join(f"{name} = %s" for name in supplied)
    params: list[Any] = [*supplied.values()]

    # Opening stamps the date; closing stamps it and, below, pulls the posting.
    if supplied.get("status") == "open":
        assignments += ", opened_at = coalesce(opened_at, now()), closed_at = null"
    elif supplied.get("status") in {"closed", "filled", "cancelled"}:
        assignments += ", closed_at = now()"

    params.append(job_id)
    try:
        updated = await (
            await conn.execute(
                f"update job set {assignments} where id = %s returning id",  # noqa: S608
                params,
            )
        ).fetchone()
    except psycopg.errors.CheckViolation as exc:
        if _salary_violation(exc):
            raise HTTPException(422, detail=SALARY_INVALID) from None
        if "job_experience_range" in str(exc):
            raise HTTPException(
                422, "The fewest years of experience cannot be more than the most."
            ) from None
        raise
    except psycopg.errors.RestrictViolation as exc:
        # Approval rules from migration 0052: opening needs approval, and a job
        # under review keeps its status and terms until the request is withdrawn.
        raise HTTPException(
            status.HTTP_409_CONFLICT, str(exc).splitlines()[0].rstrip(".") + "."
        ) from None
    if updated is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such requisition.")

    # A closed role must not stay on the careers page. The database does that
    # now (0142), for this route and for every other way a job can close.
    return await _detail(conn, job_id)


@router.post("/{job_id}/publish", response_model=JobDetail)
async def publish(
    job_id: uuid.UUID, body: PublishRequest, conn: Tx, caller: Caller, manager: Manager
) -> JobDetail:
    """Put the role on the careers site."""
    await _require_manage(conn, job_id)
    job = await (
        await conn.execute(
            "select title, status::text as status, is_confidential from job where id = %s",
            (job_id,),
        )
    ).fetchone()
    if job is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such requisition.")

    if job["status"] != "open":
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail={
                "code": "not_open",
                "message": "Only an open requisition can be published. Open it first.",
            },
        )
    if job["is_confidential"]:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail={
                "code": "confidential",
                "message": "A confidential search is one nobody outside should know "
                "exists, so it cannot go on the careers site.",
            },
        )

    channel = await (
        await conn.execute(
            "select id from posting_channel where org_id = %s and kind = 'careers_site'"
            " and is_active limit 1",
            (caller.org_id,),
        )
    ).fetchone()
    if channel is None:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail={
                "code": "no_channel",
                "message": "This organization has no careers site channel configured.",
            },
        )

    await conn.execute(
        """
        insert into job_posting (org_id, job_id, channel_id, locale, title, body_md,
                                 status, published_at)
        values (%s,%s,%s,%s,%s,%s,'published', now())
        on conflict (job_id, channel_id, locale)
        do update set title = excluded.title, body_md = excluded.body_md,
                      status = 'published', published_at = now(),
                      unpublished_at = null
        """,
        (
            caller.org_id,
            job_id,
            channel["id"],
            body.locale,
            (body.title or str(job["title"])).strip(),
            body.body_md,
        ),
    )
    return await _detail(conn, job_id)


@router.post("/{job_id}/unpublish", response_model=JobDetail)
async def unpublish(job_id: uuid.UUID, conn: Tx, caller: Caller, manager: Manager) -> JobDetail:
    """Take it off the careers site, leaving the requisition open."""
    await _require_manage(conn, job_id)
    await conn.execute(
        "update job_posting set status = 'unpublished', unpublished_at = now()"
        " where job_id = %s and status = 'published'",
        (job_id,),
    )
    return await _detail(conn, job_id)


# ---------------------------------------------------------------------------
# Starting a requisition from another one
# ---------------------------------------------------------------------------


class JobCopy(BaseModel):
    reference: str = Field(min_length=1, max_length=50)
    # Omitted, the copy keeps the original's title.
    title: str | None = Field(default=None, min_length=1, max_length=200)


@router.post("/{job_id}/duplicate", response_model=JobDetail, status_code=status.HTTP_201_CREATED)
async def duplicate_job(
    job_id: uuid.UUID, body: JobCopy, conn: Tx, caller: Caller, manager: Manager
) -> JobDetail:
    """Start a new requisition from one the caller can see (migration 0074).

    The copy takes the pipeline, each stage's scorecards and interview kits, the
    application questions still asked, the places, the hiring team and the
    posting's wording. It takes no applications, notes, referrals, approvals or
    automation rules: it is a draft, published nowhere, and approved on its own
    when the organization requires approval.
    """
    title = body.title.strip() if body.title else None
    try:
        created = await (
            await conn.execute(
                """
                insert into job (org_id, reference, title, employment_type, openings,
                                 is_remote, is_confidential, department_id, hiring_manager_id,
                                 pipeline_template_id, description_md, requirements_md,
                                 salary_min, salary_max, salary_currency, salary_interval,
                                 status, created_by, copied_from_job_id)
                select j.org_id, %s, coalesce(%s, j.title), j.employment_type, j.openings,
                       j.is_remote, j.is_confidential, j.department_id,
                       -- A hiring manager who has since left is not carried over.
                       (select m.user_id from membership m
                         where m.org_id = j.org_id and m.user_id = j.hiring_manager_id
                           and m.is_active),
                       j.pipeline_template_id, j.description_md, j.requirements_md,
                       j.salary_min, j.salary_max, j.salary_currency, j.salary_interval,
                       'draft', %s, j.id
                  from job j where j.id = %s
                returning id
                """,
                (body.reference.strip(), title, caller.user_id, job_id),
            )
        ).fetchone()
    except psycopg.Error as exc:
        raise _creation_refused(exc, body.reference) from None
    if created is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such requisition.")
    copy = created["id"]
    pair = {"source": job_id, "copy": copy, "user": caller.user_id, "title": title}

    # The insert gave the copy its template's stages, but the original's own
    # may have been edited since (0083), and the copy is meant to work the same
    # way. Nobody has been in the new job's stages yet, so they are replaced.
    await conn.execute("delete from job_stage where job_id = %(copy)s", pair)
    await conn.execute(
        """
        insert into job_stage (org_id, job_id, name, kind, position, is_terminal)
        select org_id, %(copy)s, name, kind, position, is_terminal
          from job_stage where job_id = %(source)s
        """,
        pair,
    )

    # Both jobs now have the same stages, so a stage pairs with the one at the
    # same place in the pipeline doing the same kind of work.
    stage_pairs = """
        with pairs as (
          select s.id as source_stage, d.id as copy_stage
            from job_stage s
            join job_stage d on d.job_id = %(copy)s and d.position = s.position
                            and d.kind = s.kind
           where s.job_id = %(source)s
        )
    """
    await conn.execute(
        stage_pairs
        + """
        insert into job_stage_scorecard (org_id, job_stage_id, template_id)
        select sc.org_id, p.copy_stage, sc.template_id
          from job_stage_scorecard sc
          join pairs p on p.source_stage = sc.job_stage_id
          join scorecard_template t on t.id = sc.template_id and t.is_active
        on conflict do nothing
        """,
        pair,
    )
    await conn.execute(
        stage_pairs
        + """
        insert into job_stage_question_set (org_id, job_stage_id, set_id)
        select q.org_id, p.copy_stage, q.set_id
          from job_stage_question_set q
          join pairs p on p.source_stage = q.job_stage_id
          join interview_question_set k on k.id = q.set_id and k.is_active
        on conflict do nothing
        """,
        pair,
    )
    # Retired questions stay with the applicants who answered them.
    await conn.execute(
        """
        insert into job_question (org_id, job_id, position, prompt, help_text, kind, options,
                                  is_required, accepted_answers, minimum_number, created_by,
                                  library_question_id)
        select org_id, %(copy)s, row_number() over (order by position, created_at) - 1,
               prompt, help_text, kind, options, is_required, accepted_answers,
               minimum_number, %(user)s, library_question_id
          from job_question
         where job_id = %(source)s and retired_at is null
        """,
        pair,
    )
    await conn.execute(
        "insert into job_location (org_id, job_id, location_id)"
        " select org_id, %(copy)s, location_id from job_location where job_id = %(source)s",
        pair,
    )
    # Approvers join a job's team when it is submitted to them (0052), so the
    # original's approvers join the copy only if it goes to them too.
    await conn.execute(
        """
        insert into job_team_member (org_id, job_id, user_id, role)
        select t.org_id, %(copy)s, t.user_id, t.role
          from job_team_member t
          join membership m on m.org_id = t.org_id and m.user_id = t.user_id and m.is_active
         where t.job_id = %(source)s and t.role <> 'approver' and not t.via_scope
        on conflict do nothing
        """,
        pair,
    )
    # The wording comes across as a draft; publishing it is a separate decision.
    await conn.execute(
        """
        insert into job_posting (org_id, job_id, channel_id, locale, title, body_md, status)
        select org_id, %(copy)s, channel_id, locale, coalesce(%(title)s, title), body_md, 'draft'
          from job_posting
         where job_id = %(source)s
        """,
        pair,
    )
    return await _detail(conn, copy)


# ---------------------------------------------------------------------------
# Hiring team: who, besides administrators, sees and works this job (0084)
# ---------------------------------------------------------------------------

# Approvers join and leave through the approval chain, not here.
TeamRole = Literal[
    "hiring_manager", "recruiter", "coordinator", "interviewer", "observer", "sourcer"
]


class TeamMember(BaseModel):
    user_id: uuid.UUID
    full_name: str | None
    email: str
    account_role: str | None
    roles: list[str]
    # Of those, the ones that come from a custom role's department or location
    # scope (0132): they follow the role, not this page.
    scope_roles: list[str] = []
    is_creator: bool
    is_active: bool


class HiringTeam(BaseModel):
    members: list[TeamMember]
    can_edit: bool


class TeamAddition(BaseModel):
    user_id: uuid.UUID
    role: TeamRole


async def _team(conn: Tx, job_id: uuid.UUID) -> HiringTeam:
    visible = await (
        await conn.execute(
            "select can_view_job(%s) as seen, can_manage_job(%s) as managed", (job_id, job_id)
        )
    ).fetchone()
    if not visible or not visible["seen"]:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such requisition.")
    rows = await (
        await conn.execute(
            """
            with people as (
              select t.user_id, array_agg(t.role::text order by t.role) as roles,
                     coalesce(array_agg(t.role::text order by t.role)
                              filter (where t.via_scope), '{}') as scope_roles
                from job_team_member t where t.job_id = %(job)s group by t.user_id
              union all
              -- Whoever created the job always sees it, team or not.
              select j.created_by, '{}'::text[], '{}'::text[] from job j
               where j.id = %(job)s and j.created_by is not null
                 and not exists (select 1 from job_team_member t
                                  where t.job_id = j.id and t.user_id = j.created_by)
            )
            select u.id as user_id, u.full_name, u.email, m.role::text as account_role,
                   p.roles, p.scope_roles, coalesce(j.created_by = u.id, false) as is_creator,
                   coalesce(m.is_active, false) as is_active
              from people p
              join app_user u on u.id = p.user_id
              join job j on j.id = %(job)s
              left join membership m on m.org_id = j.org_id and m.user_id = u.id
             order by j.created_by = u.id desc, u.full_name
            """,
            {"job": job_id},
        )
    ).fetchall()
    return HiringTeam(members=[TeamMember(**row) for row in rows], can_edit=visible["managed"])


@router.get("/{job_id}/team", response_model=HiringTeam)
async def hiring_team(job_id: uuid.UUID, conn: Tx, caller: Caller) -> HiringTeam:
    return await _team(conn, job_id)


@router.post("/{job_id}/team", response_model=HiringTeam)
async def add_to_team(
    job_id: uuid.UUID, body: TeamAddition, conn: Tx, caller: Caller
) -> HiringTeam:
    await _require_manage(conn, job_id)
    member = await (
        await conn.execute(
            "select 1 from membership m join app_user u on u.id = m.user_id"
            " where m.org_id = %s and m.user_id = %s and m.is_active and not u.is_service",
            (caller.org_id, body.user_id),
        )
    ).fetchone()
    if member is None:
        raise HTTPException(
            422, "Only an active member of this workspace can join its hiring team."
        )
    await conn.execute(
        "insert into job_team_member (org_id, job_id, user_id, role)"
        " select org_id, id, %s, %s from job where id = %s"
        # Added by hand, it stays even if a scope that also granted it goes.
        " on conflict (job_id, user_id, role) do update set via_scope = false",
        (body.user_id, body.role, job_id),
    )
    return await _team(conn, job_id)


@router.delete("/{job_id}/team/{user_id}", response_model=HiringTeam)
async def remove_from_team(
    job_id: uuid.UUID, user_id: uuid.UUID, role: TeamRole, conn: Tx, caller: Caller
) -> HiringTeam:
    await _require_manage(conn, job_id)
    scoped = await (
        await conn.execute(
            "select 1 from job_team_member where job_id = %s and user_id = %s and role = %s"
            " and via_scope",
            (job_id, user_id, role),
        )
    ).fetchone()
    if scoped:
        raise HTTPException(
            409,
            "This place comes from the person's role, which covers this job's department or"
            " location. Change the role under Settings → Roles instead.",
        )
    await conn.execute(
        "delete from job_team_member where job_id = %s and user_id = %s and role = %s",
        (job_id, user_id, role),
    )
    return await _team(conn, job_id)


# ---------------------------------------------------------------------------
# What the create form needs to offer
# ---------------------------------------------------------------------------


class Options(BaseModel):
    departments: list[dict[str, Any]]
    pipeline_templates: list[dict[str, Any]]
    employment_types: list[str]
    has_careers_channel: bool
    # Starting values, so the form opens filled in rather than with examples to copy:
    # the reference after the newest job's, and the currency jobs here last stated pay in.
    suggested_reference: str | None = None
    default_currency: str | None = None


def next_reference(reference: str, taken: set[str]) -> str:
    """The first reference after this one that no job uses: ENG-009 gives ENG-010,
    and one without a number gets one, so SALES gives SALES-2. Matches the web
    app's nextReference, which names a duplicated job."""
    used = {ref.lower() for ref in taken}
    match = re.fullmatch(r"(.*?)(\d+)", reference)
    stem, digits = (match.group(1), match.group(2)) if match else (reference, "")
    for n in range(int(digits) + 1 if digits else 2, 100_000):
        candidate = f"{stem}{n:0{len(digits)}d}" if digits else f"{reference}-{n}"
        if candidate.lower() not in used:
            return candidate
    return f"{reference}-copy"


FIRST_REFERENCE = "JOB-001"

reference = APIRouter(tags=["jobs"])


@reference.get("/job-options", response_model=Options)
async def job_options(conn: Tx, caller: Caller, session: Session) -> Options:
    departments = await (
        # parent_id as well: departments are a tree, and the form indents them
        # so "Platform" is visibly inside "Engineering" rather than beside it.
        await conn.execute(
            "select id, name, parent_id from department where is_active order by name", ()
        )
    ).fetchall()
    templates = await (
        await conn.execute(
            "select id, name, is_default from pipeline_template where is_active order by name",
            (),
        )
    ).fetchall()
    channel = await (
        await conn.execute(
            "select 1 from posting_channel where kind = 'careers_site' and is_active limit 1",
            (),
        )
    ).fetchone()
    jobs = await (
        await conn.execute(
            "select reference, salary_currency from job order by created_at desc, reference desc",
            (),
        )
    ).fetchall()
    references = {row["reference"] for row in jobs}
    currencies = (row["salary_currency"] for row in jobs if row["salary_currency"])
    return Options(
        # The first job starts a sequence of its own rather than an empty box.
        suggested_reference=next_reference(jobs[0]["reference"], references)
        if jobs
        else FIRST_REFERENCE,
        default_currency=next(currencies, None),
        departments=[dict(row) for row in departments],
        pipeline_templates=[dict(row) for row in templates],
        employment_types=[
            "full_time",
            "part_time",
            "contract",
            "temporary",
            "internship",
            "apprenticeship",
        ],
        has_careers_channel=channel is not None,
    )


# ---------------------------------------------------------------------------
# How a job is doing (0092)
# ---------------------------------------------------------------------------


class FunnelStage(BaseModel):
    stage_name: str
    # In this stage now, still in the running.
    now: int
    # Everyone who ever reached it, wherever they are now.
    reached: int


class HealthThresholds(BaseModel):
    quiet_days: int = Field(default=14, ge=1, le=365)
    stuck_days: int = Field(default=14, ge=1, le=365)
    feedback_days: int = Field(default=2, ge=1, le=60)


class JobHealth(BaseModel):
    days_open: int | None
    # Opening to closing, for a job closed as filled.
    time_to_fill_days: int | None
    hires: int
    openings: int
    target_filled_by: dt.date | None
    attention: list[Attention]
    funnel: list[FunnelStage]
    applied_last_30_days: int
    rejected: int
    withdrawn: int
    thresholds: HealthThresholds


@router.get("/{job_id}/health", response_model=JobHealth)
async def job_health(job_id: uuid.UUID, conn: Tx, caller: Caller) -> JobHealth:
    """The job's pipeline as a funnel, with what needs attention."""
    summary = await (
        await conn.execute(SUMMARY_SQL + " where j.id = %s", (job_id,))
    ).fetchone()
    if summary is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such requisition.")
    thresholds = HealthThresholds(
        quiet_days=summary["quiet_days"],
        stuck_days=summary["stuck_days"],
        feedback_days=summary["feedback_days"],
    )
    row = _health(summary)
    funnel = await (
        await conn.execute(
            """
            select s.name as stage_name,
                   (select count(*) from application a
                     where a.current_stage_id = s.id and a.status = 'active')::int as now,
                   (select count(distinct e.application_id) from application_stage_entry e
                     where e.job_stage_id = s.id)::int as reached
              from job_stage s where s.job_id = %s order by s.position
            """,
            (job_id,),
        )
    ).fetchall()
    counts = await (
        await conn.execute(
            """
            select count(*) filter (where applied_at > now() - interval '30 days'
                                      and not is_prospect)::int as applied_last_30_days,
                   count(*) filter (where status = 'rejected')::int as rejected,
                   count(*) filter (where status = 'withdrawn')::int as withdrawn
              from application where job_id = %s
            """,
            (job_id,),
        )
    ).fetchone()
    assert counts is not None
    filled = row["status"] == "filled" and row["opened_at"] and row["closed_at"]
    return JobHealth(
        days_open=row.get("days_open"),
        time_to_fill_days=(row["closed_at"] - row["opened_at"]).days if filled else None,
        hires=row["hires"],
        openings=row["openings"],
        target_filled_by=row["target_filled_by"],
        attention=row["attention"],
        funnel=[FunnelStage(**stage) for stage in funnel],
        thresholds=thresholds,
        **counts,
    )


@settings_router.get("", response_model=HealthThresholds)
async def health_setting(conn: Tx, caller: Caller) -> HealthThresholds:
    row = await (
        await conn.execute("select * from job_health_setting(current_org_id())")
    ).fetchone()
    return HealthThresholds(**row) if row else HealthThresholds()


@settings_router.put("", response_model=HealthThresholds)
async def save_health_setting(
    body: HealthThresholds, conn: Tx, caller: Caller, admin: Admin
) -> HealthThresholds:
    """What counts as a job needing attention, for every job in the organization."""
    await conn.execute(
        """insert into job_health_setting
              (org_id, quiet_days, stuck_days, feedback_days, updated_by)
           values (%s,%s,%s,%s,%s)
           on conflict (org_id) do update set
             quiet_days = excluded.quiet_days, stuck_days = excluded.stuck_days,
             feedback_days = excluded.feedback_days, updated_by = excluded.updated_by,
             updated_at = now()""",
        (caller.org_id, body.quiet_days, body.stuck_days, body.feedback_days, caller.user_id),
    )
    return await health_setting(conn, caller)


# ---------------------------------------------------------------------------
# Closing a job, and everyone still in it (0092)
# ---------------------------------------------------------------------------

CloseOutcome = Literal["filled", "cancelled", "closed", "on_hold"]
OUTCOME_WORDS = {
    "filled": "filled",
    "cancelled": "cancelled",
    "closed": "closed",
    "on_hold": "put on hold",
}
PLACEHOLDER = re.compile(r"\{\{(\w+)\}\}")


def _fill(text: str, facts: dict[str, str]) -> str:
    """As the composer fills a template: what is not known stays as written."""
    return PLACEHOLDER.sub(lambda match: facts.get(match.group(1)) or match.group(0), text)


class StillOpen(BaseModel):
    application_id: uuid.UUID
    candidate_id: uuid.UUID
    candidate_name: str | None
    stage_name: str | None
    status: str
    applied_at: dt.datetime
    email: str | None
    # Agreed to be kept on file for other roles, so a talent pool may take them.
    can_keep_on_file: bool


class TemplateChoice(BaseModel):
    id: uuid.UUID
    name: str
    kind: str


class PoolChoice(BaseModel):
    id: uuid.UUID
    name: str


class CloseOutPlan(BaseModel):
    """Everything closing this job will need decided."""

    job_id: uuid.UUID
    title: str
    status: str
    hires: int
    openings: int
    still_open: list[StillOpen]
    templates: list[TemplateChoice]
    pools: list[PoolChoice]
    team_size: int
    # An automation that already emails people when they are rejected, by name,
    # so closing does not email them twice.
    rejection_automation: str | None


class CloseOut(BaseModel):
    outcome: CloseOutcome
    reason: str | None = Field(default=None, max_length=1000)
    # Who to reject, and why. All of them or none are rejected.
    reject_application_ids: list[uuid.UUID] = Field(default_factory=list, max_length=500)
    reason_code_id: uuid.UUID | None = None
    note: str | None = Field(default=None, max_length=4000)
    # The email the rejected are sent, from a template; none when left out.
    template_id: uuid.UUID | None = None
    # A talent pool to keep people in for other roles, rejected or not.
    pool_id: uuid.UUID | None = None
    pool_candidate_ids: list[uuid.UUID] = Field(default_factory=list, max_length=500)
    notify_team: bool = True


class CloseOutResult(BaseModel):
    status: str
    rejected: int
    emailed: int
    # Rejected but not emailed: no address, or their profile is not one the caller edits.
    not_emailed: int
    pooled: int
    already_pooled: int
    # Not kept on file: they have not agreed to it.
    pool_refused: int
    notified: int


async def _still_open(conn: Tx, job_id: uuid.UUID) -> list[dict[str, Any]]:
    return await (
        await conn.execute(
            """
            select a.id as application_id, c.id as candidate_id,
                   nullif(btrim(concat_ws(' ', coalesce(c.preferred_name, c.first_name),
                                          c.last_name)), '') as candidate_name,
                   s.name as stage_name, a.status::text as status, a.applied_at,
                   (select e.email::text from candidate_email e where e.candidate_id = c.id
                     order by e.is_primary desc, e.created_at limit 1) as email,
                   has_consent(c.id, 'talent_pool') as can_keep_on_file
              from application a
              join candidate c on c.id = a.candidate_id
              left join job_stage s on s.id = a.current_stage_id
             where a.job_id = %s and a.status in ('active', 'on_hold')
             order by s.position nulls first, a.applied_at
            """,
            (job_id,),
        )
    ).fetchall()


@router.get("/{job_id}/close-out", response_model=CloseOutPlan)
async def close_out_plan(
    job_id: uuid.UUID, conn: Tx, caller: Caller, manager: Manager
) -> CloseOutPlan:
    await _require_manage(conn, job_id)
    job = await (
        await conn.execute(
            "select id, title, status::text as status, openings,"
            " (select count(*) from application a where a.job_id = j.id"
            "   and a.status = 'hired')::int as hires"
            " from job j where id = %s",
            (job_id,),
        )
    ).fetchone()
    if job is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such requisition.")
    templates = await (
        await conn.execute(
            "select id, name, kind::text as kind from email_template where is_active"
            " order by kind <> 'rejection', name"
        )
    ).fetchall()
    pools = await (await conn.execute("select id, name from talent_pool order by name")).fetchall()
    team = await (
        await conn.execute(
            "select count(distinct user_id)::int as n from job_team_member where job_id = %s",
            (job_id,),
        )
    ).fetchone()
    automation = await (
        await conn.execute("select rejection_email_rule(%s) as name", (job_id,))
    ).fetchone()
    return CloseOutPlan(
        job_id=job["id"],
        title=job["title"],
        status=job["status"],
        hires=job["hires"],
        openings=job["openings"],
        still_open=[StillOpen(**row) for row in await _still_open(conn, job_id)],
        templates=[TemplateChoice(**row) for row in templates],
        pools=[PoolChoice(**row) for row in pools],
        team_size=team["n"] if team else 0,
        rejection_automation=automation["name"] if automation else None,
    )


@router.post("/{job_id}/close-out", response_model=CloseOutResult)
async def close_out(
    job_id: uuid.UUID, body: CloseOut, conn: Tx, caller: Caller, manager: Manager
) -> CloseOutResult:
    """Close the job and settle its pipeline in one step, all or nothing: keep
    people on file, reject the rest with a reason, email them, and tell the team."""
    from ats.api.routers.messaging import NewMessage, _queue_message
    from ats.api.routers.pipeline import DispositionRequest, _disposition
    from ats.core.decisions import DecisionType

    await _require_manage(conn, job_id)
    job = await (
        await conn.execute(
            "select j.title, j.reference, o.name as organization from job j"
            " join organization o on o.id = j.org_id where j.id = %s",
            (job_id,),
        )
    ).fetchone()
    if job is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such requisition.")
    still_open = {row["application_id"]: row for row in await _still_open(conn, job_id)}
    rejecting = list(dict.fromkeys(body.reject_application_ids))
    if any(application_id not in still_open for application_id in rejecting):
        raise HTTPException(422, "Choose only people still in this job's pipeline.")
    if rejecting and body.reason_code_id is None:
        raise HTTPException(422, "Rejecting needs a reason.")
    template = None
    if body.template_id:
        template = await (
            await conn.execute(
                "select subject, body_md from email_template where id = %s and is_active",
                (body.template_id,),
            )
        ).fetchone()
        if template is None:
            raise HTTPException(422, "Choose an email template that is in use.")
    if body.pool_candidate_ids and body.pool_id is None:
        raise HTTPException(422, "Choose the talent pool to keep people in.")
    if body.pool_id is not None:
        pool = await (
            await conn.execute("select id from talent_pool where id = %s", (body.pool_id,))
        ).fetchone()
        if pool is None:
            raise HTTPException(422, "Choose a talent pool you manage.")

    # Kept on file first: the pool keeps someone whether or not they are rejected.
    pooled = already = refused = 0
    for candidate_id in dict.fromkeys(body.pool_candidate_ids):
        try:
            async with conn.transaction():
                row = await (
                    await conn.execute(
                        "insert into talent_pool_member (org_id, pool_id, candidate_id, note,"
                        " added_by) values (%s,%s,%s,%s,%s)"
                        " on conflict (pool_id, candidate_id) do nothing returning id",
                        (caller.org_id, body.pool_id, candidate_id,
                         f"From {job['title']} ({job['reference']})", caller.user_id),
                    )
                ).fetchone()
        except psycopg.errors.CheckViolation:
            refused += 1
            continue
        if row is None:
            already += 1
        else:
            pooled += 1

    # Rejections, in a consistent order so overlapping close-outs cannot deadlock.
    await conn.execute(
        "select id from application where id = any(%s) order by id for update",
        (sorted(rejecting),),
    )
    request = DispositionRequest(reason_code_id=body.reason_code_id, note=body.note)
    for application_id in sorted(rejecting):
        try:
            await _disposition(conn, caller, application_id, DecisionType.REJECT, request)
        except (HTTPException, psycopg.IntegrityError) as exc:
            detail = exc.detail if isinstance(exc, HTTPException) else "Invalid disposition."
            raise HTTPException(
                422,
                {
                    "message": "Nothing was changed: one rejection was refused.",
                    "application_id": str(application_id),
                    "cause": detail,
                },
            ) from None

    emailed = not_emailed = 0
    if template is not None:
        for application_id in rejecting:
            person = still_open[application_id]
            facts = {
                "candidate_first_name": (person["candidate_name"] or "").split(" ")[0] or "there",
                "candidate_name": person["candidate_name"] or "",
                "job_title": job["title"],
                "organization_name": job["organization"],
            }
            if not person["email"]:
                not_emailed += 1
                continue
            try:
                await _queue_message(
                    person["candidate_id"],
                    NewMessage(
                        to=[person["email"]],
                        subject=_fill(template["subject"] or "", facts) or None,
                        body_text=_fill(template["body_md"], facts),
                    ),
                    conn,
                    caller,
                )
            except HTTPException:
                not_emailed += 1
                continue
            emailed += 1

    closed = await amend_job(
        job_id, JobPatch(status=body.outcome, closed_reason=body.reason), conn, caller, manager
    )

    notified = 0
    if body.notify_team:
        words = OUTCOME_WORDS[body.outcome]
        lines = [f"{job['title']} ({job['reference']}) was {words}."]
        if body.reason:
            lines.append(f"Why: {body.reason}")
        if rejecting:
            lines.append(f"{_plural(len(rejecting), 'person', 'people')} still in the pipeline "
                         "were told it is not going further.")
        if pooled:
            lines.append(f"{_plural(pooled, 'person', 'people')} kept on file for other roles.")
        base = site_address()
        if base:
            lines += ["", f"{base}/jobs/{job_id}"]
        row = await (
            await conn.execute(
                "select notify_job_closed(%s,%s,%s) as n",
                (job_id, f"{job['title']} was {words}", "\n".join(lines)),
            )
        ).fetchone()
        notified = row["n"] if row else 0

    return CloseOutResult(
        status=closed.status,
        rejected=len(rejecting),
        emailed=emailed,
        not_emailed=not_emailed,
        pooled=pooled,
        already_pooled=already,
        pool_refused=refused,
        notified=notified,
    )
