"""The candidate portal: following applications, interviews and offers without an account.

A candidate asks for a sign-in link on the careers site, or the hiring team
creates one from the candidate's profile. The link starts a portal session held
in its own cookie, sent only to /api/portal. Migrations 0054 and 0062 decide
what a session reaches and what it may change; these routes never query
candidate data themselves.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import re
import secrets
import uuid
from typing import Annotated, Literal

import psycopg
from fastapi import APIRouter, File, Form, HTTPException, Request, Response, UploadFile, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, field_validator, model_validator

from ats.api.deps import Caller, Tx, cookie_kwargs
from ats.api.routers.offer_signing import (
    Answered,
    DeclineFields,
    OfferToSign,
    SignFields,
    decline_letter,
    letter_document,
    sign_letter,
    view_letter,
)
from ats.api.uploads import ensure_clean
from ats.config import settings
from ats.core import storage
from ats.core.auth import token_hash
from ats.core.careers_site import PublicOrg, brand_for_org, brand_for_page
from ats.core.email_config import site_address
from ats.core.parsing.documents import validate_document
from ats.core.recordings import consent_statement
from ats.db import Conn, unscoped_tx

router = APIRouter(prefix="/portal", tags=["candidate portal"])
team = APIRouter(tags=["candidate portal"])

PORTAL_COOKIE = "ats_portal"
SESSION_DAYS = 7


def _refusal(exc: psycopg.Error) -> HTTPException:
    message = str(exc).splitlines()[0].rstrip(".") + "."
    if isinstance(exc, psycopg.errors.InsufficientPrivilege):
        return HTTPException(status.HTTP_401_UNAUTHORIZED, message)
    if isinstance(exc, psycopg.errors.NoDataFound):
        return HTTPException(status.HTTP_404_NOT_FOUND, message)
    if isinstance(exc, psycopg.errors.CheckViolation):
        return HTTPException(422, message)
    if isinstance(exc, psycopg.errors.RestrictViolation):
        return HTTPException(status.HTTP_409_CONFLICT, message)
    if isinstance(exc, psycopg.errors.TooManyRows):
        return HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, message)
    raise exc


def _cookie(value: str | None) -> dict[str, object]:
    base = {**cookie_kwargs(), "key": PORTAL_COOKIE, "path": "/api/portal"}
    if value is None:
        return {"key": PORTAL_COOKIE, "path": "/api/portal"}
    return {**base, "value": value, "max_age": SESSION_DAYS * 24 * 3600}


def _session(request: Request) -> str:
    token = request.cookies.get(PORTAL_COOKIE)
    if not token:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Sign in to the candidate portal.")
    return token_hash(token)


# ---------------------------------------------------------------------------
# Signing in
# ---------------------------------------------------------------------------


class LinkRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320)

    @field_validator("email")
    @classmethod
    def shaped(cls, value: str) -> str:
        value = value.strip().lower()
        if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", value):
            raise ValueError("Enter the email address you applied with.")
        return value


class LinkRequested(BaseModel):
    message: str


class PortalOrganization(BaseModel):
    name: str
    brand: PublicOrg | None = None


@router.get("/org/{slug}", response_model=PortalOrganization)
async def organization(slug: str) -> PortalOrganization:
    async with unscoped_tx() as conn:
        row = await (
            await conn.execute("select org_id, name from portal_organization(%s)", (slug,))
        ).fetchone()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No candidate portal at that address.")
    return PortalOrganization(name=row["name"], brand=await brand_for_org(row["org_id"]))


@router.post("/org/{slug}/sign-in", response_model=LinkRequested, status_code=202)
async def request_link(slug: str, body: LinkRequest, request: Request) -> LinkRequested:
    """Email a sign-in link if the address applied here. The answer never says whether it did."""
    async with unscoped_tx() as conn:
        org = await (
            await conn.execute("select org_id, name from portal_organization(%s)", (slug,))
        ).fetchone()
    if org is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No candidate portal at that address.")
    if not site_address():
        # A link with no site in it opens nothing; better to say so than to send it.
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "This site cannot email sign-in links yet. Please contact the hiring team.",
        )
    token = secrets.token_urlsafe(32)
    url = site_address() + "/portal/sign-in#" + token
    async with unscoped_tx() as conn:
        admitted = await (
            await conn.execute(
                "select portal_request_link(%s, %s, %s, %s, %s, %s) as admitted",
                (
                    org["org_id"],
                    body.email,
                    request.client.host if request.client else None,
                    token_hash(token),
                    f"Your {org['name']} candidate portal link",
                    (
                        f"Hello,\n\nUse this link to see your applications with {org['name']}:"
                        f"\n\n{url}\n\nIt works once, for 15 minutes. If you did not ask for it, "
                        "you can ignore this email."
                    ),
                ),
            )
        ).fetchone()
    if not admitted or not admitted["admitted"]:
        raise HTTPException(429, "Too many requests. Please try again in 15 minutes.")
    return LinkRequested(
        message="If that address has applied to us, we have emailed it a link. "
        "It works once, for 15 minutes."
    )


class LinkExchange(BaseModel):
    token: str = Field(min_length=20, max_length=200)


class PortalApplication(BaseModel):
    application_id: uuid.UUID
    job_title: str
    applied_at: dt.datetime
    # A candidate's view: Under review, Interviewing, Offer made, Offer accepted,
    # Offer declined, Hired, Not progressing or Withdrawn. Never an internal stage.
    status: str
    can_withdraw: bool
    # While the application is open (0096): the stage in the organization's
    # words for candidates, what happens there, how long it usually takes and
    # since when, and the steps of this job's process in order.
    stage_label: str | None = None
    stage_explanation: str | None = None
    typical_days: int | None = None
    stage_since: dt.datetime | None = None
    steps: list[str] = []
    step_now: str | None = None


class PortalRecording(BaseModel):
    """The team asked whether this interview may be recorded (migration 0090)."""

    # False once the organization stopped recording interviews: an earlier
    # answer still shows, but agreeing is no longer offered.
    asked: bool
    granted: bool | None
    answered_at: dt.datetime | None
    retention_days: int
    panel_sharing: bool
    transcripts: bool = False
    statement: str = ""

    @model_validator(mode="after")
    def worded(self) -> PortalRecording:
        self.statement = consent_statement(
            self.retention_days, self.panel_sharing, self.transcripts
        )
        return self


class PortalPanelMember(BaseModel):
    name: str | None
    job_title: str | None


class PortalAdjustment(BaseModel):
    id: uuid.UUID
    kinds: list[str]
    note: str | None
    requested_at: dt.datetime
    acknowledged_at: dt.datetime | None
    response_note: str | None


class PortalLoop(BaseModel):
    """The interview day a session belongs to."""

    id: uuid.UUID
    title: str
    position: int | None


class PortalInterview(BaseModel):
    interview_id: uuid.UUID
    job_title: str
    title: str
    kind: str
    starts_at: dt.datetime
    ends_at: dt.datetime | None
    timezone: str | None
    location: str | None
    video_url: str | None
    # True when the team offered self-scheduling and the notice period has not
    # passed: the candidate picks another time themselves rather than asking.
    can_choose_time: bool
    reschedule_asked_at: dt.datetime | None
    recording: PortalRecording | None = None
    # Preparing for it (0094): whom they meet, what to prepare, what they asked for.
    prep_notes: str | None = None
    panel: list[PortalPanelMember] = []
    adjustments: list[PortalAdjustment] = []
    loop: PortalLoop | None = None


class PortalDocumentRequest(BaseModel):
    request_id: uuid.UUID
    label: str
    note: str | None
    kind: str
    job_title: str | None
    requested_at: dt.datetime
    due_at: dt.datetime | None


class PortalDocument(BaseModel):
    filename: str
    kind: str
    uploaded_at: dt.datetime


class PortalMessage(BaseModel):
    direction: Literal["inbound", "outbound"]
    subject: str | None
    body: str
    job_title: str | None
    at: dt.datetime


class PortalOffer(BaseModel):
    letter_id: uuid.UUID
    job_title: str
    status: Literal["sent", "signed", "declined"]
    sent_at: dt.datetime
    expires_at: dt.datetime
    signed_at: dt.datetime | None
    declined_at: dt.datetime | None


class PortalDataRequest(BaseModel):
    kind: str
    status: str
    received_at: dt.datetime
    due_at: dt.datetime


class WithdrawalReason(BaseModel):
    id: uuid.UUID
    label: str
    requires_note: bool


class PortalOnboardingTask(BaseModel):
    id: uuid.UUID
    title: str
    due_date: dt.date | None
    done: bool


class PortalOnboarding(BaseModel):
    """A new hire getting ready to start (0095)."""

    onboarding_id: uuid.UUID
    job_title: str
    start_date: dt.date | None
    first_day_notes: str | None
    welcome_note: str | None
    tasks: list[PortalOnboardingTask]


class PortalAssignment(BaseModel):
    id: uuid.UUID
    title: str
    job_title: str
    due_at: dt.datetime
    time_limit_minutes: int | None
    submitted_at: dt.datetime | None
    # False once it is handed in, or past its date without being started.
    can_open: bool


class Overview(BaseModel):
    email: str
    organization_name: str
    brand: PublicOrg | None = None
    name: str | None
    applications: list[PortalApplication]
    interviews: list[PortalInterview]
    offers: list[PortalOffer]
    # Whether the candidate agreed to be kept on file for other roles.
    keep_on_file: bool
    data_requests: list[PortalDataRequest]
    withdrawal_reasons: list[WithdrawalReason]
    # Documents the team is waiting for, and what this person has sent.
    document_requests: list[PortalDocumentRequest]
    documents: list[PortalDocument]
    onboarding: list[PortalOnboarding] = []
    # Correspondence both ways, so a reply has its question next to it.
    messages: list[PortalMessage]
    # False when there is no application to write about yet.
    can_write: bool
    # Take-home tasks and timed tests (0120): waiting for them, or handed in.
    assignments: list[PortalAssignment] = []


async def _overview(hashed: str) -> Overview:
    try:
        async with unscoped_tx() as conn:
            row = await (
                await conn.execute("select portal_overview(%s) as data", (hashed,))
            ).fetchone()
    except psycopg.Error as exc:
        raise _refusal(exc) from None
    assert row is not None
    return Overview(**row["data"], brand=await brand_for_page("portal", hashed))


@router.post("/session", response_model=Overview)
async def start_session(body: LinkExchange) -> JSONResponse:
    """Exchange a sign-in link for a portal session."""
    session = secrets.token_urlsafe(32)
    try:
        async with unscoped_tx() as conn:
            await conn.execute(
                "select * from portal_start_session(%s, %s)",
                (token_hash(body.token), token_hash(session)),
            )
    except psycopg.Error as exc:
        raise _refusal(exc) from None
    overview = await _overview(token_hash(session))
    response = JSONResponse(overview.model_dump(mode="json"))
    response.set_cookie(**_cookie(session))  # type: ignore[arg-type]
    return response


@router.get("/me", response_model=Overview)
async def me(request: Request) -> Overview:
    return await _overview(_session(request))


@router.post("/sign-out", status_code=204)
async def sign_out(request: Request) -> Response:
    token = request.cookies.get(PORTAL_COOKIE)
    if token:
        async with unscoped_tx() as conn:
            await conn.execute("select portal_sign_out(%s)", (token_hash(token),))
    response = Response(status_code=204)
    response.delete_cookie(**_cookie(None))  # type: ignore[arg-type]
    return response


# ---------------------------------------------------------------------------
# What a candidate may do
# ---------------------------------------------------------------------------


class PortalWithdrawal(BaseModel):
    reason_code_id: uuid.UUID
    note: str | None = Field(default=None, max_length=2000)


@router.post("/applications/{application_id}/withdraw", response_model=Overview)
async def withdraw(application_id: uuid.UUID, body: PortalWithdrawal, request: Request) -> Overview:
    hashed = _session(request)
    try:
        async with unscoped_tx() as conn:
            await conn.execute(
                "select portal_withdraw(%s, %s, %s, %s)",
                (hashed, application_id, body.reason_code_id, body.note),
            )
    except psycopg.Error as exc:
        raise _refusal(exc) from None
    return await _overview(hashed)


class PortalDataRequestKind(BaseModel):
    kind: Literal["access", "erasure"]


@router.post("/data-requests", response_model=Overview)
async def request_data(body: PortalDataRequestKind, request: Request) -> Overview:
    """Ask for a copy of one's data, or for it to be deleted. The organization handles it."""
    hashed = _session(request)
    try:
        async with unscoped_tx() as conn:
            await conn.execute("select portal_request_data(%s, %s)", (hashed, body.kind))
    except psycopg.Error as exc:
        raise _refusal(exc) from None
    return await _overview(hashed)


