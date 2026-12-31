"""Employee referrals.

Any member can refer someone they know for an open role: a recruiter, an
interviewer, or an employee invited with the 'limited' role for exactly this.
Most of those members cannot create candidates or read them afterwards, so the
work happens in database functions (migration 0047) whose outputs are narrow on
purpose. A referrer learns whether their referral is waiting, being worked,
hired or not progressing, and nothing about why.

The hiring team reads referrals through ordinary row-level security: the ones
for candidates they can already see.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import re
import uuid
from typing import Annotated, Literal

import psycopg
from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from pydantic import BaseModel, Field, field_validator

from ats.api.deps import Caller, Tx, require_role
from ats.api.uploads import ensure_clean
from ats.config import settings
from ats.core import storage
from ats.core.auth import SessionContext
from ats.core.parsing.documents import validate_document

router = APIRouter(prefix="/referrals", tags=["referrals"])

Reviewer = Annotated[
    SessionContext, Depends(require_role("owner", "admin", "recruiter", "hiring_manager"))
]

_EMAIL = re.compile(r"[^\s@]+@[^\s@]+\.[^\s@]+")

Progress = Literal["submitted", "in_process", "hired", "not_progressing"]


class ReferableJob(BaseModel):
    job_id: uuid.UUID
    title: str
    reference: str
    department: str | None
    is_remote: bool
    employment_type: str
    locations: list[str]
    # There is a post on the careers site to read and pass on.
    is_published: bool
    opened_at: dt.datetime | None


class NewReferral(BaseModel):
    job_id: uuid.UUID
    first_name: str = Field(min_length=1, max_length=100)
    last_name: str = Field(min_length=1, max_length=100)
    email: str = Field(min_length=3, max_length=320)
    phone: str | None = Field(default=None, max_length=50)
    linkedin_url: str | None = Field(default=None, max_length=500)
    relationship: str | None = Field(default=None, max_length=200)
    note: str | None = Field(default=None, max_length=4000)
    # The referrer's word that the person knows and agreed. Refused when false,
    # here and again in the database.
    candidate_agreed: bool

    @field_validator("first_name", "last_name")
    @classmethod
    def nonblank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Required.")
        return value.strip()

    @field_validator("email")
    @classmethod
    def valid_email(cls, value: str) -> str:
        value = value.strip().lower()
        if not _EMAIL.fullmatch(value):
            raise ValueError("A valid email address is required.")
        return value

    @field_validator("linkedin_url")
    @classmethod
    def absolute_url(cls, value: str | None) -> str | None:
        # Same rule as manual candidate creation: add a missing scheme, refuse
        # anything that is not http, because the value is rendered as a link.
        text = (value or "").strip()
        if not text:
            return None
        scheme = re.match(r"([A-Za-z][A-Za-z0-9+.-]*):", text)
        if scheme is None:
            return f"https://{text}"
        if scheme.group(1).lower() not in {"http", "https"}:
            raise ValueError("Links must be http or https.")
        return text


class SubmittedReferral(BaseModel):
    referral_id: uuid.UUID
    # True when this member had already referred the same person to this role.
    already_referred: bool


class MyReferral(BaseModel):
    referral_id: uuid.UUID
    job_id: uuid.UUID
    job_title: str
    candidate_name: str | None
    submitted_at: dt.datetime
    progress: Progress


class ReceivedReferral(BaseModel):
    referral_id: uuid.UUID
    candidate_id: uuid.UUID
    candidate_name: str | None
    job_id: uuid.UUID | None
    # Null when the caller can see the person but not this role.
    job_title: str | None
    application_status: str | None
    stage_name: str | None
    referred_by_name: str | None
    relationship: str | None
    note: str | None
    candidate_agreed: bool
    submitted_at: dt.datetime


class AttachedResume(BaseModel):
    document_id: uuid.UUID
    filename: str


def _refusal(exc: psycopg.Error) -> HTTPException:
    text = str(exc).split("\n")[0]
    if isinstance(exc, psycopg.errors.InsufficientPrivilege):
        return HTTPException(403, "Only a member of this organization can refer someone.")
    for code, status_code in (
        ("referral_job_closed", 409),
        ("referral_attach", 409),
        ("referral_person", 422),
        ("referral_agreement", 422),
        ("referral_link", 422),
    ):
        if text.startswith(code + ":"):
            return HTTPException(status_code, text.split(":", 1)[1].strip() + ".")
    raise exc


@router.get("/jobs", response_model=list[ReferableJob])
async def referable_jobs(conn: Tx, caller: Caller) -> list[ReferableJob]:
    """Open roles a member can refer someone to."""
    rows = await (await conn.execute("select * from referable_jobs()")).fetchall()
    return [ReferableJob(**row) for row in rows]


@router.post("", response_model=SubmittedReferral, status_code=status.HTTP_201_CREATED)
async def submit_referral(body: NewReferral, conn: Tx, caller: Caller) -> SubmittedReferral:
    """Refer someone for a role.

    The person is matched by email. Someone already on the role's pipeline is
    not added twice, and an existing record is never edited by a referral.
    """
    if not body.candidate_agreed:
        raise HTTPException(422, "Refer someone only once they have agreed to it.")
    try:
        row = await (
            await conn.execute(
                "select * from submit_referral(%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                (
                    body.job_id,
                    body.first_name,
                    body.last_name,
                    body.email,
                    body.phone,
                    body.linkedin_url,
                    body.relationship,
                    body.note,
                    body.candidate_agreed,
                ),
            )
        ).fetchone()
    except psycopg.Error as exc:
        raise _refusal(exc) from None
    assert row is not None
    return SubmittedReferral(
        referral_id=row["out_referral_id"], already_referred=not row["out_created"]
    )


@router.post(
    "/{referral_id}/resume", response_model=AttachedResume, status_code=status.HTTP_201_CREATED
)
async def attach_resume(
    referral_id: uuid.UUID,
    conn: Tx,
    caller: Caller,
    file: Annotated[UploadFile, File(description="Their resume, if you have it.")],
) -> AttachedResume:
    """Store a resume with a referral the caller made today.

    Validated like any other upload, stored against the person, and left for
    the hiring team to read. It is not parsed here: see migration 0047.
    """
    cfg = settings()
    referral = await (
        await conn.execute(
            "select candidate_id from referral where id=%s and referred_by=%s",
            (referral_id, caller.user_id),
        )
    ).fetchone()
    if referral is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such referral.")

    data = await file.read(cfg.max_upload_bytes + 1)
    if not data:
        raise HTTPException(422, "The file is empty.")
    if len(data) > cfg.max_upload_bytes:
        raise HTTPException(
            status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            f"Resumes are limited to {cfg.max_upload_bytes // (1024 * 1024)}MB.",
        )
    try:
        content_type = await asyncio.to_thread(validate_document, data, file.filename or "")
    except (ValueError, UnicodeError) as exc:
        raise HTTPException(415, str(exc)) from None
    await ensure_clean(data)

    filename = file.filename or "resume"
    digest = storage.checksum(data)
    key = storage.content_key(
        f"{caller.org_id}/candidates/{referral['candidate_id']}", digest, filename
    )
    try:
        row = await (
            await conn.execute(
                "select attach_referral_resume(%s,%s,%s,%s,%s,%s) as id",
                (referral_id, filename, key, content_type, len(data), digest),
            )
        ).fetchone()
    except psycopg.Error as exc:
        raise _refusal(exc) from None
    assert row is not None
    # Written after the database accepted it, so a refused attachment leaves no
    # file behind. A failed commit can still strand one; the key is
    # content-addressed, so a retry reuses it rather than adding another.
    store = storage.get_storage()
    if not await store.exists(key):
        await store.put(key, data, content_type)
    return AttachedResume(document_id=row["id"], filename=filename)


@router.get("/mine", response_model=list[MyReferral])
async def my_referrals(conn: Tx, caller: Caller) -> list[MyReferral]:
    """The caller's referrals and how each is going, in the broadest terms."""
    rows = await (await conn.execute("select * from my_referrals()")).fetchall()
    return [MyReferral(**row) for row in rows]


@router.get("", response_model=list[ReceivedReferral])
async def received_referrals(
    conn: Tx, caller: Caller, _reviewer: Reviewer
) -> list[ReceivedReferral]:
    """Referrals for people the caller can see, newest first."""
    rows = await (
        await conn.execute(
            """
            select r.id as referral_id, canonical_candidate(r.candidate_id) as candidate_id,
                   nullif(trim(concat_ws(' ', c.first_name, c.last_name)), '')
                     as candidate_name,
                   r.job_id, j.title as job_title,
                   a.status::text as application_status, s.name as stage_name,
                   u.full_name as referred_by_name, r.relationship, r.note,
                   r.candidate_agreed, r.created_at as submitted_at
              from referral r
              left join candidate c on c.id = canonical_candidate(r.candidate_id)
              left join job j on j.id = r.job_id
              left join application a on a.id = r.application_id
              left join job_stage s on s.id = a.current_stage_id
              left join app_user u on u.id = r.referred_by
             where can_access_candidate(r.candidate_id)
             order by r.created_at desc, r.id desc
             limit 500
            """
        )
    ).fetchall()
    return [ReceivedReferral(**row) for row in rows]
