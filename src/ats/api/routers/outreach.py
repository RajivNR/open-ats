"""Outreach sequences: a few emails to someone who has not applied (migration 0080).

Owners, administrators and recruiters write sequences and start people on
them. Each step goes from the person who started it, through the ordinary
outbox; the worker sends them (ats.core.outreach). A sequence stops by itself
when the person replies, opts out, applies or is erased, and the team can
stop it at any time. The person contacted stops the emails from a link in
every one of them.
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Annotated

import psycopg
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field, field_validator, model_validator

from ats.api.deps import Caller, Tx, require_role
from ats.api.routers.candidate_portal import _refusal
from ats.core.auth import SessionContext, token_hash
from ats.core.careers_site import PublicOrg, brand_for_page
from ats.core.outreach import PLACEHOLDERS, unknown_placeholders, uses_job
from ats.db import unscoped_tx

router = APIRouter(prefix="/outreach", tags=["outreach"])
candidate_outreach = APIRouter(prefix="/candidates", tags=["outreach"])
public = APIRouter(prefix="/outreach/stop", tags=["outreach"])

Runner = Annotated[SessionContext, Depends(require_role("owner", "admin", "recruiter"))]
TAKEN = "Another sequence already has that name."


class OutreachStepInput(BaseModel):
    wait_days: int = Field(default=0, ge=0, le=60)
    subject: str = Field(min_length=1, max_length=300)
    body: str = Field(min_length=1, max_length=10_000)

    @model_validator(mode="after")
    def known_placeholders(self) -> OutreachStepInput:
        unknown = unknown_placeholders(self.subject + "\n" + self.body)
        if unknown:
            names = ", ".join("{{" + name + "}}" for name in unknown)
            allowed = ", ".join("{{" + name + "}}" for name in PLACEHOLDERS)
            raise ValueError(f"Nothing fills {names}. Use {allowed}.")
        return self


class OutreachSequenceInput(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=1000)
    is_active: bool = True
    steps: list[OutreachStepInput] = Field(min_length=1, max_length=10)

    @field_validator("name")
    @classmethod
    def tidy(cls, value: str) -> str:
        value = " ".join(value.split())
        if not value:
            raise ValueError("A sequence needs a name.")
        return value


class OutreachStepRow(BaseModel):
    position: int
    wait_days: int
    subject: str
    body: str


class OutreachSequenceRow(BaseModel):
    id: uuid.UUID
    name: str
    description: str | None
    is_active: bool
    # Whether any step names the role, so starting someone needs a job.
    names_job: bool
    active_people: int
    steps: list[OutreachStepRow]


class OutreachEnrollmentRow(BaseModel):
    id: uuid.UUID
    candidate_id: uuid.UUID
    candidate_name: str
    sequence_id: uuid.UUID
    sequence_name: str
    job_title: str | None
    sender_name: str | None
    # active, finished or stopped.
    status: str
    stop_reason: str | None
    emails_sent: int
    steps: int
    next_send_at: dt.datetime | None
    started_at: dt.datetime
    ended_at: dt.datetime | None


class CandidateOutreach(BaseModel):
    # Why this person cannot be started on a sequence, if they cannot.
    blocked: str | None
    enrollments: list[OutreachEnrollmentRow]


class StartOutreach(BaseModel):
    sequence_id: uuid.UUID
    job_id: uuid.UUID | None = None


class OutreachStopPage(BaseModel):
    organization: str
    brand: PublicOrg | None = None
    stopped: bool


NAME = (
    "case when c.redacted_at is not null then 'Removed candidate'"
    " else coalesce(nullif(trim(concat_ws(' ', coalesce(c.preferred_name, c.first_name),"
    " c.last_name)), ''), 'Unnamed candidate') end"
)

ENROLLMENTS = f"""
    select e.id, e.candidate_id, {NAME} as candidate_name, e.sequence_id,
           s.name::text as sequence_name, j.title as job_title, u.full_name as sender_name,
           e.status, e.stop_reason,
           (select count(*) from outreach_send x where x.enrollment_id = e.id)::int as emails_sent,
           (select count(*) from outreach_step z where z.sequence_id = e.sequence_id)::int as steps,
           e.next_send_at, e.started_at, e.ended_at
      from outreach_enrollment e
      join outreach_sequence s on s.id = e.sequence_id
      join candidate c on c.id = e.candidate_id
      left join job j on j.id = e.job_id
      left join app_user u on u.id = e.sender_id
