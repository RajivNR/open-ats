"""Recruitment agencies: the hiring team's records, and the portal agencies use.

An agency recruiter is not a member of the organization. They sign in with an
emailed link, as a candidate does, and reach only what migration 0138's
functions return: the roles their agency was given, the people it submitted,
and a broad outcome for each. These routes never query candidate data for an
agency themselves.

The hiring team keeps agencies, contacts and roles through ordinary row-level
security: owners, administrators and recruiters.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import re
import secrets
import uuid
from typing import Annotated, Literal

import psycopg
from fastapi import APIRouter, Depends, File, HTTPException, Request, Response, UploadFile, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, field_validator

from ats.api.deps import Caller, Tx, cookie_kwargs, require_role
from ats.api.uploads import ensure_clean
from ats.config import settings
from ats.core import storage
from ats.core.auth import SessionContext, token_hash
from ats.core.careers_site import PublicOrg, brand_for_org
from ats.core.email_config import site_address
from ats.core.parsing.documents import validate_document
from ats.db import unscoped_tx

portal = APIRouter(prefix="/agency-portal", tags=["agency portal"])
team = APIRouter(prefix="/agencies", tags=["agencies"])

AGENCY_COOKIE = "ats_agency"
SESSION_DAYS = 7

_EMAIL = re.compile(r"[^\s@]+@[^\s@]+\.[^\s@]+")

Keeper = Annotated[SessionContext, Depends(require_role("owner", "admin", "recruiter"))]

Progress = Literal["submitted", "in_process", "hired", "not_progressing", "already_on_role"]


def _refusal(exc: psycopg.Error) -> HTTPException:
    message = str(exc).splitlines()[0].rstrip(".") + "."
    if isinstance(exc, psycopg.errors.InsufficientPrivilege):
        return HTTPException(status.HTTP_401_UNAUTHORIZED, message)
    if isinstance(exc, psycopg.errors.CheckViolation):
        return HTTPException(422, message)
    if isinstance(exc, psycopg.errors.RestrictViolation):
        return HTTPException(status.HTTP_409_CONFLICT, message)
    if isinstance(exc, psycopg.errors.TooManyRows):
        return HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, message)
    raise exc


def _cookie(value: str | None) -> dict[str, object]:
    # Sent only to the agency portal's own routes, never to the workspace's.
    if value is None:
        return {"key": AGENCY_COOKIE, "path": "/api/agency-portal"}
    return {
        **cookie_kwargs(),
        "key": AGENCY_COOKIE,
        "path": "/api/agency-portal",
        "value": value,
        "max_age": SESSION_DAYS * 24 * 3600,
    }


def _session(request: Request) -> str:
    token = request.cookies.get(AGENCY_COOKIE)
    if not token:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Sign in to the agency portal.")
    return token_hash(token)


def _email(value: str) -> str:
    value = value.strip().lower()
    if not _EMAIL.fullmatch(value):
        raise ValueError("A valid email address is required.")
    return value


def _link(value: str | None) -> str | None:
    # The value is rendered as a link on the profile: add a missing scheme and
    # refuse anything that is not http.
    text = (value or "").strip()
    if not text:
        return None
    scheme = re.match(r"([A-Za-z][A-Za-z0-9+.-]*):", text)
    if scheme is None:
        return f"https://{text}"
    if scheme.group(1).lower() not in {"http", "https"}:
        raise ValueError("Links must be http or https.")
    return text


# ---------------------------------------------------------------------------
# The portal: signing in
# ---------------------------------------------------------------------------


class LinkRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320)

    @field_validator("email")
    @classmethod
    def shaped(cls, value: str) -> str:
        return _email(value)


class LinkRequested(BaseModel):
    message: str


class AgencyPortalOrganization(BaseModel):
    name: str
    brand: PublicOrg | None = None


class LinkExchange(BaseModel):
    token: str = Field(min_length=20, max_length=200)


class AgencyJob(BaseModel):
    job_id: uuid.UUID
    title: str
    reference: str
    department: str | None
    is_remote: bool
    employment_type: str
    locations: list[str]
    description_md: str | None


class AgencySubmission(BaseModel):
    submission_id: uuid.UUID
    job_id: uuid.UUID
    job_title: str
    # Null once the person has been erased.
    candidate_name: str | None
    submitted_by: str | None
    submitted_at: dt.datetime
    progress: Progress


class AgencyOverview(BaseModel):
    organization_name: str
    organization_slug: str
    agency_name: str
    contact_name: str
    email: str
    jobs: list[AgencyJob]
    submissions: list[AgencySubmission]


async def _organization(slug: str) -> dict[str, object]:
    async with unscoped_tx() as conn:
        row = await (
            await conn.execute("select org_id, name from portal_organization(%s)", (slug,))
        ).fetchone()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No agency portal at that address.")
    return row


async def _overview(hashed: str) -> AgencyOverview:
    try:
        async with unscoped_tx() as conn:
            row = await (
                await conn.execute("select agency_overview(%s) as data", (hashed,))
            ).fetchone()
    except psycopg.Error as exc:
        raise _refusal(exc) from None
    assert row is not None
    return AgencyOverview(**row["data"])


@portal.get("/org/{slug}", response_model=AgencyPortalOrganization)
async def organization(slug: str) -> AgencyPortalOrganization:
    org = await _organization(slug)
    return AgencyPortalOrganization(
        name=str(org["name"]),
        brand=await brand_for_org(org["org_id"]),  # type: ignore[arg-type]
    )


@portal.post("/org/{slug}/sign-in", response_model=LinkRequested, status_code=202)
async def request_link(slug: str, body: LinkRequest, request: Request) -> LinkRequested:
    """Email a sign-in link if the address is an agency contact here.

    The answer never says whether it is.
    """
    org = await _organization(slug)
    base = site_address()
    if not base:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "This site cannot email sign-in links yet. Please contact the hiring team.",
        )
    token = secrets.token_urlsafe(32)
    async with unscoped_tx() as conn:
        admitted = await (
            await conn.execute(
                "select agency_request_link(%s, %s, %s, %s, %s, %s) as admitted",
                (
                    org["org_id"],
                    body.email,
                    request.client.host if request.client else None,
                    token_hash(token),
                    f"Your {org['name']} agency portal link",
                    (
                        f"Hello,\n\nUse this link to open the {org['name']} agency portal:"
                        f"\n\n{base}/agency/sign-in#{token}\n\nIt works once, for 15 minutes. "
                        "If you did not ask for it, you can ignore this email."
                    ),
                ),
            )
        ).fetchone()
    if not admitted or not admitted["admitted"]:
        raise HTTPException(429, "Too many requests. Please try again in 15 minutes.")
    return LinkRequested(
        message="If that address is registered with us as an agency contact, we have "
        "emailed it a link. It works once, for 15 minutes."
    )


@portal.post("/session", response_model=AgencyOverview)
async def start_session(body: LinkExchange) -> JSONResponse:
    """Exchange a sign-in link for an agency portal session."""
    session = secrets.token_urlsafe(32)
    try:
        async with unscoped_tx() as conn:
            await conn.execute(
                "select agency_start_session(%s, %s)", (token_hash(body.token), token_hash(session))
            )
    except psycopg.Error as exc:
        raise _refusal(exc) from None
    overview = await _overview(token_hash(session))
    response = JSONResponse(overview.model_dump(mode="json"))
    response.set_cookie(**_cookie(session))  # type: ignore[arg-type]
    return response


@portal.get("/me", response_model=AgencyOverview)
async def me(request: Request) -> AgencyOverview:
    return await _overview(_session(request))


@portal.post("/sign-out", status_code=204)
async def sign_out(request: Request) -> Response:
    token = request.cookies.get(AGENCY_COOKIE)
    if token:
        async with unscoped_tx() as conn:
            await conn.execute("select agency_sign_out(%s)", (token_hash(token),))
    response = Response(status_code=204)
    response.delete_cookie(**_cookie(None))  # type: ignore[arg-type]
    return response


# ---------------------------------------------------------------------------
# The portal: submitting someone
# ---------------------------------------------------------------------------


class NewSubmission(BaseModel):
    job_id: uuid.UUID
    first_name: str = Field(min_length=1, max_length=100)
    last_name: str = Field(min_length=1, max_length=100)
    email: str = Field(min_length=3, max_length=320)
    phone: str | None = Field(default=None, max_length=50)
    linkedin_url: str | None = Field(default=None, max_length=500)
    note: str | None = Field(default=None, max_length=4000)
    # The agency's word that the person agreed to be put forward for this role.
    # Refused when false, here and again in the database.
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
        return _email(value)

    @field_validator("linkedin_url")
    @classmethod
    def absolute_url(cls, value: str | None) -> str | None:
        return _link(value)


class Submitted(BaseModel):
    submission_id: uuid.UUID
    # False when this agency had already sent the same person for this role.
    created: bool
    # The person was already being considered for the role before this.
    already_on_role: bool
    overview: AgencyOverview


@portal.post("/submissions", response_model=Submitted, status_code=status.HTTP_201_CREATED)
async def submit(body: NewSubmission, request: Request) -> Submitted:
    """Put someone forward for a role the agency was given.

    The person is matched by email. Someone already on the role is not added
    twice and stays the organization's own; an existing record is never edited.
    """
    hashed = _session(request)
    if not body.candidate_agreed:
        raise HTTPException(
            422, "Submit someone only once they have agreed to be put forward for this role."
        )
    try:
        async with unscoped_tx() as conn:
            row = await (
                await conn.execute(
                    "select * from agency_submit(%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                    (
                        hashed,
                        body.job_id,
                        body.first_name,
                        body.last_name,
                        body.email,
                        body.phone,
                        body.linkedin_url,
                        body.note,
                        body.candidate_agreed,
                    ),
                )
            ).fetchone()
    except psycopg.Error as exc:
        raise _refusal(exc) from None
    assert row is not None
    return Submitted(
        submission_id=row["out_submission_id"],
        created=row["out_created"],
        already_on_role=row["out_already_on_role"],
        overview=await _overview(hashed),
    )


class AttachedResume(BaseModel):
    document_id: uuid.UUID
    filename: str


@portal.post(
    "/submissions/{submission_id}/resume",
    response_model=AttachedResume,
    status_code=status.HTTP_201_CREATED,
)
async def attach_resume(
    submission_id: uuid.UUID,
    request: Request,
    file: Annotated[UploadFile, File(description="Their resume.")],
) -> AttachedResume:
    """Store a resume with a submission the agency made in the last day.

    Where it is going is decided before a byte is stored. Validated and virus
    checked like any other upload, and left for the hiring team to read.
    """
    hashed = _session(request)
    try:
        async with unscoped_tx() as conn:
            target = await (
                await conn.execute(
                    "select * from agency_upload_target(%s, %s)", (hashed, submission_id)
                )
            ).fetchone()
    except psycopg.Error as exc:
        raise _refusal(exc) from None
    assert target is not None

    cfg = settings()
    data = await file.read(cfg.max_upload_bytes + 1)
    if not data:
        raise HTTPException(422, "That file is empty.")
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
        f"{target['org_id']}/candidates/{target['candidate_id']}", digest, filename
    )
    store = storage.get_storage()
    if not await store.exists(key):
        await store.put(key, data, content_type)
    try:
        async with unscoped_tx() as conn:
            row = await (
                await conn.execute(
                    "select agency_attach_resume(%s,%s,%s,%s,%s,%s,%s) as id",
                    (hashed, submission_id, filename, key, content_type, len(data), digest),
                )
            ).fetchone()
    except psycopg.Error as exc:
        raise _refusal(exc) from None
    assert row is not None
    return AttachedResume(document_id=row["id"], filename=filename)


# ---------------------------------------------------------------------------
# The hiring team: agencies, their contacts and their roles
# ---------------------------------------------------------------------------


class AgencyContact(BaseModel):
    id: uuid.UUID
    email: str
    full_name: str
    is_active: bool
    # When this contact last opened the portal; null if never.
    last_seen_at: dt.datetime | None


class AgencyRole(BaseModel):
    job_id: uuid.UUID
    title: str
    reference: str
    status: str


class Agency(BaseModel):
    id: uuid.UUID
    name: str
    terms: str | None
    is_active: bool
    contacts: list[AgencyContact]
    jobs: list[AgencyRole]
    submissions: int
    hires: int


class AgencyFields(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    terms: str | None = Field(default=None, max_length=4000)
    is_active: bool = True

    @field_validator("name")
    @classmethod
    def nonblank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Required.")
        return value.strip()


class ContactFields(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    full_name: str = Field(min_length=1, max_length=200)

    @field_validator("email")
    @classmethod
    def valid_email(cls, value: str) -> str:
        return _email(value)

    @field_validator("full_name")
    @classmethod
    def nonblank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Required.")
        return value.strip()


class ContactSwitch(BaseModel):
    is_active: bool


class AgencyJobs(BaseModel):
    job_ids: list[uuid.UUID] = Field(max_length=200)


class ReceivedSubmission(BaseModel):
    submission_id: uuid.UUID
    agency_id: uuid.UUID
    agency_name: str
    contact_name: str | None
    candidate_id: uuid.UUID
    candidate_name: str | None
    job_id: uuid.UUID
    job_title: str | None
    application_status: str | None
    stage_name: str | None
    note: str | None
    already_on_role: bool
    known_before: bool
    submitted_at: dt.datetime


class CandidateAgencySubmission(BaseModel):
    submission_id: uuid.UUID
    agency_name: str
    contact_name: str | None
    job_id: uuid.UUID
    # Null when the caller can see the person but not this role.
    job_title: str | None
    note: str | None
    already_on_role: bool
    known_before: bool
    submitted_at: dt.datetime


class Invited(BaseModel):
    email: str
    expires_at: dt.datetime


_AGENCIES = """
select a.id, a.name, a.terms, a.is_active,
       coalesce((select jsonb_agg(jsonb_build_object(
                   'id', k.id, 'email', k.email::text, 'full_name', k.full_name,
                   'is_active', k.is_active,
                   'last_seen_at', agency_contact_last_seen(k.id))
                 order by k.full_name, k.id)
                   from agency_contact k where k.agency_id = a.id), '[]'::jsonb) as contacts,
       coalesce((select jsonb_agg(jsonb_build_object(
                   'job_id', j.id, 'title', j.title, 'reference', j.reference,
                   'status', j.status::text) order by j.title, j.reference)
                   from agency_job aj join job j on j.id = aj.job_id
                  where aj.agency_id = a.id), '[]'::jsonb) as jobs,
       (select count(*) from agency_submission s where s.agency_id = a.id) as submissions,
       (select count(*) from agency_submission s join application p on p.id = s.application_id
         where s.agency_id = a.id and p.status = 'hired') as hires
  from agency a