class KeepOnFile(BaseModel):
    keep: bool


@router.put("/keep-on-file", response_model=Overview)
async def keep_on_file(body: KeepOnFile, request: Request) -> Overview:
    hashed = _session(request)
    try:
        async with unscoped_tx() as conn:
            await conn.execute(
                "select portal_keep_on_file(%s, %s, %s, %s)",
                (
                    hashed,
                    body.keep,
                    request.client.host if request.client else None,
                    request.headers.get("user-agent"),
                ),
            )
    except psycopg.Error as exc:
        raise _refusal(exc) from None
    return await _overview(hashed)


# What a candidate may send of their own accord. An offer letter and a signed
# offer are the organization's own documents, so they are not on the list.
CandidateDocumentKind = Literal[
    "resume", "cover_letter", "portfolio", "transcript", "right_to_work", "reference", "other"
]


@router.post("/documents", response_model=Overview)
async def upload_document(
    request: Request,
    file: Annotated[UploadFile, File(description="The document to send.")],
    request_id: Annotated[uuid.UUID | None, Form()] = None,
    kind: Annotated[CandidateDocumentKind | None, Form()] = None,
) -> Overview:
    """Send in a document: one the team asked for, or one the candidate offers.

    Where it is going is decided before a byte is stored, so a file nobody can
    receive is never written. The kind of an asked-for document is the kind that
    was asked for, whatever this call says.
    """
    hashed = _session(request)
    try:
        async with unscoped_tx() as conn:
            target = await (
                await conn.execute(
                    "select * from portal_upload_target(%s, %s)", (hashed, request_id)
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
            f"Please keep it under {cfg.max_upload_bytes // (1024 * 1024)}MB.",
        )
    try:
        content_type = await asyncio.to_thread(validate_document, data, file.filename or "")
    except (ValueError, UnicodeError) as exc:
        raise HTTPException(415, str(exc)) from None
    await ensure_clean(data)

    filename = file.filename or "document"
    digest = storage.checksum(data)
    key = storage.content_key(
        f"{target['org_id']}/candidates/{target['candidate_id']}", digest, filename
    )
    store = storage.get_storage()
    if not await store.exists(key):
        await store.put(key, data, content_type)

    try:
        async with unscoped_tx() as conn:
            await conn.execute(
                "select portal_attach_document(%s, %s, %s, %s, %s, %s, %s, %s)",
                (hashed, request_id, kind, filename, key, content_type, len(data), digest),
            )
    except psycopg.Error as exc:
        raise _refusal(exc) from None
    return await _overview(hashed)


class PortalMessageToSend(BaseModel):
    body: str = Field(min_length=1, max_length=5000)


@router.post("/applications/{application_id}/messages", response_model=Overview)
async def send_message(
    application_id: uuid.UUID, body: PortalMessageToSend, request: Request
) -> Overview:
    """Write to the hiring team. It arrives as correspondence on the application,
    and leaves whoever is responsible for the job a follow-up.
    """
    hashed = _session(request)
    try:
        async with unscoped_tx() as conn:
            await conn.execute(
                "select portal_send_message(%s, %s, %s)", (hashed, application_id, body.body)
            )
    except psycopg.Error as exc:
        raise _refusal(exc) from None
    return await _overview(hashed)


class SchedulingLink(BaseModel):
    url: str


@router.post("/interviews/{interview_id}/scheduling-link", response_model=SchedulingLink)
async def scheduling_link(interview_id: uuid.UUID, request: Request) -> SchedulingLink:
    """A fresh link to the self-scheduling page for an interview that offers it.

    The emailed link stops working, the same as when the team reissues one: the
    token itself was never stored, only its hash, so there is nothing to hand back.
    """
    token = secrets.token_urlsafe(32)
    try:
        async with unscoped_tx() as conn:
            row = await (
                await conn.execute(
                    "select portal_scheduling_link(%s, %s, %s) as issued",
                    (_session(request), interview_id, token_hash(token)),
                )
            ).fetchone()
    except psycopg.Error as exc:
        raise _refusal(exc) from None
    if row is None or not row["issued"]:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "This interview cannot be moved from here. Ask the team for a different time.",
        )
    return SchedulingLink(url=site_address() + "/schedule/" + token)


