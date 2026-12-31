"""Assignments: take-home tasks and timed tests (migration 0120).

The team sends one on an application, from a template or written for it; the
candidate answers from a single-use link; the team reads it and reviews it.
A reviewer sees others' reviews once their own is in, as with interview
feedback, unless they manage the job.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import secrets
import uuid
from typing import Annotated, Any, Literal

import psycopg
from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile, status
from pydantic import AwareDatetime, BaseModel, Field, field_validator

from ats.api.deps import Caller, Tx, require_role
from ats.api.routers.candidate_portal import _refusal
from ats.api.uploads import ensure_clean
from ats.config import settings
from ats.core import storage
from ats.core.auth import SessionContext, token_hash
from ats.core.careers_site import PublicOrg, brand_for_page
from ats.core.email_config import site_address
from ats.core.invites import when_label
from ats.db import Conn, unscoped_tx

router = APIRouter(prefix="/applications", tags=["assignments"])
templates = APIRouter(prefix="/assignment-templates", tags=["assignments"])
public = APIRouter(prefix="/assignments/respond", tags=["assignments"])

Admin = Annotated[SessionContext, Depends(require_role("owner", "admin"))]
Recommendation = Literal["strong_no", "no", "mixed", "yes", "strong_yes"]


class AssignmentFields(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    brief: str | None = Field(default=None, max_length=2000)
    instructions: str = Field(min_length=1, max_length=20000)
    time_limit_minutes: int | None = Field(default=None, ge=5, le=1440)

    @field_validator("title", "instructions")
    @classmethod
    def _filled(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("must not be blank")
        return value.strip()


class TemplateFields(AssignmentFields):
    due_days: int = Field(default=7, ge=1, le=30)
    is_active: bool = True


class TemplateRow(TemplateFields):
    id: uuid.UUID


class NewAssignment(AssignmentFields):
    template_id: uuid.UUID | None = None
    due_at: AwareDatetime


class Resend(BaseModel):
    due_at: AwareDatetime


class ReviewFields(BaseModel):
    recommendation: Recommendation
    notes: str | None = Field(default=None, max_length=5000)


class AssignmentReviewRow(BaseModel):
    reviewer_id: uuid.UUID
    reviewer_name: str
    recommendation: Recommendation
    notes: str | None
    updated_at: dt.datetime


class AssignmentRow(BaseModel):
    id: uuid.UUID
    title: str
    brief: str | None
    instructions: str
    time_limit_minutes: int | None
    due_at: dt.datetime
    status: Literal["sent", "started", "submitted", "expired", "cancelled"]
    sent_by_name: str | None
    created_at: dt.datetime
    started_at: dt.datetime | None
    submitted_at: dt.datetime | None
    minutes_late: int | None
    answer_text: str | None
    answer_url: str | None
    document_id: uuid.UUID | None
    document_name: str | None
    candidate_id: uuid.UUID
    can_manage: bool
    my_review: AssignmentReviewRow | None
    # Others' reviews: shown once your own is in, or when you manage the job.
    reviews: list[AssignmentReviewRow]
    reviews_hidden: int
    notice: str | None = None


class AssignmentPage(BaseModel):
    state: Literal["open", "running", "submitted", "expired", "withdrawn"]
    organization: str
    first_name: str | None
    job_title: str | None
    title: str | None
    brief: str | None
    instructions: str | None
    time_limit_minutes: int | None
    due_at: dt.datetime
    started_at: dt.datetime | None
    ends_at: dt.datetime | None
    submitted_at: dt.datetime | None
    minutes_late: int | None
    max_upload_mb: int
    brand: PublicOrg | None = None


# ---------------------------------------------------------------------------
# The team's side
# ---------------------------------------------------------------------------


async def _require_view(conn: Tx, application_id: uuid.UUID) -> bool:
    """Whether the caller may see this application, and manage its job."""
    row = await (
        await conn.execute(
            "select can_view_application(%s) as view,"
            " can_manage_assignment_application(%s) as manage",
            (application_id, application_id),
        )
    ).fetchone()
    if not row or not row["view"]:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such application.")
    return bool(row["manage"])


async def _rows(conn: Tx, caller: Caller, application_id: uuid.UUID) -> list[AssignmentRow]:
    manage = await _require_view(conn, application_id)
    rows = await (
        await conn.execute(
            """
            select s.*, a.candidate_id, u.full_name as sent_by_name, d.filename as document_name,
                   case when s.cancelled_at is not null then 'cancelled'
                        when s.submitted_at is not null then 'submitted'
                        when s.started_at is not null then 'started'
                        when s.due_at <= now() then 'expired'
                        else 'sent' end as status
              from assignment s
              join application a on a.id = s.application_id
              left join app_user u on u.id = s.sent_by
              left join document d on d.id = s.document_id
             where s.application_id = %s
             order by s.created_at desc
            """,
            (application_id,),
        )
    ).fetchall()
    reviews = await (
        await conn.execute(
            "select r.assignment_id, r.reviewer_id, coalesce(u.full_name, 'A former member')"
            " as reviewer_name, r.recommendation, r.notes, r.updated_at"
            " from assignment_review r join assignment s on s.id = r.assignment_id"
            " left join app_user u on u.id = r.reviewer_id"
            " where s.application_id = %s order by r.created_at",
            (application_id,),
        )
    ).fetchall()
    out = []
    for row in rows:
        mine = [
            AssignmentReviewRow(**r)
            for r in reviews
            if r["assignment_id"] == row["id"] and r["reviewer_id"] == caller.user_id
        ]
        others = [
            AssignmentReviewRow(**r)
            for r in reviews
            if r["assignment_id"] == row["id"] and r["reviewer_id"] != caller.user_id
        ]
        visible = manage or bool(mine)
        out.append(
            AssignmentRow(
                **{k: row[k] for k in AssignmentRow.model_fields if k in row},
                can_manage=manage,
                my_review=mine[0] if mine else None,
                reviews=others if visible else [],
                reviews_hidden=0 if visible else len(others),
            )
        )
    return out


async def _about(conn: Conn, application_id: uuid.UUID) -> dict[str, Any]:
    row = await (
        await conn.execute(
            "select o.name as org_name, o.primary_timezone as timezone, j.title as job_title,"
            " coalesce(c.preferred_name, c.first_name) as first_name"
            " from application a join job j on j.id = a.job_id"
            " join organization o on o.id = a.org_id"
            " join candidate c on c.id = canonical_candidate(a.candidate_id)"
            " where a.id = %s",
            (application_id,),
        )
    ).fetchone()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such application.")
    return dict(row)


def assignment_email(
    about: dict[str, Any], title: str, time_limit: int | None, link: str, due: dt.datetime
) -> tuple[str, str]:
    """The subject and body sending an assignment. Kept apart so the wording is testable."""
    # In the organization's time, as interview invitations are.
    due_text = when_label(due, None, about.get("timezone"))
    lines = [
        f"Hello {about.get('first_name') or 'there'},",
        "",
        f"As the next step for {about['job_title']} at {about['org_name']}, we would like you"
        f" to complete this: {title}.",
        "",
    ]
    if time_limit:
        lines += [
            f"It is a timed test: once you press Start you have {time_limit} minutes. The"
            " questions appear when you start, so open the link when you have that time free.",
            "",
        ]
    lines += [
        link,
        "",
        f"Please hand it in by {due_text}. The link is yours alone; if you need more time or"
        " anything adjusted, reply to this email.",
    ]
    return f"{about['org_name']}: {title}", "\n".join(lines)


async def _send(
    conn: Conn,
    assignment_id: uuid.UUID,
    application_id: uuid.UUID,
    title: str,
    time_limit: int | None,
    due: dt.datetime,
) -> str | None:
    """Email a fresh link. Returns why it could not be sent, if it could not."""
    base = site_address()
    if not base:
        return "Not emailed: this site has no address yet (Integrations → Email)."
    token = secrets.token_urlsafe(32)
    about = await _about(conn, application_id)
    subject, body = assignment_email(about, title, time_limit, f"{base}/assignment/{token}", due)
    sent = await (
        await conn.execute(
            "select * from assignment_link(%s, %s, %s, %s, %s)",
            (assignment_id, token_hash(token), subject, body, due),
        )
    ).fetchone()
    if sent is None:
        return "Not emailed: the candidate has no email address."
    return None


@router.get("/{application_id}/assignments", response_model=list[AssignmentRow])
async def list_assignments(
    application_id: uuid.UUID, conn: Tx, caller: Caller
) -> list[AssignmentRow]:
    return await _rows(conn, caller, application_id)


@router.post(
    "/{application_id}/assignments",
    response_model=list[AssignmentRow],
    status_code=status.HTTP_201_CREATED,
)
async def send_assignment(
    application_id: uuid.UUID, body: NewAssignment, conn: Tx, caller: Caller
) -> list[AssignmentRow]:
    if not await _require_view(conn, application_id):
        raise HTTPException(403, "Only people who manage this job send assignments.")
    created = await (
        await conn.execute(
            "insert into assignment (org_id, application_id, template_id, title, brief,"
            " instructions, time_limit_minutes, due_at, sent_by)"
            " values (%s,%s,%s,%s,%s,%s,%s,%s,%s) returning id",
            (
                caller.org_id,
                application_id,
                body.template_id,
                body.title,
                (body.brief or "").strip() or None,
                body.instructions,
                body.time_limit_minutes,
                body.due_at,
                caller.user_id,
            ),
        )
    ).fetchone()
    assert created is not None
    try:
        notice = await _send(
            conn, created["id"], application_id, body.title, body.time_limit_minutes, body.due_at
        )
    except psycopg.errors.CheckViolation as exc:
        raise HTTPException(422, str(exc).splitlines()[0]) from None
    rows = await _rows(conn, caller, application_id)
    return [r.model_copy(update={"notice": notice}) if r.id == created["id"] else r for r in rows]


async def _one(conn: Tx, application_id: uuid.UUID, assignment_id: uuid.UUID) -> dict[str, Any]:
    row = await (
        await conn.execute(
            "select * from assignment where id = %s and application_id = %s",
            (assignment_id, application_id),
        )
    ).fetchone()
    if row is None:
        raise HTTPException(404, "No such assignment.")
    return dict(row)


@router.post(
    "/{application_id}/assignments/{assignment_id}/resend", response_model=list[AssignmentRow]
)
async def resend_assignment(
    application_id: uuid.UUID, assignment_id: uuid.UUID, body: Resend, conn: Tx, caller: Caller
) -> list[AssignmentRow]:
    """A new link and a new due date. The old link stops working."""
    if not await _require_view(conn, application_id):
        raise HTTPException(403, "Only people who manage this job send assignments.")
    row = await _one(conn, application_id, assignment_id)
    try:
        notice = await _send(
            conn,
            assignment_id,
            application_id,
            row["title"],
            row["time_limit_minutes"],
            body.due_at,
        )
    except (psycopg.errors.CheckViolation, psycopg.errors.RestrictViolation) as exc:
        raise HTTPException(422, str(exc).splitlines()[0]) from None
    rows = await _rows(conn, caller, application_id)
    return [r.model_copy(update={"notice": notice}) if r.id == assignment_id else r for r in rows]


@router.post(
    "/{application_id}/assignments/{assignment_id}/cancel", response_model=list[AssignmentRow]
)
async def cancel_assignment(
    application_id: uuid.UUID, assignment_id: uuid.UUID, conn: Tx, caller: Caller
) -> list[AssignmentRow]:
    if not await _require_view(conn, application_id):
        raise HTTPException(403, "Only people who manage this job withdraw assignments.")
    row = await _one(conn, application_id, assignment_id)
    if row["submitted_at"] is not None:
        raise HTTPException(409, "This assignment has already been handed in.")
    await conn.execute(
        "update assignment set cancelled_at = now(), cancelled_by = %s"
        " where id = %s and cancelled_at is null",
        (caller.user_id, assignment_id),
    )
    return await _rows(conn, caller, application_id)


@router.put(
    "/{application_id}/assignments/{assignment_id}/review", response_model=list[AssignmentRow]
)
async def review_assignment(
    application_id: uuid.UUID,
    assignment_id: uuid.UUID,
    body: ReviewFields,
    conn: Tx,
    caller: Caller,
) -> list[AssignmentRow]:
    await _require_view(conn, application_id)
    row = await _one(conn, application_id, assignment_id)
    if row["submitted_at"] is None:
        raise HTTPException(409, "There is nothing to review until the assignment is handed in.")
    await conn.execute(
        "insert into assignment_review (org_id, assignment_id, reviewer_id, recommendation, notes)"
        " values (%s,%s,%s,%s,%s) on conflict (assignment_id, reviewer_id) do update"
        " set recommendation = excluded.recommendation, notes = excluded.notes",
        (
            caller.org_id,
            assignment_id,
            caller.user_id,
            body.recommendation,
            (body.notes or "").strip() or None,
        ),
    )
    return await _rows(conn, caller, application_id)


# ---------------------------------------------------------------------------
# Templates
# ---------------------------------------------------------------------------


@templates.get("", response_model=list[TemplateRow])
async def list_templates(conn: Tx, caller: Caller) -> list[TemplateRow]:
    rows = await (
        await conn.execute("select * from assignment_template order by is_active desc, title")
    ).fetchall()
    return [TemplateRow(**{k: row[k] for k in TemplateRow.model_fields}) for row in rows]


@templates.post("", response_model=TemplateRow, status_code=201)
async def add_template(body: TemplateFields, conn: Tx, caller: Caller, admin: Admin) -> TemplateRow:
    row = await (
        await conn.execute(
            "insert into assignment_template (org_id, title, brief, instructions,"
            " time_limit_minutes, due_days, is_active, created_by)"
            " values (%s,%s,%s,%s,%s,%s,%s,%s) returning *",
            (
                caller.org_id,
                body.title,
                (body.brief or "").strip() or None,
                body.instructions,
                body.time_limit_minutes,
                body.due_days,
                body.is_active,
                caller.user_id,
            ),
        )
    ).fetchone()
    assert row is not None
    return TemplateRow(**{k: row[k] for k in TemplateRow.model_fields})


@templates.put("/{template_id}", response_model=TemplateRow)
async def save_template(
    template_id: uuid.UUID, body: TemplateFields, conn: Tx, caller: Caller, admin: Admin
) -> TemplateRow:
    row = await (
        await conn.execute(
            "update assignment_template set title=%s, brief=%s, instructions=%s,"
            " time_limit_minutes=%s, due_days=%s, is_active=%s where id=%s returning *",
            (
                body.title,
                (body.brief or "").strip() or None,
                body.instructions,
                body.time_limit_minutes,
                body.due_days,
                body.is_active,
                template_id,
            ),
        )
    ).fetchone()
    if row is None:
        raise HTTPException(404, "No such template.")
    return TemplateRow(**{k: row[k] for k in TemplateRow.model_fields})


@templates.delete("/{template_id}", status_code=204)
async def delete_template(
    template_id: uuid.UUID, conn: Tx, caller: Caller, admin: Admin
) -> Response:
    """Assignments already sent from it keep their own copy."""
    await conn.execute("delete from assignment_template where id = %s", (template_id,))
    return Response(status_code=204)


# ---------------------------------------------------------------------------
# The candidate's page
# ---------------------------------------------------------------------------


def _token(token: str) -> str:
    if len(token) > 200:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such assignment link.")
    return token_hash(token)


async def _page(hashed: str) -> AssignmentPage:
    async with unscoped_tx() as conn:
        try:
            row = await (
                await conn.execute("select assignment_page(%s) as page", (hashed,))
            ).fetchone()
        except psycopg.errors.NoDataFound:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "No such assignment link.") from None
    assert row is not None
    page = {**row["page"], "max_upload_mb": settings().max_upload_bytes // (1024 * 1024)}
    return AssignmentPage(**page, brand=await brand_for_page("assignment", hashed))


@public.get("/{token}", response_model=AssignmentPage)
async def assignment_page(token: str) -> AssignmentPage:
    return await _page(_token(token))


@public.post("/{token}/start", response_model=AssignmentPage)
async def start_assignment(token: str) -> AssignmentPage:
    hashed = _token(token)
    async with unscoped_tx() as conn:
        try:
            await conn.execute("select assignment_start(%s)", (hashed,))
        except psycopg.Error as exc:
            raise _refusal(exc) from None
    return await _page(hashed)


@public.post("/{token}", response_model=AssignmentPage)
async def submit_assignment(
    token: str,
    answer: Annotated[str, Form(max_length=50000)] = "",
    url: Annotated[str, Form(max_length=500)] = "",
    file: Annotated[UploadFile | None, File(description="One file: code, a document.")] = None,
) -> AssignmentPage:
    """Hand in the answer. A file is checked before it is stored."""
    hashed = _token(token)
    url = url.strip()
    if url and not url.lower().startswith(("https://", "http://")):
        raise HTTPException(422, "Links start with https://.")
    async with unscoped_tx() as conn:
        state = await (
            await conn.execute("select * from assignment_link_state(%s)", (hashed,))
        ).fetchone()
    if state is None:
        raise HTTPException(404, "No such assignment link.")
    if state["state"] not in ("open", "running"):
        raise HTTPException(409, "This assignment can no longer be handed in.")

    stored: tuple[str, str, str, int, str] | None = None
    if file is not None and file.filename:
        cfg = settings()
        data = await file.read(cfg.max_upload_bytes + 1)
        if not data:
            raise HTTPException(422, "That file is empty.")
        if len(data) > cfg.max_upload_bytes:
            raise HTTPException(
                status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                f"Please keep it under {cfg.max_upload_bytes // (1024 * 1024)}MB, or share a link.",
            )
        await ensure_clean(data)
        filename = file.filename
        digest = storage.checksum(data)
        key = storage.content_key(
            f"{state['org_id']}/candidates/{state['candidate_id']}", digest, filename
        )
        content_type = await asyncio.to_thread(_content_type, data, filename)
        store = storage.get_storage()
        if not await store.exists(key):
            await store.put(key, data, content_type)
        stored = (filename, key, content_type, len(data), digest)

    async with unscoped_tx() as conn:
        try:
            await conn.execute(
                "select assignment_submit(%s, %s, %s, %s, %s, %s, %s, %s)",
                (hashed, answer, url, *(stored or (None, None, None, None, None))),
            )
        except psycopg.Error as exc:
            raise _refusal(exc) from None
    return await _page(hashed)


def _content_type(data: bytes, filename: str) -> str:
    """A type to store the file under. Code and archives are fine here, unlike CVs."""
    import mimetypes

    guessed, _ = mimetypes.guess_type(filename)
    return guessed or "application/octet-stream"
