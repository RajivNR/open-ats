"""Sourcing: putting people forward for the roles you were given (0144, 0145).

A sourcer is a hiring-team role, not an account role. Anyone on a job's team as
a sourcer may introduce a person to that job, whatever their account role, and
may do nothing else with it: the recruiter owns everyone from the moment they
arrive. The database functions decide who may do this; this router only says
it in words.
"""

from __future__ import annotations

import re
import uuid

import psycopg
from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field, field_validator

from ats.api.deps import Caller, Tx

router = APIRouter(prefix="/sourcing", tags=["sourcing"])

_EMAIL = re.compile(r"[^\s@]+@[^\s@]+\.[^\s@]+")


class SourceableJob(BaseModel):
    job_id: uuid.UUID
    title: str
    reference: str
    department: str | None
    is_remote: bool
    locations: list[str]


class SourcedPerson(BaseModel):
    job_id: uuid.UUID
    first_name: str = Field(min_length=1, max_length=100)
    last_name: str = Field(min_length=1, max_length=100)
    email: str = Field(min_length=3, max_length=320)
    phone: str | None = Field(default=None, max_length=50)
    linkedin_url: str | None = Field(default=None, max_length=500)
    # Why they are worth a look, for the recruiter picking them up.
    note: str | None = Field(default=None, max_length=4000)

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
        # The same rule as referrals and manual candidates: add a missing
        # scheme, refuse anything that is not http, because it becomes a link.
        text = (value or "").strip()
        if not text:
            return None
        scheme = re.match(r"([A-Za-z][A-Za-z0-9+.-]*):", text)
        if scheme is None:
            return f"https://{text}"
        if scheme.group(1).lower() not in {"http", "https"}:
            raise ValueError("Links must be http or https.")
        return text


class SourcingResult(BaseModel):
    candidate_id: uuid.UUID
    application_id: uuid.UUID
    # Already live on this role: nothing was added and their record is untouched.
    already_on_role: bool
    # Matched an existing person by email rather than creating someone new.
    known_before: bool


def _refusal(exc: psycopg.Error) -> HTTPException:
    text = str(exc).split("\n")[0]
    if isinstance(exc, psycopg.errors.InsufficientPrivilege):
        return HTTPException(403, "You are not sourcing for that role.")
    for code, status_code in (
        ("introduce_no_stage", 409),
        ("introduce_person", 422),
        ("introduce_link", 422),
    ):
        if text.startswith(code + ":"):
            return HTTPException(status_code, text.split(":", 1)[1].strip() + ".")
    raise exc


@router.get("/jobs", response_model=list[SourceableJob])
async def sourceable_jobs(conn: Tx, caller: Caller) -> list[SourceableJob]:
    """Open roles the caller is a sourcer on. Empty for everyone else."""
    rows = await (await conn.execute("select * from sourceable_jobs()")).fetchall()
    return [SourceableJob(**row) for row in rows]


@router.post("", response_model=SourcingResult, status_code=status.HTTP_201_CREATED)
async def source_person(body: SourcedPerson, conn: Tx, caller: Caller) -> SourcingResult:
    """Put someone forward for a role you source for.

    The person is matched by email. Someone already on the role is left
    exactly as they are, and an existing record is never edited.
    """
    try:
        row = await (
            await conn.execute(
                "select * from source_candidate(%s,%s,%s,%s,%s,%s,%s)",
                (
                    body.job_id,
                    body.first_name,
                    body.last_name,
                    body.email,
                    body.phone,
                    body.linkedin_url,
                    body.note,
                ),
            )
        ).fetchone()
    except psycopg.Error as exc:
        raise _refusal(exc) from None
    assert row is not None
    return SourcingResult(
        candidate_id=row["out_candidate_id"],
        application_id=row["out_application_id"],
        already_on_role=row["out_already_on_role"],
        known_before=row["out_known_before"],
    )