class RescheduleRequest(BaseModel):
    note: str | None = Field(default=None, max_length=2000)


class RecordingAnswer(BaseModel):
    granted: bool


@router.post("/interviews/{interview_id}/recording-consent", response_model=Overview)
async def answer_recording(
    interview_id: uuid.UUID, body: RecordingAnswer, request: Request
) -> Overview:
    """The candidate's own answer, logged as consent with the words they were shown.
    No deletes any recording of the interview already made."""
    hashed = _session(request)
    try:
        async with unscoped_tx() as conn:
            setting = await (
                await conn.execute("select * from portal_recording_setting(%s)", (hashed,))
            ).fetchone()
            assert setting is not None
            await conn.execute(
                "select portal_recording_consent(%s, %s, %s, %s, %s, %s, %s)",
                (
                    hashed,
                    interview_id,
                    body.granted,
                    consent_statement(
                        setting["retention_days"], setting["panel_sharing"],
                        setting["transcripts"],
                    ),
                    request.client.host if request.client else None,
                    request.headers.get("user-agent"),
                    setting["transcripts"],
                ),
            )
    except psycopg.Error as exc:
        if isinstance(exc, psycopg.errors.CheckViolation):
            raise HTTPException(409, str(exc).splitlines()[0].rstrip(".") + ".") from None
        raise _refusal(exc) from None
    return await _overview(hashed)


