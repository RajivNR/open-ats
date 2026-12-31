"""Job templates: a job saved as the starting point for others (migration 0092).

Saving a job as a template keeps what makes it work the way it does: the
wording and pay, its own pipeline, each stage's scorecards and interview kits,
the application questions still asked, its places, its hiring team and its
posting's wording. Starting a job from a template gives a draft with all of
that, published nowhere, which goes through approval like any other job.

Templates are kept by the people who create jobs: owners, administrators and
recruiters. They are managed under Settings → Job templates.

Duplicating a job (POST /jobs/{id}/duplicate) remains the way to copy one job
once; a template is for a role hired again and again, kept up to date on its own.
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Annotated, Any

import psycopg
from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field, field_validator

from ats.api.deps import Caller, Tx, require_role
from ats.api.routers.jobs import (
    SALARY_INVALID,
    JobDetail,
    PayInterval,
    _creation_refused,
    _detail,
    _salary_violation,
)
from ats.core.auth import SessionContext

router = APIRouter(prefix="/job-templates", tags=["jobs"])
Manager = Annotated[SessionContext, Depends(require_role("owner", "admin", "recruiter"))]

NAME_TAKEN = "Another template already has that name."


class TemplateSummary(BaseModel):
    id: uuid.UUID
    name: str
    summary: str | None
    title: str
    department: str | None
    employment_type: str
    stage_count: int
    question_count: int
    team_size: int
    source_job_id: uuid.UUID | None
    updated_at: dt.datetime
    updated_by_name: str | None
    # Jobs started from it.
    used: int


class TemplateStage(BaseModel):
    name: str
    scorecards: int
    interview_kits: int


class TemplateDetail(TemplateSummary):
    openings: int
    is_remote: bool
    is_confidential: bool
    description_md: str | None
    requirements_md: str | None
    salary_min: float | None
    salary_max: float | None
    salary_currency: str | None
    salary_interval: str | None
    stages: list[TemplateStage]
    hiring_manager_name: str | None
    posting_title: str | None
    posting_body_md: str | None


class SaveAsTemplate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    summary: str | None = Field(default=None, max_length=500)

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Give the template a name.")
        return value


class TemplateEdit(SaveAsTemplate):
    """What can be changed on a template itself. Its pipeline, questions and
    team come from the job it was saved from: save that job again to change them."""

    title: str = Field(min_length=1, max_length=200)
    openings: int = Field(default=1, ge=1, le=999)
    is_remote: bool = False
    description_md: str | None = None
    requirements_md: str | None = None
    salary_min: float | None = Field(default=None, ge=0)
    salary_max: float | None = Field(default=None, ge=0)
    salary_currency: str | None = Field(default=None, pattern=r"^[A-Za-z]{3}$")
    salary_interval: PayInterval | None = None
    posting_body_md: str | None = None


class JobFromTemplate(BaseModel):
    reference: str = Field(min_length=1, max_length=50)
    # Omitted, the job takes the template's title.
    title: str | None = Field(default=None, min_length=1, max_length=200)
    target_filled_by: dt.date | None = None


SUMMARY = """
    select t.id, t.name, t.summary, t.title, d.name as department,
           t.employment_type::text as employment_type,
           jsonb_array_length(t.stages) as stage_count,
           jsonb_array_length(t.questions) as question_count,
           (select count(distinct m->>'user_id') from jsonb_array_elements(t.team) m)::int
             as team_size,
           t.source_job_id, t.updated_at, u.full_name as updated_by_name,
           (select count(*) from job j where j.template_id = t.id)::int as used
      from job_template t
      left join department d on d.id = t.department_id
      left join app_user u on u.id = coalesce(t.updated_by, t.created_by)