"""


# ---------------------------------------------------------------------------
# Sequences
# ---------------------------------------------------------------------------


async def _sequences(conn: Tx, sequence_id: uuid.UUID | None = None) -> list[OutreachSequenceRow]:
    rows = await (
        await conn.execute(
            """
            select s.id, s.name::text as name, s.description, s.is_active,
                   (select count(*) from outreach_enrollment e
                     where e.sequence_id = s.id and e.status = 'active')::int as active_people
              from outreach_sequence s
             where %(id)s::uuid is null or s.id = %(id)s::uuid
             order by s.is_active desc, s.name
            """,
            {"id": sequence_id},
        )
    ).fetchall()
    steps = await (
        await conn.execute(
            "select sequence_id, position, wait_days, subject, body from outreach_step"
            " order by sequence_id, position"
        )
    ).fetchall()
    built = []
    for row in rows:
        mine = [
            OutreachStepRow(**{k: v for k, v in s.items() if k != "sequence_id"})
            for s in steps
            if s["sequence_id"] == row["id"]
        ]
        built.append(
            OutreachSequenceRow(
                **row, steps=mine, names_job=any(uses_job(s.subject + s.body) for s in mine)
            )
        )
    return built


async def _write_steps(
    conn: Tx, org_id: uuid.UUID, sequence_id: uuid.UUID, steps: list[OutreachStepInput]
) -> None:
    await conn.execute("delete from outreach_step where sequence_id = %s", (sequence_id,))
    for position, step in enumerate(steps):
        await conn.execute(
            "insert into outreach_step (org_id, sequence_id, position, wait_days, subject, body)"
            " values (%s,%s,%s,%s,%s,%s)",
            (
                org_id,
                sequence_id,
                position,
                step.wait_days,
                step.subject.strip(),
                step.body.strip(),
            ),
        )


@router.get("/sequences", response_model=list[OutreachSequenceRow])
async def list_sequences(conn: Tx, caller: Caller, runner: Runner) -> list[OutreachSequenceRow]:
    return await _sequences(conn)


@router.post("/sequences", response_model=OutreachSequenceRow, status_code=status.HTTP_201_CREATED)
async def create_sequence(
    body: OutreachSequenceInput, conn: Tx, caller: Caller, runner: Runner
) -> OutreachSequenceRow:
    try:
        async with conn.transaction():
            row = await (
                await conn.execute(
                    "insert into outreach_sequence (org_id, name, description, is_active,"
                    " created_by) values (%s,%s,%s,%s,%s) returning id",
                    (
                        caller.org_id,
                        body.name,
                        (body.description or "").strip() or None,
                        body.is_active,
                        caller.user_id,
                    ),
                )
            ).fetchone()
    except psycopg.errors.UniqueViolation:
        raise HTTPException(status.HTTP_409_CONFLICT, TAKEN) from None
    assert row is not None
    await _write_steps(conn, caller.org_id, row["id"], body.steps)
    return (await _sequences(conn, row["id"]))[0]


@router.put("/sequences/{sequence_id}", response_model=OutreachSequenceRow)
async def replace_sequence(
    sequence_id: uuid.UUID, body: OutreachSequenceInput, conn: Tx, caller: Caller, runner: Runner
) -> OutreachSequenceRow:
    """Change a sequence. People already on it get the new wording for emails not yet sent."""
    try:
        async with conn.transaction():
            changed = await conn.execute(
                "update outreach_sequence set name = %s, description = %s, is_active = %s"
                " where id = %s",
                (body.name, (body.description or "").strip() or None, body.is_active, sequence_id),
            )
    except psycopg.errors.UniqueViolation:
        raise HTTPException(status.HTTP_409_CONFLICT, TAKEN) from None
    if changed.rowcount == 0:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such sequence.")
    await _write_steps(conn, caller.org_id, sequence_id, body.steps)
    return (await _sequences(conn, sequence_id))[0]


@router.delete("/sequences/{sequence_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_sequence(
    sequence_id: uuid.UUID, conn: Tx, caller: Caller, runner: Runner
) -> Response:
    """Delete a sequence nobody has been started on; one that has been used is switched off."""
    used = await (
        await conn.execute(
            "select 1 from outreach_enrollment where sequence_id = %s limit 1", (sequence_id,)
        )
    ).fetchone()
    if used is not None:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "People have been sent this sequence, so it is kept. Switch it off instead.",
        )
    deleted = await conn.execute("delete from outreach_sequence where id = %s", (sequence_id,))
    if deleted.rowcount == 0:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such sequence.")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ---------------------------------------------------------------------------
# People
# ---------------------------------------------------------------------------


@router.get("/enrollments", response_model=list[OutreachEnrollmentRow])
async def list_enrollments(
    conn: Tx, caller: Caller, runner: Runner, active_only: bool = True
) -> list[OutreachEnrollmentRow]:
    rows = await (
        await conn.execute(
            ENROLLMENTS + " where (%s is false or e.status = 'active')"
            " order by e.status = 'active' desc, e.next_send_at nulls last, e.started_at desc"
            " limit 500",
            (active_only,),
        )
    ).fetchall()
    return [OutreachEnrollmentRow(**row) for row in rows]


@router.post("/enrollments/{enrollment_id}/stop", response_model=OutreachEnrollmentRow)
async def stop_enrollment(
    enrollment_id: uuid.UUID, conn: Tx, caller: Caller, runner: Runner
) -> OutreachEnrollmentRow:
    stopped = await conn.execute(
        "update outreach_enrollment set status = 'stopped', stop_reason = 'stopped_by_team',"
        " ended_at = now(), stopped_by = %s where id = %s and status = 'active'",
        (caller.user_id, enrollment_id),
    )
    if stopped.rowcount == 0:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such sequence in progress.")
    row = await (await conn.execute(ENROLLMENTS + " where e.id = %s", (enrollment_id,))).fetchone()
    assert row is not None
    return OutreachEnrollmentRow(**row)


async def _candidate_outreach(conn: Tx, candidate_id: uuid.UUID) -> CandidateOutreach:
    seen = await (
        await conn.execute(
            "select exists(select 1 from candidate where id = %s) as known,"
            " outreach_blocked(%s) as blocked",
            (candidate_id, candidate_id),
        )
    ).fetchone()
    if not seen or not seen["known"]:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such candidate.")
    rows = await (
        await conn.execute(
            ENROLLMENTS + " where e.candidate_id = any(candidate_family(%s))"
            " order by e.started_at desc",
            (candidate_id,),
        )
    ).fetchall()
    return CandidateOutreach(
        blocked=seen["blocked"], enrollments=[OutreachEnrollmentRow(**row) for row in rows]
    )


@candidate_outreach.get("/{candidate_id}/outreach", response_model=CandidateOutreach)
async def candidate_outreach_state(
    candidate_id: uuid.UUID, conn: Tx, caller: Caller
) -> CandidateOutreach:
    return await _candidate_outreach(conn, candidate_id)


@candidate_outreach.post(
    "/{candidate_id}/outreach",
    response_model=CandidateOutreach,
    status_code=status.HTTP_201_CREATED,
)
async def start_outreach(
    candidate_id: uuid.UUID, body: StartOutreach, conn: Tx, caller: Caller, runner: Runner
) -> CandidateOutreach:
    """Start someone on a sequence. The first email goes after the first step's wait."""
    sequence = await _sequences(conn, body.sequence_id)
    if not sequence:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such sequence.")
    if sequence[0].names_job and body.job_id is None:
        raise HTTPException(422, "This sequence names the role. Choose the job it is about.")
    if (
        body.job_id is not None
        and (
            await (await conn.execute("select 1 from job where id = %s", (body.job_id,))).fetchone()
        )
        is None
    ):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such job.")
    access = await (
        await conn.execute("select can_access_candidate(%s, true) as allowed", (candidate_id,))
    ).fetchone()
    if not access or not access["allowed"]:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "You cannot change this candidate.")
    # Outreach is for people who have not applied: someone being interviewed, or
    # already hired, is not sent "we came across your profile".
    engaged = await (
        await conn.execute(
            "select a.status::text as status, j.title from application a"
            " join job j on j.id = a.job_id"
            " where a.candidate_id = any(candidate_family(%s))"
            "   and a.status in ('active', 'on_hold', 'hired')"
            " order by a.status = 'hired' desc, a.applied_at desc limit 1",
            (candidate_id,),
        )
    ).fetchone()
    if engaged:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"They were hired as {engaged['title']}."
            if engaged["status"] == "hired"
            else f"They are already in the hiring process for {engaged['title']}.",
        )
    try:
        async with conn.transaction():
            await conn.execute(
                "insert into outreach_enrollment (org_id, sequence_id, candidate_id, job_id,"
                " sender_id) values (%s,%s,canonical_candidate(%s),%s,%s)",
                (caller.org_id, body.sequence_id, candidate_id, body.job_id, caller.user_id),
            )
    except psycopg.errors.UniqueViolation:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "They are already in a sequence. Stop that one first."
        ) from None
    except psycopg.errors.CheckViolation as exc:
        raise HTTPException(422, str(exc).splitlines()[0].rstrip(".") + ".") from None
    return await _candidate_outreach(conn, candidate_id)


# ---------------------------------------------------------------------------
# The person contacted
# ---------------------------------------------------------------------------


def _token(token: str) -> str:
    if len(token) > 200:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such link.")
    return token_hash(token)


async def _stop_page(hashed: str) -> OutreachStopPage:
    async with unscoped_tx() as conn:
        try:
            row = await (
                await conn.execute("select outreach_stop_page(%s) as page", (hashed,))
            ).fetchone()
        except psycopg.errors.NoDataFound:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "No such link.") from None
    assert row is not None
    return OutreachStopPage(**row["page"], brand=await brand_for_page("outreach", hashed))


@public.get("/{token}", response_model=OutreachStopPage)
async def stop_page(token: str) -> OutreachStopPage:
    return await _stop_page(_token(token))


@public.post("/{token}", response_model=OutreachStopPage)
async def stop_emails(token: str, request: Request) -> OutreachStopPage:
    hashed = _token(token)
    async with unscoped_tx() as conn:
        try:
            await conn.execute(
                "select outreach_stop(%s, %s, %s)",
                (
                    hashed,
                    request.client.host if request.client else None,
                    request.headers.get("user-agent", ""),
                ),
            )
        except psycopg.Error as exc:
            raise _refusal(exc) from None
    return await _stop_page(hashed)