"""


async def _agency(conn: Tx, agency_id: uuid.UUID) -> Agency:
    row = await (await conn.execute(_AGENCIES + " where a.id = %s", (agency_id,))).fetchone()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such agency.")
    return Agency(**row)


@team.get("", response_model=list[Agency])
async def agencies(conn: Tx, caller: Caller, _keeper: Keeper) -> list[Agency]:
    rows = await (
        await conn.execute(_AGENCIES + " order by a.is_active desc, lower(a.name), a.id")
    ).fetchall()
    return [Agency(**row) for row in rows]


@team.post("", response_model=Agency, status_code=status.HTTP_201_CREATED)
async def add_agency(body: AgencyFields, conn: Tx, caller: Caller, _keeper: Keeper) -> Agency:
    try:
        async with conn.transaction():
            row = await (
                await conn.execute(
                    "insert into agency (org_id, name, terms, is_active, created_by)"
                    " values (current_org_id(), %s, %s, %s, %s) returning id",
                    (body.name, (body.terms or "").strip() or None, body.is_active, caller.user_id),
                )
            ).fetchone()
    except psycopg.errors.UniqueViolation:
        raise HTTPException(409, "There is already an agency with that name.") from None
    assert row is not None
    return await _agency(conn, row["id"])


@team.put("/{agency_id}", response_model=Agency)
async def change_agency(
    agency_id: uuid.UUID, body: AgencyFields, conn: Tx, caller: Caller, _keeper: Keeper
) -> Agency:
    try:
        async with conn.transaction():
            await conn.execute(
                "update agency set name=%s, terms=%s, is_active=%s, updated_at=now() where id=%s",
                (body.name, (body.terms or "").strip() or None, body.is_active, agency_id),
            )
    except psycopg.errors.UniqueViolation:
        raise HTTPException(409, "There is already an agency with that name.") from None
    return await _agency(conn, agency_id)


@team.post("/{agency_id}/contacts", response_model=Agency, status_code=status.HTTP_201_CREATED)
async def add_contact(
    agency_id: uuid.UUID, body: ContactFields, conn: Tx, caller: Caller, _keeper: Keeper
) -> Agency:
    await _agency(conn, agency_id)
    try:
        async with conn.transaction():
            await conn.execute(
                "insert into agency_contact (org_id, agency_id, email, full_name, created_by)"
                " values (current_org_id(), %s, %s, %s, %s)",
                (agency_id, body.email, body.full_name, caller.user_id),
            )
    except psycopg.errors.UniqueViolation:
        raise HTTPException(
            409, "That address is already a contact, here or at another agency."
        ) from None
    return await _agency(conn, agency_id)


@team.put("/{agency_id}/contacts/{contact_id}", response_model=Agency)
async def switch_contact(
    agency_id: uuid.UUID,
    contact_id: uuid.UUID,
    body: ContactSwitch,
    conn: Tx,
    caller: Caller,
    _keeper: Keeper,
) -> Agency:
    """Switch a contact off or on. Off ends their portal access at once."""
    await conn.execute(
        "update agency_contact set is_active=%s where id=%s and agency_id=%s",
        (body.is_active, contact_id, agency_id),
    )
    return await _agency(conn, agency_id)


@team.post("/{agency_id}/contacts/{contact_id}/invite", response_model=Invited)
async def invite_contact(
    agency_id: uuid.UUID, contact_id: uuid.UUID, conn: Tx, caller: Caller, _keeper: Keeper
) -> Invited:
    """Email a contact a link that opens the portal, good for three days."""
    base = site_address()
    if not base:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "This site cannot email links yet: its address is not set (Integrations → Email).",
        )
    about = await (
        await conn.execute(
            "select o.name as org, o.slug::text as slug, k.full_name, a.name as agency"
            "  from organization o, agency_contact k join agency a on a.id = k.agency_id"
            " where o.id = current_org_id() and k.id = %s and k.agency_id = %s",
            (contact_id, agency_id),
        )
    ).fetchone()
    if about is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such contact.")
    token = secrets.token_urlsafe(32)
    body = "\n".join([
        f"Hello {about['full_name']},",
        "",
        f"{about['org']} has invited {about['agency']} to its agency portal, where you can see"
        " the roles you are working on, put people forward and follow what became of them:",
        f"{base}/agency/sign-in#{token}",
        "",
        "The link works once, for 3 days. After that, ask for a new one at"
        f" {base}/agency/{about['slug']}",
    ])
    try:
        async with conn.transaction():
            row = await (
                await conn.execute(
                    "select * from agency_invite(%s, %s, %s, %s)",
                    (contact_id, token_hash(token), f"{about['org']} agency portal", body),
                )
            ).fetchone()
    except psycopg.errors.InsufficientPrivilege as exc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(exc).splitlines()[0] + ".") from None
    except psycopg.errors.RestrictViolation:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "That contact is switched off, or its agency is."
        ) from None
    assert row is not None
    return Invited(email=row["email"], expires_at=row["expires_at"])


@team.put("/{agency_id}/jobs", response_model=Agency)
async def set_jobs(
    agency_id: uuid.UUID, body: AgencyJobs, conn: Tx, caller: Caller, _keeper: Keeper
) -> Agency:
    """Set the roles an agency works on. Each needs the caller to manage that role."""
    await _agency(conn, agency_id)
    wanted = list(dict.fromkeys(body.job_ids))
    try:
        async with conn.transaction():
            await conn.execute(
                "delete from agency_job where agency_id=%s and not (job_id = any(%s))",
                (agency_id, wanted),
            )
            await conn.execute(
                "insert into agency_job (org_id, agency_id, job_id, added_by)"
                " select current_org_id(), %s, j, %s from unnest(%s::uuid[]) as j"
                " on conflict do nothing",
                (agency_id, caller.user_id, wanted),
            )
    except (psycopg.errors.InsufficientPrivilege, psycopg.errors.ForeignKeyViolation):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "You can give an agency only roles you manage."
        ) from None
    return await _agency(conn, agency_id)


@team.get("/submissions", response_model=list[ReceivedSubmission])
async def received(conn: Tx, caller: Caller) -> list[ReceivedSubmission]:
    """Agency submissions for people the caller can see, newest first."""
    rows = await (
        await conn.execute(
            """
            select s.id as submission_id, s.agency_id, x.agency_name, x.contact_name,
                   canonical_candidate(s.candidate_id) as candidate_id,
                   nullif(trim(concat_ws(' ', c.first_name, c.last_name)), '') as candidate_name,
                   s.job_id, j.title as job_title,
                   a.status::text as application_status, st.name as stage_name,
                   s.note, s.already_on_role, s.known_before, s.created_at as submitted_at
              from agency_submission s
              join lateral candidate_agency_submissions(s.candidate_id) x
                on x.submission_id = s.id
              left join candidate c on c.id = canonical_candidate(s.candidate_id)
              left join job j on j.id = s.job_id
              left join application a on a.id = s.application_id
              left join job_stage st on st.id = a.current_stage_id
             order by s.created_at desc, s.id desc
             limit 500
            """
        )
    ).fetchall()
    return [ReceivedSubmission(**row) for row in rows]


candidates = APIRouter(tags=["agencies"])


@candidates.get(
    "/candidates/{candidate_id}/agency-submissions",
    response_model=list[CandidateAgencySubmission],
)
async def for_candidate(
    candidate_id: uuid.UUID, conn: Tx, caller: Caller
) -> list[CandidateAgencySubmission]:
    """Which agencies put this person forward, for anyone who can see them."""
    rows = await (
        await conn.execute(
            "select * from candidate_agency_submissions(%s)", (candidate_id,)
        )
    ).fetchall()
    return [CandidateAgencySubmission(**row) for row in rows]
