"""Candidate intake and profile.

Upload a resume and get back a filled-in profile; read that profile with the
provenance of every field attached; correct or confirm what the machine got
wrong.

That last part is the loop the schema was built for. A parsed value is a
suggestion until a person accepts it, and the interface has to show the
difference, because a machine guess rendered identically to a confirmed fact is
how someone confirms a mistake without noticing.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Sequence
from typing import Annotated, Any, Protocol
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field

from ats.api.capacity import ReadTx
from ats.api.deps import Caller, Tx, require_role
from ats.api.routers.tags import TagChip
from ats.core import search, storage
from ats.core.auth import SessionContext
from ats.core.candidate_creation import InactiveCandidateSource, require_active_source
from ats.core.candidate_creation import NewCandidate as NewCandidate
from ats.core.parsing.store import profile
from ats.db import candidate_read_scope

router = APIRouter(prefix="/candidates", tags=["intake"])
reference = APIRouter(tags=["intake"])

# Who may add a candidate outright, rather than one arriving through the
# careers site or a resume upload against an existing row. Matches the
# candidate_create policy in migration 0024.
Recruiter = Annotated[SessionContext, Depends(require_role("owner", "admin", "recruiter"))]


async def _require_active_source(conn: Tx, source_id: uuid.UUID | None) -> None:
    try:
        await require_active_source(conn, source_id)
    except InactiveCandidateSource as exc:
        raise HTTPException(422, str(exc)) from None


# ---------------------------------------------------------------------------
# Shapes
# ---------------------------------------------------------------------------


class Person(BaseModel):
    id: uuid.UUID
    first_name: str | None
    last_name: str | None
    preferred_name: str | None
    headline: str | None
    current_title: str | None
    current_company: str | None
    city: str | None
    region: str | None
    country_code: str | None
    # Set once the person's data has been erased; the record is then a shell.
    redacted_at: dt.datetime | None = None


class EmailRow(BaseModel):
    id: uuid.UUID
    email: str
    is_primary: bool
    verified_at: dt.datetime | None


class PhoneRow(BaseModel):
    id: uuid.UUID
    phone: str
    is_primary: bool


class LinkRow(BaseModel):
    id: uuid.UUID
    kind: str
    url: str


class ExperienceRow(BaseModel):
    id: uuid.UUID
    company: str
    title: str | None
    location: str | None
    start_date: dt.date | None
    end_date: dt.date | None
    is_current: bool
    description: str | None
    # 'parsed' means a machine produced this and nobody has agreed yet.
    source: str
    confirmed_at: dt.datetime | None


class EducationRow(BaseModel):
    id: uuid.UUID
    institution: str
    degree: str | None
    field_of_study: str | None
    start_date: dt.date | None
    end_date: dt.date | None
    grade: str | None
    source: str
    confirmed_at: dt.datetime | None


class SkillRow(BaseModel):
    id: uuid.UUID
    name: str
    source: str
    confirmed_at: dt.datetime | None


class AnswerRow(BaseModel):
    question_id: uuid.UUID
    # As the applicant saw the question.
    prompt: str
    kind: str
    value: bool | int | float | str | list[str]
    # False when the answer misses the question's requirement; null when it sets none.
    meets_requirement: bool | None
    answered_at: dt.datetime


class ApplicationRow(BaseModel):
    application_id: uuid.UUID
    job_id: uuid.UUID
    job_title: str
    job_reference: str
    status: str
    stage_name: str | None
    # The kind of stage, for choosing an email template (0097).
    stage_kind: str | None = None
    applied_at: dt.datetime
    # Where the application came from: its source, and the tracking link or
    # campaign that brought it when there was one (0082).
    source: str | None = None
    campaign: str | None = None
    # Whether the caller may act on this application: move it, schedule its
    # interviews, make offers. Viewing it is not enough. The server enforces
    # this regardless; the flag lets the interface stop offering what would be
    # refused.
    can_manage: bool = False
    can_schedule: bool = False
    # Answers to the job's application questions, in the job's order.
    answers: list[AnswerRow] = []
    # Answers that missed a requirement: for a person to review, never a rejection.
    unmet_requirements: int = 0
    # Whether an interview is booked, or being booked, for the stage it is in, so
    # an interview stage with none can lead with scheduling one.
    stage_interview_planned: bool = False


class ParseRow(BaseModel):
    parser_name: str
    parser_version: str
    status: str
    confidence: float | None
    error: str | None
    finished_at: dt.datetime | None
    from_model: bool


class DocumentRow(BaseModel):
    id: uuid.UUID
    filename: str
    kind: str
    mime_type: str
    uploaded_at: dt.datetime
    # The candidate sent this one in themselves, through their portal.
    from_candidate: bool = False
    # Read into the profile at least once. A referral's resume is stored
    # unread (0047), and the profile offers to read it.
    is_read: bool = False


class ReferralRow(BaseModel):
    id: uuid.UUID
    job_id: uuid.UUID | None
    # Null when the caller can see the person but not the role they were referred to.
    job_title: str | None
    referred_by_name: str | None
    relationship: str | None
    note: str | None
    candidate_agreed: bool
    submitted_at: dt.datetime


class Profile(BaseModel):
    can_edit: bool = False
    can_message: bool = False
    candidate: Person
    emails: list[EmailRow]
    phones: list[PhoneRow]
    links: list[LinkRow]
    work_experience: list[ExperienceRow]
    education: list[EducationRow]
    skills: list[SkillRow]
    applications: list[ApplicationRow]
    documents: list[DocumentRow]
    latest_parse: ParseRow | None
    unconfirmed: int
    # Who in the organization vouched for this person, and for which roles.
    referrals: list[ReferralRow] = []


class _Provenanced(Protocol):
    source: str
    confirmed_at: dt.datetime | None


def _pending(rows: Sequence[_Provenanced]) -> int:
    """Rows a machine produced that nobody has agreed with yet."""
    return sum(1 for row in rows if row.source == "parsed" and row.confirmed_at is None)


async def _build_profile(conn: Tx, candidate_id: uuid.UUID) -> Profile:
    async with candidate_read_scope(conn, [candidate_id]):
        return await _build_scoped_profile(conn, candidate_id)


async def _build_scoped_profile(conn: Tx, candidate_id: uuid.UUID) -> Profile:
    raw = await profile(conn, candidate_id)

    applications = await (
        await conn.execute(
            """
            select a.id as application_id, a.job_id, j.title as job_title,
                   j.reference as job_reference, a.status::text as status,
                   s.name as stage_name, s.kind::text as stage_kind, a.applied_at,
                   cs.name as source, coalesce(l.label, att.utm_campaign) as campaign,
                   can_manage_job(a.job_id) as can_manage,
                   can_manage_job(a.job_id) as can_schedule,
                   exists (select 1 from interview i
                            where i.application_id = a.id
                              and i.status not in ('cancelled', 'no_show')
                              and (i.job_stage_id = a.current_stage_id or i.job_stage_id is null))
                     as stage_interview_planned
              from application a
              join job j on j.id = a.job_id
              left join job_stage s on s.id = a.current_stage_id
              left join candidate_source cs on cs.id = a.source_id
              left join application_attribution att on att.application_id = a.id
              left join tracking_link l on l.id = att.tracking_link_id
             where a.candidate_id = any(candidate_family(%s))
             order by a.applied_at desc
            """,
            (candidate_id,),
        )
    ).fetchall()

    answers = await (
        await conn.execute(
            """
            select ans.application_id, ans.question_id, ans.prompt, ans.kind::text as kind,
                   ans.value, ans.meets_requirement, ans.answered_at
              from application_answer ans
              join application a on a.id = ans.application_id
              left join job_question q on q.id = ans.question_id
             where a.candidate_id = any(candidate_family(%s))
             order by q.position nulls last, ans.answered_at
            """,
            (candidate_id,),
        )
    ).fetchall()
    by_application: dict[uuid.UUID, list[AnswerRow]] = {}
    for answer in answers:
        by_application.setdefault(answer.pop("application_id"), []).append(AnswerRow(**answer))

    parse = await (
        await conn.execute(
            """
            select rp.parser_name, rp.parser_version, rp.status::text as status,
                   rp.confidence, rp.error, rp.finished_at,
                   rp.model_run_id is not null as from_model
              from resume_parse rp
              join document d on d.id = rp.document_id
             where d.candidate_id = any(candidate_family(%s)) and rp.is_current
             order by rp.started_at desc
             limit 1
            """,
            (candidate_id,),
        )
    ).fetchone()

    documents = await (
        await conn.execute(
            """
            select d.id, d.filename, d.kind::text as kind, d.mime_type,
                   d.created_at as uploaded_at, d.from_candidate,
                   exists (select 1 from resume_parse p where p.document_id = d.id) as is_read
              from document d
             where d.candidate_id = any(candidate_family(%s))
             order by d.created_at desc
            """,
            (candidate_id,),
        )
    ).fetchall()

    referrals = await (
        await conn.execute(
            """
            select r.id, r.job_id, j.title as job_title, u.full_name as referred_by_name,
                   r.relationship, r.note, r.candidate_agreed, r.created_at as submitted_at
              from referral r
              left join job j on j.id = r.job_id
              left join app_user u on u.id = r.referred_by
             where r.candidate_id = any(candidate_family(%s))
             order by r.created_at desc, r.id desc
            """,
            (candidate_id,),
        )
    ).fetchall()

    experience = [ExperienceRow(**row) for row in raw["work_experience"]]
    education = [EducationRow(**row) for row in raw["education"]]
    skills = [SkillRow(**row) for row in raw["skills"]]

    access = await (
        await conn.execute("select can_access_candidate(%s,true) as can_edit", (candidate_id,))
    ).fetchone()
    return Profile(
        can_edit=bool(access and access["can_edit"]),
        can_message=bool(access and access["can_edit"]),
        candidate=Person(**raw["candidate"]),
        emails=[EmailRow(**row) for row in raw["emails"]],
        phones=[PhoneRow(**row) for row in raw["phones"]],
        links=[LinkRow(**row) for row in raw["links"]],
        work_experience=experience,
        education=education,
        skills=skills,
        applications=[
            ApplicationRow(
                **row,
                answers=by_application.get(row["application_id"], []),
                unmet_requirements=sum(
                    1
                    for answer in by_application.get(row["application_id"], [])
                    if answer.meets_requirement is False
                ),
            )
            for row in applications
        ],
        documents=[DocumentRow(**row) for row in documents],
        latest_parse=ParseRow(**parse) if parse else None,
        # What still needs a human to look at it. The number a recruiter acts on.
        unconfirmed=(_pending(experience) + _pending(education) + _pending(skills)),
        referrals=[ReferralRow(**row) for row in referrals],
    )


# ---------------------------------------------------------------------------
# Creation
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Profile
# ---------------------------------------------------------------------------


@router.get("/{candidate_id}/profile", response_model=Profile)
async def candidate_profile(candidate_id: uuid.UUID, conn: Tx, caller: Caller) -> Profile:
    """The profile, with a source on every row."""
    async with candidate_read_scope(conn, [candidate_id]):
        person = await (
            await conn.execute("select id from candidate where id = %s", (candidate_id,))
        ).fetchone()
        if person is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "No such candidate.")
        return await _build_scoped_profile(conn, candidate_id)


class ExperiencePatch(BaseModel):
    company: str | None = Field(default=None, max_length=200)
    title: str | None = Field(default=None, max_length=200)
    location: str | None = Field(default=None, max_length=200)
    start_date: dt.date | None = None
    end_date: dt.date | None = None
    is_current: bool | None = None
    description: str | None = None


class EducationPatch(BaseModel):
    institution: str | None = Field(default=None, max_length=200)
    degree: str | None = Field(default=None, max_length=200)
    field_of_study: str | None = Field(default=None, max_length=200)
    start_date: dt.date | None = None
    end_date: dt.date | None = None
    grade: str | None = Field(default=None, max_length=100)


class SkillPatch(BaseModel):
    # Absent is a confirmation, as for experience and education.
    name: str | None = Field(default=None, min_length=1, max_length=200)


class NewSkill(BaseModel):
    name: str = Field(min_length=1, max_length=200)


async def _require_write(conn: Tx, candidate_id: uuid.UUID) -> None:
    row = await (
        await conn.execute("select can_access_candidate(%s,true) as allowed", (candidate_id,))
    ).fetchone()
    if not row or not row["allowed"]:
        raise HTTPException(403, "You cannot edit this candidate.")


async def _require_view(conn: Tx, candidate_id: uuid.UUID) -> None:
    row = await (
        await conn.execute("select can_access_candidate(%s) as allowed", (candidate_id,))
    ).fetchone()
    if not row or not row["allowed"]:
        raise HTTPException(403, "You cannot view this candidate.")


@router.patch("/{candidate_id}/experience/{row_id}", response_model=Profile)
async def amend_experience(
    candidate_id: uuid.UUID,
    row_id: uuid.UUID,
    body: ExperiencePatch,
    conn: Tx,
    caller: Caller,
) -> Profile:
    """Correct a parsed role, or accept it as it stands.

    Sending no changes is a confirmation: the value was right. Sending changes
    makes it a person's value rather than a machine's, which is why the source
    moves to 'recruiter' and not merely the timestamp.
    """
    supplied = body.model_dump(exclude_unset=True)
    await _require_write(conn, candidate_id)

    if supplied:
        assignments = ", ".join(f"{name} = %s" for name in supplied)
        params: list[Any] = [*supplied.values(), row_id, candidate_id]
        updated = await (
            await conn.execute(
                f"update candidate_work_experience set {assignments}, "  # noqa: S608
                "source = 'recruiter', confirmed_at = now(), updated_at = now() "
                "where id = %s and candidate_id = %s returning id",
                params,
            )
        ).fetchone()
    else:
        updated = await (
            await conn.execute(
                "update candidate_work_experience set confirmed_at = now(),"
                " updated_at = now() where id = %s and candidate_id = %s returning id",
                (row_id, candidate_id),
            )
        ).fetchone()

    if updated is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such role on this candidate.")
    return await _build_profile(conn, candidate_id)


@router.patch("/{candidate_id}/education/{row_id}", response_model=Profile)
async def amend_education(
    candidate_id: uuid.UUID,
    row_id: uuid.UUID,
    body: EducationPatch,
    conn: Tx,
    caller: Caller,
) -> Profile:
    """Correct or confirm one extracted education row."""
    supplied = body.model_dump(exclude_unset=True)
    await _require_write(conn, candidate_id)
    if supplied:
        assignments = ", ".join(f"{name} = %s" for name in supplied)
        params: list[Any] = [*supplied.values(), row_id, candidate_id]
        updated = await (
            await conn.execute(
                f"update candidate_education set {assignments}, "  # noqa: S608
                "source = 'recruiter', confirmed_at = now(), updated_at = now() "
                "where id = %s and candidate_id = %s returning id",
                params,
            )
        ).fetchone()
    else:
        updated = await (
            await conn.execute(
                "update candidate_education set confirmed_at = now(), updated_at = now() "
                "where id = %s and candidate_id = %s returning id",
                (row_id, candidate_id),
            )
        ).fetchone()
    if updated is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such education on this candidate.")
    return await _build_profile(conn, candidate_id)


@router.patch("/{candidate_id}/skills/{row_id}", response_model=Profile)
async def amend_skill(
    candidate_id: uuid.UUID,
    row_id: uuid.UUID,
    body: SkillPatch,
    conn: Tx,
    caller: Caller,
) -> Profile:
    """Correct or confirm one extracted skill without mutating a shared skill label."""
    await _require_write(conn, candidate_id)
    if body.name is None:
        confirmed = await (
            await conn.execute(
                "update candidate_skill set confirmed_at = now() "
                "where id = %s and candidate_id = %s returning id",
                (row_id, candidate_id),
            )
        ).fetchone()
        if confirmed is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "No such skill on this candidate.")
        return await _build_profile(conn, candidate_id)
    candidate = await (
        await conn.execute("select org_id from candidate where id = %s", (candidate_id,))
    ).fetchone()
    if candidate is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such candidate.")
    skill = await (
        await conn.execute(
            "insert into skill (org_id, name) values (%s,%s) "
            "on conflict (org_id, name) do update set name = excluded.name returning id",
            (candidate["org_id"], body.name.strip()),
        )
    ).fetchone()
    assert skill is not None
    updated = await (
        await conn.execute(
            "update candidate_skill set skill_id = %s, source = 'recruiter', "
            "confirmed_at = now() where id = %s and candidate_id = %s returning id",
            (skill["id"], row_id, candidate_id),
        )
    ).fetchone()
    if updated is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such skill on this candidate.")
    return await _build_profile(conn, candidate_id)


@router.post("/{candidate_id}/confirm-all", response_model=Profile)
async def confirm_all(candidate_id: uuid.UUID, conn: Tx, caller: Caller) -> Profile:
    """Accept every parsed value nobody has looked at yet.

    The common case, once someone has read the resume alongside the extraction
    and found nothing wrong. It records agreement rather than pretending the
    values were never machine-produced: source stays 'parsed', and only
    confirmed_at moves.
    """
    await _require_write(conn, candidate_id)
    for table in ("candidate_work_experience", "candidate_education", "candidate_skill"):
        await conn.execute(
            f"update {table} set confirmed_at = now() "  # noqa: S608
            "where candidate_id = %s and source = 'parsed' and confirmed_at is null",
            (candidate_id,),
        )
    return await _build_profile(conn, candidate_id)


# ---------------------------------------------------------------------------
# Documents
# ---------------------------------------------------------------------------


# What a browser shows itself, so a CV can be read on the profile. Never HTML,
# SVG or anything else that could run script on this origin.
VIEWABLE = {"application/pdf", "image/png", "image/jpeg"}


def _disposition(kind: str, filename: str) -> str:
    """A Content-Disposition header that survives any filename, accents included."""
    filename = filename.replace("\r", "").replace("\n", "") or "document"
    plain = "".join(ch if 32 <= ord(ch) < 127 and ch not in '"\\' else "_" for ch in filename)
    return f"{kind}; filename=\"{plain}\"; filename*=UTF-8''{quote(filename, safe='')}"


@router.get("/{candidate_id}/documents/{document_id}/download")
async def download_document(
    candidate_id: uuid.UUID,
    document_id: uuid.UUID,
    conn: Tx,
    caller: Caller,
    inline: bool = False,
) -> Response:
    """The original file, not the extraction. A recruiter often wants the CV
    itself, formatting and all, alongside what was read from it.

    `inline` asks to show a PDF or an image in the page rather than save it;
    any other kind of file is still sent as a download.
    """
    doc = await (
        await conn.execute(
            # The profile lists a merged person's documents across the family,
            # so they open from it too.
            "select filename, storage_key, mime_type from document"
            " where id = %s and candidate_id = any(candidate_family(%s))",
            (document_id, candidate_id),
        )
    ).fetchone()
    # document_read RLS already filters to what this caller may see, so a
    # missing row and an unauthorized one look the same here on purpose.
    if doc is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such document.")

    store = storage.get_storage()
    data = await store.get(doc["storage_key"])
    shown = inline and doc["mime_type"] in VIEWABLE
    return Response(
        content=data,
        media_type=doc["mime_type"],
        headers={
            "Content-Disposition": _disposition(
                "inline" if shown else "attachment", doc["filename"]
            ),
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, no-store",
        },
    )


# ---------------------------------------------------------------------------
# Search
# ---------------------------------------------------------------------------


class SearchHit(BaseModel):
    candidate_id: uuid.UUID
    name: str | None
    email: str | None
    headline: str | None
    current_title: str | None
    current_company: str | None
    city: str | None
    skills: list[str]
    active_applications: int
    last_activity_at: dt.datetime | None
    # How many machine-extracted values on this profile nobody has checked.
    unreviewed: int
    rank: float
    tags: list[TagChip] = Field(default_factory=list)


class SearchResults(BaseModel):
    query: str
    total: int
    # A blank, unfiltered search stops counting 1,000 past the page; then
    # `total` is a floor and the list continues ("1,000+").
    total_capped: bool = False
    limit: int
    offset: int
    hits: list[SearchHit]


@router.get("/search", response_model=SearchResults)
async def search_candidates(
    conn: ReadTx,
    caller: Caller,
    q: str = "",
    status_filter: str | None = None,
    job_id: uuid.UUID | None = None,
    stage_id: uuid.UUID | None = None,
    source_id: uuid.UUID | None = None,
    skill: str | None = None,
    tag_id: uuid.UUID | None = None,
    unreviewed_only: bool = False,
    new_since: dt.datetime | None = None,
    limit: int = 25,
    offset: int = 0,
) -> SearchResults:
    """Search across names, emails, phones, skills, employers and institutions.

    One box rather than a field per source. A recruiter typing "stripe" does not
    want to be asked whether that is an employer or a skill.
    """
    limit = max(1, min(limit, 100))
    offset = max(0, offset)

    result = await search.search(
        conn,
        search.Filters(
            query=q,
            status=status_filter,
            job_id=job_id,
            stage_id=stage_id,
            source_id=source_id,
            skill=skill,
            tag_id=tag_id,
            unreviewed_only=unreviewed_only,
            new_since=new_since,
            limit=limit,
            offset=offset,
        ),
    )
    return SearchResults(
        query=q,
        total=result.total,
        total_capped=result.capped,
        limit=limit,
        offset=offset,
        hits=[SearchHit(**row) for row in result.rows],
    )