AdjustmentKind = Literal[
    "step_free_access", "extra_time", "captions", "sign_language", "quiet_room", "breaks",
    "screen_reader", "other",
]


class AdjustmentRequest(BaseModel):
    kinds: list[AdjustmentKind] = Field(min_length=1, max_length=8)
    note: str | None = Field(default=None, max_length=2000)


@router.post("/interviews/{interview_id}/adjustments", response_model=Overview)
async def ask_adjustment(
    interview_id: uuid.UUID, body: AdjustmentRequest, request: Request
) -> Overview:
    """Ask for something that would help at the interview. The team is told,
    and acknowledges it before the day."""
    hashed = _session(request)
    kinds = list(dict.fromkeys(body.kinds))
    if "other" in kinds and not (body.note or "").strip():
        raise HTTPException(422, "Say what you need.")
    try:
        async with unscoped_tx() as conn:
            await conn.execute(
                "select portal_request_adjustment(%s, %s, %s, %s, %s)",
                (hashed, interview_id, kinds, body.note, site_address() or ""),
            )
    except psycopg.Error as exc:
        raise _refusal(exc) from None
    return await _overview(hashed)


@router.post("/onboarding/tasks/{task_id}/done", response_model=Overview)
async def finish_onboarding_task(task_id: uuid.UUID, request: Request) -> Overview:
    """The new hire ticks off one of their own items."""
    hashed = _session(request)
    try:
        async with unscoped_tx() as conn:
            await conn.execute("select portal_finish_onboarding_task(%s, %s)", (hashed, task_id))
    except psycopg.Error as exc:
        raise _refusal(exc) from None
    return await _overview(hashed)