"""


def _refused(exc: psycopg.Error) -> HTTPException:
    if isinstance(exc, psycopg.errors.UniqueViolation):
        return HTTPException(status.HTTP_409_CONFLICT, NAME_TAKEN)
    if _salary_violation(exc) or "job_template_salary" in str(exc):
        return HTTPException(422, detail=SALARY_INVALID)
    raise exc


async def _template(conn: Tx, template_id: uuid.UUID) -> TemplateDetail:
    row = await (
        await conn.execute(
            SUMMARY + " where t.id = %s",
            (template_id,),
        )
    ).fetchone()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such template.")
    extra = await (
        await conn.execute(
            """
            select openings, is_remote, is_confidential, description_md, requirements_md,
                   salary_min, salary_max, salary_currency,
                   salary_interval::text as salary_interval,
                   posting_title, posting_body_md,
                   (select u.full_name from app_user u where u.id = hiring_manager_id)
                     as hiring_manager_name,
                   (select coalesce(jsonb_agg(jsonb_build_object(
                             'name', s->>'name',
                             'scorecards', jsonb_array_length(s->'scorecard_template_ids'),
                             'interview_kits', jsonb_array_length(s->'question_set_ids'))
                           order by (s->>'position')::int), '[]')
                      from jsonb_array_elements(stages) s) as stages
              from job_template where id = %s
            """,
            (template_id,),
        )
    ).fetchone()
    assert extra is not None
    return TemplateDetail(**row, **extra)


@router.get("", response_model=list[TemplateSummary])
async def list_templates(conn: Tx, caller: Caller, manager: Manager) -> list[TemplateSummary]:
    rows = await (await conn.execute(SUMMARY + " order by lower(t.name)")).fetchall()
    return [TemplateSummary(**row) for row in rows]


@router.get("/{template_id}", response_model=TemplateDetail)
async def get_template(
    template_id: uuid.UUID, conn: Tx, caller: Caller, manager: Manager
) -> TemplateDetail:
    return await _template(conn, template_id)


# Everything a job is that a template keeps, as one statement: the snapshot is
# taken in one go so it cannot mix two versions of the job.
SNAPSHOT = """
    select j.title, j.employment_type, j.openings, j.is_remote, j.is_confidential,
           j.department_id, j.pipeline_template_id, j.description_md, j.requirements_md,
           j.salary_min, j.salary_max, j.salary_currency, j.salary_interval,
           coalesce((
             select jsonb_agg(jsonb_build_object(
                      'name', s.name, 'kind', s.kind, 'position', s.position,
                      'is_terminal', s.is_terminal,
                      'scorecard_template_ids', coalesce((
                        select jsonb_agg(sc.template_id) from job_stage_scorecard sc
                         where sc.job_stage_id = s.id), '[]'),
                      'question_set_ids', coalesce((
                        select jsonb_agg(q.set_id) from job_stage_question_set q
                         where q.job_stage_id = s.id), '[]'))
                    order by s.position)
               from job_stage s where s.job_id = j.id), '[]') as stages,
           coalesce((
             select jsonb_agg(to_jsonb(q) - 'id' - 'org_id' - 'job_id' - 'created_by'
                              - 'created_at' - 'updated_at' - 'retired_at'
                    order by q.position, q.created_at)
               from job_question q where q.job_id = j.id and q.retired_at is null), '[]')
             as questions,
           coalesce((
             select jsonb_agg(jsonb_build_object('user_id', t.user_id, 'role', t.role))
               from job_team_member t where t.job_id = j.id and t.role <> 'approver'), '[]')
             as team,
           j.hiring_manager_id,
           coalesce((select array_agg(l.location_id) from job_location l
                      where l.job_id = j.id), '{}') as location_ids,
           p.title as posting_title, p.body_md as posting_body_md
      from job j
      left join lateral (
        select title, body_md from job_posting where job_id = j.id
         order by published_at desc nulls last, created_at desc limit 1) p on true
     where j.id = %(job)s
