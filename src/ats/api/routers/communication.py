"""Writing to candidates, continued (migration 0097): your own templates,
snippets, the placeholders an email can use, and the organization's quiet hours.

Shared templates are still the administrators' to write, under Settings. Now
anyone who emails candidates can also keep templates of their own, which only
they see, and short snippets (directions, what to bring, a sign-off) to drop
into any email. Automation only ever sends shared templates.
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Annotated, Literal

import psycopg
from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field, model_validator

from ats.api.deps import Caller, Tx, require_role
from ats.core.auth import SessionContext
from ats.core.merge_fields import PLACEHOLDERS

router = APIRouter(tags=["communication"])
Admin = Annotated[SessionContext, Depends(require_role("owner", "admin"))]

StageKind = Literal[
    "lead", "applied", "review", "screen", "assessment", "interview", "offer", "hired"
]
TemplateKind = Literal[
    "acknowledgement", "rejection", "interview_invite", "offer", "nudge", "ai_disclosure", "other"
]


class Placeholder(BaseModel):
    name: str
    description: str


@router.get("/email-placeholders", response_model=list[Placeholder])
async def placeholders(caller: Caller) -> list[Placeholder]:
    return [Placeholder(name=k, description=v) for k, v in PLACEHOLDERS.items()]


class MyTemplate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    subject: str = Field(min_length=1, max_length=300)
    body_md: str = Field(min_length=1, max_length=20000)
    kind: TemplateKind = "other"
    stage_kind: StageKind | None = None


class MyTemplateRow(MyTemplate):
    id: uuid.UUID


@router.post("/email-templates", response_model=MyTemplateRow, status_code=201)
async def create_my_template(body: MyTemplate, conn: Tx, caller: Caller) -> MyTemplateRow:
    """A template of your own, which only you see."""
    try:
        row = await (
            await conn.execute(
                "insert into email_template (org_id, owner_id, name, subject, body_md, kind,"
                " stage_kind, created_by) values (current_org_id(), current_user_id(),"
                " %s, %s, %s, %s, %s, current_user_id())"
                " returning id, name, subject, body_md, kind::text as kind,"
                " stage_kind::text as stage_kind",
                (body.name.strip(), body.subject, body.body_md, body.kind, body.stage_kind),
            )
        ).fetchone()
    except psycopg.errors.UniqueViolation:
        raise HTTPException(409, "You already have a template with that name.") from None
    assert row is not None
    return MyTemplateRow(**row)


@router.put("/email-templates/{template_id}", response_model=MyTemplateRow)
async def change_my_template(
    template_id: uuid.UUID, body: MyTemplate, conn: Tx, caller: Caller
) -> MyTemplateRow:
    try:
        row = await (
            await conn.execute(
                "update email_template set name = %s, subject = %s, body_md = %s, kind = %s,"
                " stage_kind = %s, updated_at = now()"
                " where id = %s and owner_id = current_user_id()"
                " returning id, name, subject, body_md, kind::text as kind,"
                " stage_kind::text as stage_kind",
                (
                    body.name.strip(),
                    body.subject,
                    body.body_md,
                    body.kind,
                    body.stage_kind,
                    template_id,
                ),
            )
        ).fetchone()
    except psycopg.errors.UniqueViolation:
        raise HTTPException(409, "You already have a template with that name.") from None
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No template of yours by that id.")
    return MyTemplateRow(**row)


@router.delete("/email-templates/{template_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_my_template(template_id: uuid.UUID, conn: Tx, caller: Caller) -> Response:
    try:
        row = await (
            await conn.execute(
                "delete from email_template where id = %s and owner_id = current_user_id()"
                " returning id",
                (template_id,),
            )
        ).fetchone()
    except psycopg.errors.ForeignKeyViolation:
        raise HTTPException(409, "That template is in use and cannot be deleted.") from None
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No template of yours by that id.")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


class Snippet(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    body: str = Field(min_length=1, max_length=4000)
    # Everyone's, which only an administrator can make; otherwise the caller's own.
    shared: bool = False

    @model_validator(mode="after")
    def _trim(self) -> Snippet:
        self.name = self.name.strip()
        if not self.name or not self.body.strip():
            raise ValueError("A snippet needs a name and some text.")
        return self


class SnippetRow(Snippet):
    id: uuid.UUID
    # Whether the caller may change or delete it.
    editable: bool


_SNIPPET = (
    "id, name, body, owner_id is null as shared,"
    " coalesce(owner_id = current_user_id() or (owner_id is null and is_org_admin()), false)"
    " as editable"
)


@router.get("/email-snippets", response_model=list[SnippetRow])
async def snippets(conn: Tx, caller: Caller) -> list[SnippetRow]:
    rows = await (
        await conn.execute(
            f"select {_SNIPPET} from email_snippet order by owner_id is null, name", ()
        )
    ).fetchall()
    return [SnippetRow(**row) for row in rows]


@router.post("/email-snippets", response_model=SnippetRow, status_code=201)
async def create_snippet(body: Snippet, conn: Tx, caller: Caller) -> SnippetRow:
    try:
        row = await (
            await conn.execute(
                "insert into email_snippet (org_id, owner_id, name, body)"
                " values (current_org_id(), case when %s then null else current_user_id() end,"
                f" %s, %s) returning {_SNIPPET}",
                (body.shared, body.name, body.body.strip()),
            )
        ).fetchone()
    except psycopg.errors.InsufficientPrivilege:
        raise HTTPException(
            403, "Only an administrator can share a snippet with everyone."
        ) from None
    assert row is not None
    return SnippetRow(**row)


@router.put("/email-snippets/{snippet_id}", response_model=SnippetRow)
async def change_snippet(
    snippet_id: uuid.UUID, body: Snippet, conn: Tx, caller: Caller
) -> SnippetRow:
    row = await (
        await conn.execute(
            f"update email_snippet set name = %s, body = %s, updated_at = now()"
            f" where id = %s returning {_SNIPPET}",
            (body.name, body.body.strip(), snippet_id),
        )
    ).fetchone()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No snippet you can change by that id.")
    return SnippetRow(**row)


@router.delete("/email-snippets/{snippet_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_snippet(snippet_id: uuid.UUID, conn: Tx, caller: Caller) -> Response:
    row = await (
        await conn.execute("delete from email_snippet where id = %s returning id", (snippet_id,))
    ).fetchone()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No snippet you can delete by that id.")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


class MessageSettings(BaseModel):
    quiet_hours: bool = False
    quiet_start: int = Field(default=19, ge=0, le=23)
    quiet_end: int = Field(default=8, ge=0, le=23)
    skip_weekends: bool = True

    @model_validator(mode="after")
    def _span(self) -> MessageSettings:
        if self.quiet_start == self.quiet_end:
            raise ValueError("Quiet hours need to start and end at different times.")
        return self


class MessageSettingsRow(MessageSettings):
    updated_at: dt.datetime | None = None


@router.get("/settings/messaging", response_model=MessageSettingsRow)
async def message_settings(conn: Tx, _: Admin) -> MessageSettingsRow:
    row = await (
        await conn.execute(
            "select quiet_hours, quiet_start, quiet_end, skip_weekends, updated_at"
            " from message_setting",
            (),
        )
    ).fetchone()
    return MessageSettingsRow(**row) if row else MessageSettingsRow()


@router.put("/settings/messaging", response_model=MessageSettingsRow)
async def change_message_settings(body: MessageSettings, conn: Tx, _: Admin) -> MessageSettingsRow:
    row = await (
        await conn.execute(
            """
            insert into message_setting (org_id, quiet_hours, quiet_start, quiet_end,
                                         skip_weekends, updated_by)
            values (current_org_id(), %s, %s, %s, %s, current_user_id())
            on conflict (org_id) do update
              set quiet_hours = excluded.quiet_hours, quiet_start = excluded.quiet_start,
                  quiet_end = excluded.quiet_end, skip_weekends = excluded.skip_weekends,
                  updated_by = excluded.updated_by, updated_at = now()
            returning quiet_hours, quiet_start, quiet_end, skip_weekends, updated_at
            """,
            (body.quiet_hours, body.quiet_start, body.quiet_end, body.skip_weekends),
        )
    ).fetchone()
    assert row is not None
    return MessageSettingsRow(**row)