class AssignmentLink(BaseModel):
    url: str


@router.post("/assignments/{assignment_id}/link", response_model=AssignmentLink)
async def assignment_link(assignment_id: uuid.UUID, request: Request) -> AssignmentLink:
    """A link of the portal's own to an assignment. The emailed one keeps working."""
    token = secrets.token_urlsafe(32)
    try:
        async with unscoped_tx() as conn:
            await conn.execute(
                "select portal_open_assignment(%s, %s, %s)",
                (_session(request), assignment_id, token_hash(token)),
            )
    except psycopg.Error as exc:
        raise _refusal(exc) from None
    return AssignmentLink(url=site_address() + "/assignment/" + token)


@router.post("/interviews/{interview_id}/reschedule", response_model=Overview)
async def ask_reschedule(
    interview_id: uuid.UUID, body: RescheduleRequest, request: Request
) -> Overview:
    """Ask for a different time. Nothing moves until a person answers."""
    hashed = _session(request)
    try:
        async with unscoped_tx() as conn:
            await conn.execute(
                "select portal_ask_reschedule(%s, %s, %s)", (hashed, interview_id, body.note)
            )
    except psycopg.Error as exc:
        raise _refusal(exc) from None
    return await _overview(hashed)


async def _letter_hash(request: Request, letter_id: uuid.UUID) -> str:
    try:
        async with unscoped_tx() as conn:
            row = await (
                await conn.execute(
                    "select portal_letter(%s, %s) as hash", (_session(request), letter_id)
                )
            ).fetchone()
    except psycopg.Error as exc:
        raise _refusal(exc) from None
    assert row is not None
    return str(row["hash"])