"""


@router.post("/from-job/{job_id}", response_model=TemplateDetail, status_code=201)
async def save_job_as_template(
    job_id: uuid.UUID, body: SaveAsTemplate, conn: Tx, caller: Caller, manager: Manager
) -> TemplateDetail:
    """Save a job the caller can see as a new template."""
    try:
        created = await (
            await conn.execute(
                f"""
                insert into job_template
                  (org_id, name, summary, title, employment_type, openings, is_remote,
                   is_confidential, department_id, pipeline_template_id, description_md,
                   requirements_md, salary_min, salary_max, salary_currency, salary_interval,
                   stages, questions, team, hiring_manager_id, location_ids, posting_title,
                   posting_body_md, source_job_id, created_by, updated_by)
                select current_org_id(), %(name)s, %(summary)s, s.*, %(job)s, %(user)s, %(user)s
                  from ({SNAPSHOT}) s
                returning id
                """,  # noqa: S608 - a constant
                {"job": job_id, "name": body.name, "summary": (body.summary or "").strip() or None,
                 "user": caller.user_id},
            )
        ).fetchone()
    except psycopg.Error as exc:
        raise _refused(exc) from None
    if created is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such requisition.")
    return await _template(conn, created["id"])


@router.put("/from-job/{job_id}/{template_id}", response_model=TemplateDetail)
async def resave_job_as_template(
    job_id: uuid.UUID, template_id: uuid.UUID, conn: Tx, caller: Caller, manager: Manager
) -> TemplateDetail:
    """Bring a template up to date with a job: its wording, pipeline, questions and team."""
    await _template(conn, template_id)
    updated = await (
        await conn.execute(
            f"""
            update job_template t set
              (title, employment_type, openings, is_remote, is_confidential, department_id,
               pipeline_template_id, description_md, requirements_md, salary_min, salary_max,
               salary_currency, salary_interval, stages, questions, team, hiring_manager_id,
               location_ids, posting_title, posting_body_md)
              = (select * from ({SNAPSHOT}) s),
              source_job_id = %(job)s, updated_by = %(user)s, updated_at = now()
             where t.id = %(template)s
               and exists (select 1 from job where id = %(job)s)
            returning t.id
            """,  # noqa: S608 - a constant
            {"job": job_id, "template": template_id, "user": caller.user_id},
        )
    ).fetchone()
    if updated is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such requisition.")
    return await _template(conn, template_id)


@router.put("/{template_id}", response_model=TemplateDetail)
async def edit_template(
    template_id: uuid.UUID, body: TemplateEdit, conn: Tx, caller: Caller, manager: Manager
) -> TemplateDetail:
    await _template(conn, template_id)
    try:
        await conn.execute(
            """
            update job_template set name = %s, summary = %s, title = %s, openings = %s,
                   is_remote = %s, description_md = %s, requirements_md = %s,
                   salary_min = %s, salary_max = %s, salary_currency = %s,
                   salary_interval = %s, posting_body_md = %s,
                   updated_by = %s, updated_at = now()
             where id = %s
            """,
            (
                body.name, (body.summary or "").strip() or None, body.title.strip(),
                body.openings, body.is_remote, body.description_md, body.requirements_md,
                body.salary_min, body.salary_max,
                body.salary_currency.upper() if body.salary_currency else None,
                body.salary_interval, body.posting_body_md, caller.user_id, template_id,
            ),
        )
    except psycopg.Error as exc:
        raise _refused(exc) from None
    return await _template(conn, template_id)


@router.delete("/{template_id}", status_code=204)
async def delete_template(
    template_id: uuid.UUID, conn: Tx, caller: Caller, manager: Manager
) -> Response:
    """Jobs started from it keep everything they took."""
    await _template(conn, template_id)
    await conn.execute("delete from job_template where id = %s", (template_id,))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{template_id}/jobs", response_model=JobDetail, status_code=201)
async def start_job(
    template_id: uuid.UUID, body: JobFromTemplate, conn: Tx, caller: Caller, manager: Manager
) -> JobDetail:
    """A new draft job from a template. What has gone since it was saved (a
    retired scorecard, a person who left, a deleted place) is left out."""
    await _template(conn, template_id)
    title = body.title.strip() if body.title else None
    try:
        created = await (
            await conn.execute(
                """
                insert into job (org_id, reference, title, employment_type, openings,
                                 is_remote, is_confidential, department_id, hiring_manager_id,
                                 pipeline_template_id, description_md, requirements_md,
                                 salary_min, salary_max, salary_currency, salary_interval,
                                 target_filled_by, status, created_by, template_id)
                select t.org_id, %s, coalesce(%s, t.title), t.employment_type, t.openings,
                       t.is_remote, t.is_confidential, t.department_id,
                       -- A hiring manager who has since left is not carried over.
                       (select m.user_id from membership m
                         where m.org_id = t.org_id and m.user_id = t.hiring_manager_id
                           and m.is_active),
                       -- A pipeline template since deleted falls back to the default.
                       (select p.id from pipeline_template p where p.id = t.pipeline_template_id),
                       t.description_md, t.requirements_md, t.salary_min, t.salary_max,
                       t.salary_currency, t.salary_interval, %s, 'draft', %s, t.id
                  from job_template t where t.id = %s
                returning id
                """,
                (body.reference.strip(), title, body.target_filled_by, caller.user_id,
                 template_id),
            )
        ).fetchone()
    except psycopg.Error as exc:
        raise _creation_refused(exc, body.reference) from None
    assert created is not None
    job = {"job": created["id"], "template": template_id, "user": caller.user_id,
           "title": title}

    # The template's own stages, when it saved any, replace those the insert
    # gave from the pipeline template; nobody is in them yet.
    stages: list[dict[str, Any]] = (await (
        await conn.execute("select stages from job_template where id = %s", (template_id,))
    ).fetchone() or {"stages": []})["stages"]
    if stages:
        await conn.execute("delete from job_stage where job_id = %(job)s", job)
        await conn.execute(
            """
            insert into job_stage (org_id, job_id, name, kind, position, is_terminal)
            select current_org_id(), %(job)s, s->>'name', (s->>'kind')::stage_kind,
                   (s->>'position')::int, (s->>'is_terminal')::boolean
              from job_template t, jsonb_array_elements(t.stages) s
             where t.id = %(template)s
            """,
            job,
        )
        await conn.execute(
            """
            insert into job_stage_scorecard (org_id, job_stage_id, template_id)
            select current_org_id(), d.id, sc.id
              from job_template t, jsonb_array_elements(t.stages) s
              join job_stage d on d.job_id = %(job)s and d.position = (s->>'position')::int
              cross join jsonb_array_elements_text(s->'scorecard_template_ids') wanted
              join scorecard_template sc on sc.id = wanted::uuid and sc.is_active
             where t.id = %(template)s
            on conflict do nothing
            """,
            job,
        )
        await conn.execute(
            """
            insert into job_stage_question_set (org_id, job_stage_id, set_id)
            select current_org_id(), d.id, k.id
              from job_template t, jsonb_array_elements(t.stages) s
              join job_stage d on d.job_id = %(job)s and d.position = (s->>'position')::int
              cross join jsonb_array_elements_text(s->'question_set_ids') wanted
              join interview_question_set k on k.id = wanted::uuid and k.is_active
             where t.id = %(template)s
            on conflict do nothing
            """,
            job,
        )
    await conn.execute(
        """
        insert into job_question (org_id, job_id, position, prompt, help_text, kind, options,
                                  is_required, accepted_answers, minimum_number, created_by,
                                  library_question_id)
        select current_org_id(), %(job)s, row_number() over (order by q.position) - 1,
               q.prompt, q.help_text, q.kind, q.options, q.is_required, q.accepted_answers,
               q.minimum_number, %(user)s,
               (select l.id from application_question_library l
                 where l.id = q.library_question_id)
          from job_template t,
               jsonb_populate_recordset(null::job_question, t.questions) q
         where t.id = %(template)s
        """,
        job,
    )
    await conn.execute(
        """
        insert into job_location (org_id, job_id, location_id)
        select current_org_id(), %(job)s, l.id
          from job_template t join location l on l.id = any(t.location_ids)
         where t.id = %(template)s
        """,
        job,
    )
    # People who have left since are not carried over.
    await conn.execute(
        """
        insert into job_team_member (org_id, job_id, user_id, role)
        select current_org_id(), %(job)s, (m->>'user_id')::uuid, (m->>'role')::job_team_role
          from job_template t, jsonb_array_elements(t.team) m
          join membership ms on ms.org_id = current_org_id()
                            and ms.user_id = (m->>'user_id')::uuid and ms.is_active
         where t.id = %(template)s
        on conflict do nothing
        """,
        job,
    )
    # The posting's wording comes across as a draft on the careers site.
    await conn.execute(
        """
        insert into job_posting (org_id, job_id, channel_id, locale, title, body_md, status)
        select current_org_id(), %(job)s, ch.id, 'en',
               coalesce(%(title)s, t.posting_title, t.title), t.posting_body_md, 'draft'
          from job_template t
          join posting_channel ch on ch.org_id = current_org_id()
                                 and ch.kind = 'careers_site' and ch.is_active
         where t.id = %(template)s and t.posting_body_md is not null
         order by ch.created_at limit 1
        """,
        job,
    )
    try:
        return await _detail(conn, created["id"])
    except psycopg.Error as exc:  # pragma: no cover - surfaced as the database's own
        raise _creation_refused(exc, body.reference) from None
