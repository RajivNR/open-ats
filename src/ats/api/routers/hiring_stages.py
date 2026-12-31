"""Hiring stages: the organization's pipelines and each job's own (migration 0083).

A pipeline is the list of stages a job starts with. Owners and administrators
keep the organization's pipelines; a job copies one when it is created and from
then on its stages are its own, edited by whoever manages the job.

Both are saved the same way: the editor sends the whole ordered list, and the
server works out what was renamed, moved, added and removed. The database
holds the rules (0083): one Hired stage, last; something before it; a stage
anyone has been in keeps its kind and stays. This module checks the same
things first so the refusal names the stage rather than quoting a constraint.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Literal

import psycopg
from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field, field_validator

from ats.api.deps import Caller, Tx, require_role
from ats.core.auth import SessionContext
from ats.db import Conn

settings_router = APIRouter(prefix="/settings/pipelines", tags=["hiring stages"])
job_router = APIRouter(prefix="/jobs", tags=["hiring stages"])

Admin = Annotated[SessionContext, Depends(require_role("owner", "admin"))]
Manager = Annotated[SessionContext, Depends(require_role("owner", "admin", "recruiter"))]

# 'lead' and 'archived' exist in the enum (0002) but nothing moves people
# through them, so the editor does not offer them.
StageKind = Literal["applied", "review", "screen", "assessment", "interview", "offer", "hired"]
CLOSED = ("closed", "filled", "cancelled")


class StageDraft(BaseModel):
    # Omitted for a stage being added.
    id: uuid.UUID | None = None
    name: str = Field(min_length=1, max_length=60)
    kind: StageKind

    @field_validator("name")
    @classmethod
    def tidy(cls, value: str) -> str:
        value = " ".join(value.split())
        if not value:
            raise ValueError("Every stage needs a name.")
        return value


class PipelineStage(BaseModel):
    id: uuid.UUID
    name: str
    kind: StageKind


class PipelineTemplateRow(BaseModel):
    id: uuid.UUID
    name: str
    description: str | None
    is_default: bool
    # Jobs not yet closed that started from it.
    jobs: int
    stages: list[PipelineStage]


class PipelineFields(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    description: str | None = Field(default=None, max_length=300)
    stages: list[StageDraft] = Field(min_length=2, max_length=20)


class JobStageRow(PipelineStage):
    # People in it now (active or on hold), and people ever in it.
    current: int
    ever: int


class JobStages(BaseModel):
    can_edit: bool
    # Why not, when can_edit is false.
    reason: str | None
    # The pipeline the job started from, if it still exists.
    pipeline_name: str | None
    stages: list[JobStageRow]


class JobStageChange(BaseModel):
    stages: list[StageDraft] = Field(min_length=2, max_length=20)


def _check_shape(stages: list[StageDraft]) -> None:
    """The rules 0083 enforces, worded for the person editing."""
    hired = [s for s in stages if s.kind == "hired"]
    if len(hired) != 1:
        raise _refused("A pipeline ends in exactly one Hired stage.")
    if stages[-1].kind != "hired":
        raise _refused("The Hired stage comes last.")
    seen: set[str] = set()
    for stage in stages:
        key = stage.name.casefold()
        if key in seen:
            raise _refused(f"Two stages are called {stage.name}.")
        seen.add(key)
    ids = [s.id for s in stages if s.id is not None]
    if len(ids) != len(set(ids)):
        raise _refused("A stage appears twice.")


def _refused(message: str) -> HTTPException:
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, message)


async def _replace(
    conn: Conn,
    table: str,
    parent: str,
    parent_id: uuid.UUID,
    org_id: uuid.UUID,
    stages: list[StageDraft],
) -> None:
    """Make the stages under one parent exactly the list given, in that order."""
    existing = {
        row["id"]
        for row in await (
            await conn.execute(f"select id from {table} where {parent} = %s", (parent_id,))
        ).fetchall()
    }
    unknown = [s.id for s in stages if s.id is not None and s.id not in existing]
    if unknown:
        raise _refused(
            "One of those stages is not part of this pipeline any more. Reload and try again."
        )
    kept = {s.id for s in stages if s.id is not None}
    gone = list(existing - kept)
    if gone:
        await conn.execute(f"delete from {table} where id = any(%s)", (gone,))
    for index, stage in enumerate(stages):
        position = (index + 1) * 10
        if stage.id is None:
            await conn.execute(
                f"insert into {table} (org_id, {parent}, name, kind, position, is_terminal)"
                " values (%s, %s, %s, %s, %s, %s)",
                (org_id, parent_id, stage.name, stage.kind, position, stage.kind == "hired"),
            )
        else:
            await conn.execute(
                f"update {table} set name = %s, kind = %s, position = %s, is_terminal = %s"
                " where id = %s and (name, kind, position, is_terminal)"
                " is distinct from (%s, %s::stage_kind, %s, %s)",
                (
                    stage.name,
                    stage.kind,
                    position,
                    stage.kind == "hired",
                    stage.id,
                    stage.name,
                    stage.kind,
                    position,
                    stage.kind == "hired",
                ),
            )
    # The shape is checked at commit; check it now so a refusal is an answer
    # to this request rather than a failed commit after it.
    await conn.execute("set constraints job_pipeline_shape, template_pipeline_shape immediate")


# ---------------------------------------------------------------------------
# The organization's pipelines
# ---------------------------------------------------------------------------


async def _pipelines(conn: Conn) -> list[PipelineTemplateRow]:
    rows = await (
        await conn.execute(
            """
            select t.id, t.name, t.description, t.is_default,
                   (select count(*) from job j
                     where j.pipeline_template_id = t.id
                       and j.status not in ('closed', 'filled', 'cancelled'))::int as jobs,
                   coalesce((select jsonb_agg(jsonb_build_object(
                                      'id', s.id, 'name', s.name, 'kind', s.kind)
                                    order by s.position)
                               from pipeline_template_stage s where s.template_id = t.id),
                            '[]'::jsonb) as stages
              from pipeline_template t
             where t.is_active
             order by t.is_default desc, t.name
            """
        )
    ).fetchall()
    return [PipelineTemplateRow(**row) for row in rows]


def _pipeline_refused(exc: psycopg.Error) -> HTTPException:
    if isinstance(exc, psycopg.errors.UniqueViolation):
        return HTTPException(status.HTTP_409_CONFLICT, "Another pipeline already has that name.")
    if isinstance(exc, psycopg.errors.CheckViolation) and exc.diag.message_primary:
        return _refused(exc.diag.message_primary)
    raise exc


@settings_router.get("", response_model=list[PipelineTemplateRow])
async def list_pipelines(conn: Tx, caller: Caller, manager: Manager) -> list[PipelineTemplateRow]:
    """Every pipeline, the default first. Recruiters read them to pick one for a new job."""
    return await _pipelines(conn)


@settings_router.post("", response_model=PipelineTemplateRow, status_code=status.HTTP_201_CREATED)
async def create_pipeline(
    body: PipelineFields, conn: Tx, caller: Caller, admin: Admin
) -> PipelineTemplateRow:
    _check_shape(body.stages)
    if any(s.id is not None for s in body.stages):
        raise _refused("A new pipeline's stages are all new.")
    try:
        row = await (
            await conn.execute(
                "insert into pipeline_template (org_id, name, description)"
                " values (%s, %s, %s) returning id",
                (caller.org_id, body.name.strip(), (body.description or "").strip() or None),
            )
        ).fetchone()
        assert row is not None
        await _replace(
            conn, "pipeline_template_stage", "template_id", row["id"], caller.org_id, body.stages
        )
    except psycopg.Error as exc:
        raise _pipeline_refused(exc) from None
    return next(p for p in await _pipelines(conn) if p.id == row["id"])


@settings_router.put("/{pipeline_id}", response_model=PipelineTemplateRow)
async def change_pipeline(
    pipeline_id: uuid.UUID, body: PipelineFields, conn: Tx, caller: Caller, admin: Admin
) -> PipelineTemplateRow:
    """Rename a pipeline or change its stages. Jobs already made from it keep theirs."""
    _check_shape(body.stages)
    try:
        changed = await conn.execute(
            "update pipeline_template set name = %s, description = %s where id = %s and is_active",
            (body.name.strip(), (body.description or "").strip() or None, pipeline_id),
        )
        if changed.rowcount == 0:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "No such pipeline.")
        await _replace(
            conn, "pipeline_template_stage", "template_id", pipeline_id, caller.org_id, body.stages
        )
    except psycopg.Error as exc:
        raise _pipeline_refused(exc) from None
    return next(p for p in await _pipelines(conn) if p.id == pipeline_id)


@settings_router.post("/{pipeline_id}/default", response_model=list[PipelineTemplateRow])
async def make_default(
    pipeline_id: uuid.UUID, conn: Tx, caller: Caller, admin: Admin
) -> list[PipelineTemplateRow]:
    """The pipeline a job gets when nobody picks one."""
    found = await (
        await conn.execute(
            "select 1 from pipeline_template where id = %s and is_active", (pipeline_id,)
        )
    ).fetchone()
    if found is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such pipeline.")
    # One default per organization (unique partial index), so clear it first.
    await conn.execute(
        "update pipeline_template set is_default = false where is_default and id <> %s",
        (pipeline_id,),
    )
    await conn.execute(
        "update pipeline_template set is_default = true where id = %s", (pipeline_id,)
    )
    return await _pipelines(conn)


@settings_router.delete("/{pipeline_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_pipeline(
    pipeline_id: uuid.UUID, conn: Tx, caller: Caller, admin: Admin
) -> Response:
    """Delete a pipeline. Jobs made from it keep their stages; they just stop naming it."""
    try:
        deleted = await conn.execute("delete from pipeline_template where id = %s", (pipeline_id,))
    except psycopg.Error as exc:
        raise _pipeline_refused(exc) from None
    if deleted.rowcount == 0:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such pipeline.")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ---------------------------------------------------------------------------
# One job's stages
# ---------------------------------------------------------------------------


async def _job_stages(conn: Conn, job_id: uuid.UUID) -> JobStages:
    job = await (
        await conn.execute(
            """
            select j.status, can_manage_job(j.id) as can_manage,
                   (select t.name from pipeline_template t
                     where t.id = j.pipeline_template_id) as pipeline_name
              from job j where j.id = %s
            """,
            (job_id,),
        )
    ).fetchone()
    if job is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such requisition.")
    rows = await (
        await conn.execute(
            """
            select s.id, s.name, s.kind,
                   coalesce(u.current_count, 0) as current, coalesce(u.ever_count, 0) as ever
              from job_stage s
              left join job_stage_usage(%s) u on u.job_stage_id = s.id
             where s.job_id = %s
             order by s.position
            """,
            (job_id, job_id),
        )
    ).fetchall()
    reason = None
    if not job["can_manage"]:
        reason = "Only the people who manage this job can change its stages."
    elif job["status"] in CLOSED:
        reason = "This job is closed, so its stages stay as they were."
    return JobStages(
        can_edit=reason is None,
        reason=reason,
        pipeline_name=job["pipeline_name"],
        stages=[JobStageRow(**row) for row in rows],
    )


@job_router.get("/{job_id}/stages", response_model=JobStages)
async def job_stages(job_id: uuid.UUID, conn: Tx, caller: Caller) -> JobStages:
    """A job's stages, with how many people are in each now and have ever been."""
    return await _job_stages(conn, job_id)