@router.post("/offers/{letter_id}/view", response_model=OfferToSign)
async def view_offer(letter_id: uuid.UUID, request: Request) -> OfferToSign:
    return await view_letter(await _letter_hash(request, letter_id))


@router.post("/offers/{letter_id}/document")
async def offer_document(letter_id: uuid.UUID, request: Request, signed: bool = False) -> Response:
    return await letter_document(await _letter_hash(request, letter_id), signed)


@router.post("/offers/{letter_id}/sign", response_model=Answered)
async def sign_offer(letter_id: uuid.UUID, body: SignFields, request: Request) -> Answered:
    return await sign_letter(await _letter_hash(request, letter_id), body, request)


@router.post("/offers/{letter_id}/decline", response_model=Answered)
async def decline_offer(letter_id: uuid.UUID, body: DeclineFields, request: Request) -> Answered:
    return await decline_letter(await _letter_hash(request, letter_id), body, request)


# ---------------------------------------------------------------------------
# The hiring team
# ---------------------------------------------------------------------------


class PortalLink(BaseModel):
    url: str
    email: str
    expires_at: dt.datetime


class DocumentRequestRow(BaseModel):
    id: uuid.UUID
    kind: str
    label: str
    note: str | None
    application_id: uuid.UUID | None
    job_title: str | None
    requested_by_name: str | None
    requested_at: dt.datetime
    due_at: dt.datetime | None
    fulfilled_at: dt.datetime | None
    cancelled_at: dt.datetime | None
    document_id: uuid.UUID | None
    filename: str | None
    # The email that told the candidate: queued, sent, failed or expired; null
    # when there was no address to write to.
    notice_status: str | None = None
    notice_sent_at: dt.datetime | None = None


class NewDocumentRequest(BaseModel):
    kind: CandidateDocumentKind
    label: str = Field(min_length=1, max_length=200)
    note: str | None = Field(default=None, max_length=1000)
    application_id: uuid.UUID | None = None
    due_at: dt.datetime | None = None


