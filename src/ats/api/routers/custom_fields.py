"""Custom fields on candidates and jobs (migration 0128)."""

from __future__ import annotations

import datetime as dt
import re
import uuid
from typing import Annotated, Any, Literal

import psycopg
from fastapi import APIRouter, Depends, HTTPException
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field, field_validator, model_validator

from ats.api.deps import Caller, Tx, require_role
from ats.core.auth import SessionContext

router = APIRouter(tags=["custom fields"])
Admin = Annotated[SessionContext, Depends(require_role("owner", "admin"))]
Entity = Literal["candidate", "job"]
Kind = Literal["text", "number", "date", "choice", "yes_no"]


class FieldDefinition(BaseModel):
    label: str = Field(min_length=1, max_length=80)
    kind: Kind
    options: list[str] = Field(default_factory=list, max_length=50)
    help_text: str | None = Field(default=None, max_length=200)
    position: int = 0
    archived: bool = False

    @field_validator("options")
    @classmethod
    def _options(cls, value: list[str]) -> list[str]:
        cleaned = [o.strip() for o in value if o.strip()]
        if len(set(cleaned)) != len(cleaned):
            raise ValueError("Each choice must be different.")
        return cleaned

    @model_validator(mode="after")
    def _choices(self) -> FieldDefinition:
        if self.kind == "choice" and len(self.options) < 2:
            raise ValueError("A choice field needs at least two choices.")
        return self


class NewField(FieldDefinition):
    entity: Entity


class FieldRow(NewField):
    id: uuid.UUID
    key: str


class FieldValues(BaseModel):
    fields: list[FieldRow]
    values: dict[str, Any]


class ValuesIn(BaseModel):
    values: dict[str, Any]


def _key(label: str) -> str:
    key = re.sub(r"[^a-z0-9]+", "_", label.lower()).strip("_")[:40] or "field"
    return key if key[0].isalpha() else f"f_{key}"[:40]


def check_value(field: FieldRow, value: Any) -> Any:
    """The value to store, or a 422 saying what is wrong with it. None clears it."""
    if value is None or value == "":
        return None
    problem = f'"{field.label}"'
    if field.kind == "text":
        text = str(value).strip()
        if len(text) > 500:
            raise HTTPException(422, f"{problem} is limited to 500 characters.")
        return text or None
    if field.kind == "number":
        try:
            number = float(value)
        except (TypeError, ValueError):
            raise HTTPException(422, f"{problem} takes a number.") from None
        return int(number) if number.is_integer() else number
    if field.kind == "date":
        try:
            return dt.date.fromisoformat(str(value)).isoformat()
        except ValueError:
            raise HTTPException(422, f"{problem} takes a date, as YYYY-MM-DD.") from None
    if field.kind == "choice":
        if value not in field.options:
            raise HTTPException(422, f"{problem} takes one of: {', '.join(field.options)}.")
        return value
    if not isinstance(value, bool):
        raise HTTPException(422, f"{problem} takes yes or no.")
    return value


async def _fields(conn: Tx, entity: Entity, include_archived: bool = False) -> list[FieldRow]:
    rows = await (
        await conn.execute(
            "select * from custom_field where entity = %s and (%s or not archived)"
            " order by position, created_at",
            (entity, include_archived),
        )
    ).fetchall()
    return [FieldRow(**{k: row[k] for k in FieldRow.model_fields}) for row in rows]


@router.get("/custom-fields", response_model=list[FieldRow])
async def list_fields(
    conn: Tx, caller: Caller, entity: Entity, archived: bool = False
) -> list[FieldRow]:
    return await _fields(conn, entity, archived)


@router.post("/custom-fields", response_model=FieldRow, status_code=201)
async def add_field(body: NewField, conn: Tx, caller: Caller, admin: Admin) -> FieldRow:
    try:
        row = await (
            await conn.execute(
                "insert into custom_field (org_id, entity, key, label, kind, options, help_text,"
                " position) values (%s,%s,%s,%s,%s,%s,%s,%s) returning *",
                (
                    caller.org_id,
                    body.entity,
                    _key(body.label),
                    body.label.strip(),
                    body.kind,
                    Jsonb(body.options),
                    (body.help_text or "").strip() or None,
                    body.position,
                ),
            )
        ).fetchone()
    except psycopg.errors.UniqueViolation:
        raise HTTPException(
            409, f'There is already a {body.entity} field called "{body.label}".'
        ) from None
    assert row is not None
    return FieldRow(**{k: row[k] for k in FieldRow.model_fields})