@job_router.put("/{job_id}/stages", response_model=JobStages)
async def change_job_stages(
    job_id: uuid.UUID, body: JobStageChange, conn: Tx, caller: Caller, manager: Manager
) -> JobStages:
    """Rename, reorder, add and remove a job's stages.

    A stage anyone has been in stays, and keeps its kind: the people's history
    points at it, and reports read that history by kind.
    """
    _check_shape(body.stages)
    now = await _job_stages(conn, job_id)
    if not now.can_edit:
        raise HTTPException(status.HTTP_403_FORBIDDEN, now.reason)
    wanted = {s.id: s for s in body.stages if s.id is not None}
    for stage in now.stages:
        if stage.ever == 0:
            continue
        if stage.id not in wanted:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                f"People have been in {stage.name}, so it stays. Rename or move it instead.",
            )
        if wanted[stage.id].kind != stage.kind:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                f"People have been in {stage.name}, so its kind stays {stage.kind}.",
            )
    job = await (await conn.execute("select org_id from job where id = %s", (job_id,))).fetchone()
    assert job is not None
    try:
        await _replace(conn, "job_stage", "job_id", job_id, job["org_id"], body.stages)
    except psycopg.errors.ForeignKeyViolation:
        # Someone moved into a removed stage between the check and the delete.
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Someone was just moved into a stage you removed. Reload and try again.",
        ) from None
    except psycopg.errors.CheckViolation as exc:
        raise _refused(exc.diag.message_primary or "Those stages cannot be saved.") from None
    return await _job_stages(conn, job_id)