REQUEST_ROWS = """
    select r.id, r.kind::text as kind, r.label, r.note, r.application_id, j.title as job_title,
           u.full_name as requested_by_name, r.requested_at, r.due_at, r.fulfilled_at,
           r.cancelled_at, r.document_id, d.filename,
           m.status as notice_status, m.sent_at as notice_sent_at
      from document_request r
      left join system_email m on m.id = r.notice_email_id
      left join application a on a.id = r.application_id
      left join job j on j.id = a.job_id
      left join app_user u on u.id = r.requested_by
      left join document d on d.id = r.document_id
     where r.candidate_id = any(candidate_family(%s))
     order by r.requested_at desc, r.id desc
"""


@team.get("/candidates/{candidate_id}/document-requests", response_model=list[DocumentRequestRow])
async def list_document_requests(
    candidate_id: uuid.UUID, conn: Tx, caller: Caller
) -> list[DocumentRequestRow]:
    rows = await (await conn.execute(REQUEST_ROWS, (candidate_id,))).fetchall()
    return [DocumentRequestRow(**row) for row in rows]


# As long as a link the team hands out by hand: long enough to find the file,
# short enough that an old email is not a way in.
REQUEST_LINK_DAYS = 3


async def _email_the_request(
    conn: Conn, request_id: uuid.UUID, candidate_id: uuid.UUID, body: NewDocumentRequest
) -> None:
    about = await (
        await conn.execute(
            "select o.name as org_name, o.slug, coalesce(c.preferred_name, c.first_name) as name"
            "  from organization o, candidate c"
            " where o.id = current_org_id() and c.id = canonical_candidate(%s)",
            (candidate_id,),
        )
    ).fetchone()
    # Without the site's address the link in the email would open nothing, so
    # the request stands and waits in the portal, unannounced.
    if about is None or not site_address():
        return
    base = site_address()
    token = secrets.token_urlsafe(32)
    lines = [
        f"Hello {about['name'] or 'there'},",
        "",
        f"{about['org_name']} has asked you for a document: {body.label.strip()}.",
    ]
    if body.note and body.note.strip():
        lines += ["", body.note.strip()]
    if body.due_at:
        lines += ["", f"Please send it by {body.due_at.day} {body.due_at:%B %Y}."]
    lines += [
        "",
        "Send it from your candidate portal:",
        f"{base}/portal/sign-in#{token}",
        "",
        f"The link works once, for {REQUEST_LINK_DAYS} days. If it has run out, ask for a new one"
        f" at {base}/careers/{about['slug']}/portal",
    ]
    await conn.execute(
        "select * from document_request_notice("
        "%s, %s, %s, %s, now() + make_interval(hours => 24 * %s))",
        (
            request_id,
            token_hash(token),
            f"{about['org_name']} has asked you for a document",
            "\n".join(lines),
            REQUEST_LINK_DAYS,
        ),
    )


@team.post(
    "/candidates/{candidate_id}/document-requests",
    response_model=list[DocumentRequestRow],
    status_code=status.HTTP_201_CREATED,
)
async def ask_for_document(
    candidate_id: uuid.UUID, body: NewDocumentRequest, conn: Tx, caller: Caller
) -> list[DocumentRequestRow]:
    """Ask the candidate for a document, and email them that it was asked for.

    They send it from the portal; nobody else can fulfil the request on their
    behalf. The email carries a single-use link into the portal and leaves
    through the outbox, so it is sent only once mail is set up.
    """
    try:
        created = await conn.execute(
            "insert into document_request (org_id, candidate_id, application_id, kind, label,"
            " note, due_at, requested_by) values (%s, canonical_candidate(%s), %s, %s, %s, %s,"
            " %s, %s) returning id",
            (
                caller.org_id,
                candidate_id,
                body.application_id,
                body.kind,
                body.label.strip(),
                body.note,
                body.due_at,
                caller.user_id,
            ),
        )
        request = await created.fetchone()
        assert request is not None
        await _email_the_request(conn, request["id"], candidate_id, body)
    except psycopg.errors.InsufficientPrivilege:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "You cannot see this candidate.") from None
    except psycopg.errors.NotNullViolation:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such candidate.") from None
    return await list_document_requests(candidate_id, conn, caller)