@router.put("/custom-fields/{field_id}", response_model=FieldRow)
async def save_field(
    field_id: uuid.UUID, body: FieldDefinition, conn: Tx, caller: Caller, admin: Admin
) -> FieldRow:
    """The key, kind and entity stay as they are, so values already saved keep their meaning."""
    current = await (
        await conn.execute("select kind from custom_field where id = %s", (field_id,))
    ).fetchone()
    if current is None:
        raise HTTPException(404, "No such field.")
    if current["kind"] != body.kind:
        raise HTTPException(
            422, "A field's type cannot change once made. Archive it and make another."
        )
    row = await (
        await conn.execute(
            "update custom_field set label=%s, options=%s, help_text=%s, position=%s, archived=%s"
            " where id = %s returning *",
            (
                body.label.strip(),
                Jsonb(body.options),
                (body.help_text or "").strip() or None,
                body.position,
                body.archived,
                field_id,
            ),
        )
    ).fetchone()
    assert row is not None
    return FieldRow(**{k: row[k] for k in FieldRow.model_fields})


async def _values(conn: Tx, entity: Entity, record: uuid.UUID) -> FieldValues:
    table = "candidate" if entity == "candidate" else "job"
    row = await (
        await conn.execute(f"select custom_fields from {table} where id = %s", (record,))  # noqa: S608
    ).fetchone()
    if row is None:
        raise HTTPException(404, f"No such {entity}.")
    return FieldValues(fields=await _fields(conn, entity), values=row["custom_fields"] or {})


async def _save(conn: Tx, entity: Entity, record: uuid.UUID, body: ValuesIn) -> FieldValues:
    current = await _values(conn, entity, record)
    by_key = {f.key: f for f in current.fields}
    merged = dict(current.values)
    for key, value in body.values.items():
        field = by_key.get(key)
        if field is None:
            raise HTTPException(422, f"There is no {entity} field {key!r}.")
        checked = check_value(field, value)
        if checked is None:
            merged.pop(key, None)
        else:
            merged[key] = checked
    table = "candidate" if entity == "candidate" else "job"
    await conn.execute(
        f"update {table} set custom_fields = %s where id = %s",  # noqa: S608
        (Jsonb(merged), record),
    )
    return await _values(conn, entity, record)


@router.get("/candidates/{candidate_id}/custom-fields", response_model=FieldValues)
async def candidate_values(candidate_id: uuid.UUID, conn: Tx, caller: Caller) -> FieldValues:
    return await _values(conn, "candidate", candidate_id)


@router.put("/candidates/{candidate_id}/custom-fields", response_model=FieldValues)
async def save_candidate_values(
    candidate_id: uuid.UUID, body: ValuesIn, conn: Tx, caller: Caller
) -> FieldValues:
    allowed = await (
        await conn.execute("select can_access_candidate(%s, true) as ok", (candidate_id,))
    ).fetchone()
    if not allowed or not allowed["ok"]:
        raise HTTPException(403, "You cannot change this candidate.")
    return await _save(conn, "candidate", candidate_id, body)


@router.get("/jobs/{job_id}/custom-fields", response_model=FieldValues)
async def job_values(job_id: uuid.UUID, conn: Tx, caller: Caller) -> FieldValues:
    return await _values(conn, "job", job_id)


@router.put("/jobs/{job_id}/custom-fields", response_model=FieldValues)
async def save_job_values(
    job_id: uuid.UUID, body: ValuesIn, conn: Tx, caller: Caller
) -> FieldValues:
    allowed = await (await conn.execute("select can_manage_job(%s) as ok", (job_id,))).fetchone()
    if not allowed or not allowed["ok"]:
        raise HTTPException(403, "Only people who manage this job change its fields.")
    return await _save(conn, "job", job_id, body)
