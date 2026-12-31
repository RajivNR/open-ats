"""Admin-managed interview criteria, preserving templates used for feedback."""

from __future__ import annotations

import uuid
from typing import Any, Literal

import psycopg
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, model_validator

from ats.api.deps import Caller, Tx
from ats.api.routers.administration import Admin

router = APIRouter(prefix="/settings/scorecards", tags=["administration"])


class AttributeInput(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    kind: Literal["rating", "yes_no", "text"] = "rating"
    scale_min: int = Field(default=1, ge=0, le=99)
    scale_max: int = Field(default=4, ge=1, le=100)
    is_required: bool = True

    @model_validator(mode="after")
    def valid(self) -> AttributeInput:
        self.name = self.name.strip()
        if not self.name or self.scale_max <= self.scale_min:
            raise ValueError("Name each criterion and set a maximum above its minimum.")
        return self


class TemplateInput(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    is_active: bool = True
    attributes: list[AttributeInput] = Field(min_length=1, max_length=40)

    @model_validator(mode="after")
    def named(self) -> TemplateInput:
        self.name = self.name.strip()
        if not self.name:
            raise ValueError("Name the template.")
        names = [a.name.casefold() for a in self.attributes]
        if len(names) != len(set(names)):
            raise ValueError("Criterion names must be unique within the template.")
        return self


@router.get("")
async def list_settings(conn: Tx, caller: Caller, admin: Admin) -> dict[str, Any]:
    templates = await (
        await conn.execute(
            "select t.*,exists(select 1 from scorecard s where s.template_id=t.id) as used"
            " from scorecard_template t order by t.created_at"
        )
    ).fetchall()
    for template in templates:
        template["attributes"] = await (
            await conn.execute(
                "select id,name,description,kind,scale_min,scale_max,is_required,position"
                " from scorecard_attribute where template_id=%s order by position",
                (template["id"],),
            )
        ).fetchall()
    stages = await (
        await conn.execute(
            "select s.id,s.name,j.title as job_title,j.id as job_id,m.template_id"
            " from job_stage s join job j on j.id=s.job_id"
            " left join job_stage_scorecard m on m.job_stage_id=s.id"
            " where can_manage_job(j.id) order by j.title,s.position"
        )
    ).fetchall()
    return {"templates": templates, "stages": stages}


async def _attributes(
    conn: Tx, org_id: uuid.UUID, template_id: uuid.UUID, attributes: list[AttributeInput]
) -> None:
    for position, attribute in enumerate(attributes):
        await conn.execute(
            "insert into scorecard_attribute(org_id,template_id,name,description,kind,"
            "scale_min,scale_max,is_required,position) values(%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (
                org_id,
                template_id,
                attribute.name,
                attribute.description,
                attribute.kind,
                attribute.scale_min,
                attribute.scale_max,
                attribute.is_required,
                position,
            ),
        )


@router.post("", status_code=201)
async def create_template(
    body: TemplateInput, conn: Tx, caller: Caller, admin: Admin
) -> dict[str, uuid.UUID]:
    try:
        row = await (
            await conn.execute(
                "insert into scorecard_template(org_id,name,description,is_active)"
                " values(%s,%s,%s,%s) returning id",
                (caller.org_id, body.name, body.description, body.is_active),
            )
        ).fetchone()
    except psycopg.errors.UniqueViolation:
        raise HTTPException(409, "A template with that name already exists.") from None
    assert row
    await _attributes(conn, caller.org_id, row["id"], body.attributes)
    return {"id": row["id"]}


@router.put("/{template_id}")
async def update_template(
    template_id: uuid.UUID, body: TemplateInput, conn: Tx, caller: Caller, admin: Admin
) -> dict[str, str]:
    await conn.execute("select pg_advisory_xact_lock(hashtextextended(%s,1))", (str(template_id),))
    row = await (
        await conn.execute(
            "select id from scorecard_template where id=%s for update", (template_id,)
        )
    ).fetchone()
    if not row:
        raise HTTPException(404, "No such template.")
    used = await (
        await conn.execute("select 1 from scorecard where template_id=%s limit 1", (template_id,))
    ).fetchone()
    if used:
        existing = await (
            await conn.execute(
                "select name,description,kind,scale_min,scale_max,is_required"
                " from scorecard_attribute where template_id=%s order by position",
                (template_id,),
            )
        ).fetchall()
        if existing != [a.model_dump() for a in body.attributes]:
            raise HTTPException(
                409, "This template has feedback. Create a copy to change criteria."
            )
    try:
        await conn.execute(
            "update scorecard_template set name=%s,description=%s,is_active=%s where id=%s",
            (body.name, body.description, body.is_active, template_id),
        )
    except psycopg.errors.UniqueViolation:
        raise HTTPException(409, "A template with that name already exists.") from None
    if not used:
        await conn.execute("delete from scorecard_attribute where template_id=%s", (template_id,))
        await _attributes(conn, caller.org_id, template_id, body.attributes)
    return {"status": "saved"}


class StageTemplate(BaseModel):
    template_id: uuid.UUID | None = None


@router.put("/stages/{stage_id}")
async def assign_template(
    stage_id: uuid.UUID, body: StageTemplate, conn: Tx, caller: Caller, admin: Admin
) -> dict[str, str]:
    stage = await (
        await conn.execute(
            "select id from job_stage where id=%s and can_manage_job(job_id) for update",
            (stage_id,),
        )
    ).fetchone()
    if not stage:
        raise HTTPException(404, "No such manageable stage.")
    if body.template_id is not None:
        template = await (
            await conn.execute(
                "select id from scorecard_template where id=%s and is_active for share",
                (body.template_id,),
            )
        ).fetchone()
        if not template:
            raise HTTPException(422, "Choose an active template in this organization.")
    await conn.execute("delete from job_stage_scorecard where job_stage_id=%s", (stage_id,))
    if body.template_id:
        await conn.execute(
            "insert into job_stage_scorecard(org_id,job_stage_id,template_id) values(%s,%s,%s)",
            (caller.org_id, stage_id, body.template_id),
        )
    return {"status": "saved"}