@team.post(
    "/candidates/{candidate_id}/document-requests/{request_id}/cancel",
    response_model=list[DocumentRequestRow],
)
async def withdraw_document_request(
    candidate_id: uuid.UUID, request_id: uuid.UUID, conn: Tx, caller: Caller
) -> list[DocumentRequestRow]:
    """Stop asking. A request already fulfilled stays as it is."""
    done = await conn.execute(
        "update document_request set cancelled_at = now(), cancelled_by = %s"
        " where id = %s and candidate_id = any(candidate_family(%s))"
        " and fulfilled_at is null and cancelled_at is null",
        (caller.user_id, request_id, candidate_id),
    )
    if done.rowcount == 0:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No open request of that id.")
    return await list_document_requests(candidate_id, conn, caller)


@team.post("/candidates/{candidate_id}/portal-link", response_model=PortalLink)
async def portal_link(candidate_id: uuid.UUID, conn: Tx, caller: Caller) -> PortalLink:
    """A single-use portal sign-in link to share with the candidate, valid for three days."""
    token = secrets.token_urlsafe(32)
    try:
        async with conn.transaction():
            row = await (
                await conn.execute(
                    "select * from portal_link_for_candidate(%s, %s)",
                    (candidate_id, token_hash(token)),
                )
            ).fetchone()
    except psycopg.errors.InsufficientPrivilege as exc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(exc).splitlines()[0] + ".") from None
    except psycopg.Error as exc:
        raise _refusal(exc) from None
    assert row is not None
    return PortalLink(
        url=site_address() + "/portal/sign-in#" + token,
        email=row["email"],
        expires_at=row["expires_at"],
    )


class PortalLinkEmailed(BaseModel):
    email: str
    expires_at: dt.datetime


@team.post("/candidates/{candidate_id}/portal-link/email", response_model=PortalLinkEmailed)
async def email_portal_link(
    candidate_id: uuid.UUID, conn: Tx, caller: Caller
) -> PortalLinkEmailed:
    """Email the candidate the same single-use link, rather than hand it to the team."""
    base = site_address()
    if not base:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "This site cannot email links yet: its address is not set (Integrations → Email)."
            " Copy a link instead.",
        )
    about = await (
        await conn.execute(
            "select o.name as org, o.slug, coalesce(c.preferred_name, c.first_name) as name"
            "  from organization o, candidate c"
            " where o.id = current_org_id() and c.id = canonical_candidate(%s)",
            (candidate_id,),
        )
    ).fetchone()
    if about is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such candidate.")
    token = secrets.token_urlsafe(32)
    body = "\n".join([
        f"Hello {about['name'] or 'there'},",
        "",
        f"{about['org']} has sent you a link to your candidate portal, where you can follow"
        " your applications, interviews and offers, and send documents:",
        f"{base}/portal/sign-in#{token}",
        "",
        "The link works once, for 3 days. If it has run out, ask for a new one at"
        f" {base}/careers/{about['slug']}/portal",
    ])
    try:
        async with conn.transaction():
            row = await (
                await conn.execute(
                    "select * from portal_link_email(%s, %s, %s, %s)",
                    (
                        candidate_id,
                        token_hash(token),
                        f"Your {about['org']} candidate portal",
                        body,
                    ),
                )
            ).fetchone()
    except psycopg.errors.InsufficientPrivilege as exc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(exc).splitlines()[0] + ".") from None
    except psycopg.Error as exc:
        raise _refusal(exc) from None
    assert row is not None
    return PortalLinkEmailed(email=row["email"], expires_at=row["expires_at"])
