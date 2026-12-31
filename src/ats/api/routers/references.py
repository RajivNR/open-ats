"""Reference checks: asking referees about a candidate (migration 0078).

The hiring team asks for references on an application. They enter referees
themselves, ask the candidate to name them in the portal, or both. Each
referee is emailed a single-use link to a short form whose questions the
organization sets in Settings, and answers it or declines. Answers come back
as they were asked, with a follow-up for whoever asked, and only people who
manage the job read them.

Referees and candidates reach the database only through functions that check
their link or portal session first; these routes never query their data.
"""

from __future__ import annotations

import datetime as dt
import re
import secrets
import uuid
from typing import Annotated, Any, Literal

import psycopg
from fastapi import APIRouter, Depends, HTTPException, Request, status
from psycopg.types.json import Jsonb
from pydantic import AwareDatetime, BaseModel, Field, field_validator, model_validator

from ats.api.deps import Caller, Tx, require_role
from ats.api.routers.candidate_portal import _refusal, _session
from ats.core.auth import SessionContext, token_hash
from ats.core.careers_site import PublicOrg, brand_for_page
from ats.core.email_config import site_address
from ats.db import Conn, unscoped_tx

router = APIRouter(prefix="/applications", tags=["references"])
questions = APIRouter(prefix="/settings/reference-questions", tags=["references"])
public = APIRouter(prefix="/references/respond", tags=["references"])
portal = APIRouter(prefix="/portal/references", tags=["references"])

Admin = Annotated[SessionContext, Depends(require_role("owner", "admin"))]

# Long enough for a busy referee; short enough that an old email is not a way in.
REFEREE_LINK_DAYS = 14
CANDIDATE_LINK_DAYS = 3
_EMAIL = re.compile(r"[^\s@]+@[^\s@]+\.[^\s@]+")


def _date(value: dt.datetime) -> str:
    return f"{value.day} {value:%B %Y}"


# ---------------------------------------------------------------------------
# Shapes
# ---------------------------------------------------------------------------


class NewReferee(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    email: str = Field(min_length=3, max_length=320)
    relationship: str | None = Field(default=None, max_length=200)
    organization: str | None = Field(default=None, max_length=200)

    @field_validator("name")
    @classmethod
    def named(cls, value: str) -> str:
        value = " ".join(value.split())
        if not value:
            raise ValueError("Give the referee's name.")
        return value

    @field_validator("email")
    @classmethod
    def shaped(cls, value: str) -> str:
        value = value.strip().lower()
        if not _EMAIL.fullmatch(value):
            raise ValueError("Enter the referee's email address.")
        return value


class NewReferenceRequest(BaseModel):
    wanted: int = Field(default=2, ge=1, le=5)
    note: str | None = Field(default=None, max_length=1000)
    due_at: AwareDatetime | None = None
    # Email the candidate a portal link to name referees themselves.
    ask_candidate: bool = False
    referees: list[NewReferee] = Field(default_factory=list, max_length=10)

    @model_validator(mode="after")
    def someone_to_ask(self) -> NewReferenceRequest:
        if not self.ask_candidate and not self.referees:
            raise ValueError("Add a referee, or ask the candidate to name them.")
        return self


class ReferenceAnswerRow(BaseModel):
    prompt: str
    kind: str
    answer: str | None


class RefereeRow(BaseModel):
    id: uuid.UUID
    name: str
    email: str
    relationship: str | None
    organization: str | None
    named_by_candidate: bool
    # asked, answered, declined, expired, or withdrawn with the request.
    status: str
    link_expires_at: dt.datetime | None
    email_status: str | None
    email_sent_at: dt.datetime | None
    responded_at: dt.datetime | None
    declined_at: dt.datetime | None
    declined_reason: str | None
    answers: list[ReferenceAnswerRow]


class ReferenceRequestRow(BaseModel):
    id: uuid.UUID
    wanted: int
    note: str | None
    ask_candidate: bool
    due_at: dt.datetime | None
    created_at: dt.datetime
    requested_by_name: str | None
    cancelled_at: dt.datetime | None
    candidate_email_status: str | None
    referees: list[RefereeRow]
    # Set when something asked for could not be emailed, saying why.
    notice: str | None = None


class ReferenceQuestionRow(BaseModel):
    id: uuid.UUID
    prompt: str
    help_text: str | None
    kind: Literal["text", "choice"]
    options: list[str]
    is_required: bool


class ReferenceQuestionInput(BaseModel):
    prompt: str = Field(min_length=1, max_length=500)
    help_text: str | None = Field(default=None, max_length=1000)
    kind: Literal["text", "choice"] = "text"
    options: list[str] = Field(default_factory=list, max_length=10)
    is_required: bool = True

    @model_validator(mode="after")
    def choices_fit(self) -> ReferenceQuestionInput:
        self.prompt = self.prompt.strip()
        self.options = [option.strip() for option in self.options if option.strip()]
        if self.kind == "choice" and not 2 <= len(self.options) <= 10:
            raise ValueError("A question with choices needs between two and ten of them.")
        if self.kind == "text":
            self.options = []
        if len(set(self.options)) != len(self.options):
            raise ValueError("Each choice must be different.")
        return self


class ReferenceQuestionList(BaseModel):
    questions: list[ReferenceQuestionInput] = Field(min_length=1, max_length=20)


class PublicReferenceQuestion(BaseModel):
    id: uuid.UUID
    prompt: str
    help_text: str | None
    kind: str
    options: list[str]
    is_required: bool


class ReferenceForm(BaseModel):
    # open, answered, declined, expired or withdrawn.
    state: str
    organization: str
    brand: PublicOrg | None = None
    referee_name: str
    relationship: str | None
    candidate_name: str | None
    job_title: str | None
    expires_at: dt.datetime | None
    questions: list[PublicReferenceQuestion]


class ReferenceAnswers(BaseModel):
    consent: bool
    answers: dict[uuid.UUID, str] = Field(default_factory=dict)


class ReferenceDecline(BaseModel):
    reason: str | None = Field(default=None, max_length=1000)


class PortalReferee(BaseModel):
    name: str
    relationship: str | None
    organization: str | None
    status: str


class PortalReferenceRequest(BaseModel):
    id: uuid.UUID
    job_title: str
    wanted: int
    note: str | None
    due_at: dt.datetime | None
    created_at: dt.datetime
    referees: list[PortalReferee]


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------


async def _require_manage(conn: Tx, application_id: uuid.UUID) -> None:
    row = await (
        await conn.execute(
            "select exists(select 1 from application a where a.id = %s"
            " and can_manage_job(a.job_id)) as allowed",
            (application_id,),
        )
    ).fetchone()
    if not row or not row["allowed"]:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "Only people who manage this job see its references."
        )


async def _requests(conn: Tx, application_id: uuid.UUID) -> list[ReferenceRequestRow]:
    requests = await (
        await conn.execute(
            """
            select r.id, r.wanted, r.note, r.ask_candidate, r.due_at, r.created_at,
                   u.full_name as requested_by_name, r.cancelled_at,
                   m.status as candidate_email_status
              from reference_request r
              left join app_user u on u.id = r.requested_by
              left join system_email m on m.id = r.candidate_email_id
             where r.application_id = %s
             order by r.created_at desc
            """,
            (application_id,),
        )
    ).fetchall()
    referees = await (
        await conn.execute(
            """
            select f.id, f.request_id, f.name, f.email::text as email, f.relationship,
                   f.organization, f.added_by is null as named_by_candidate,
                   case when f.responded_at is not null then 'answered'
                        when f.declined_at is not null then 'declined'
                        when r.cancelled_at is not null then 'withdrawn'
                        when f.link_expires_at <= now() then 'expired'
                        else 'asked' end as status,
                   f.link_expires_at, m.status as email_status, m.sent_at as email_sent_at,
                   f.responded_at, f.declined_at, f.declined_reason,
                   coalesce((select jsonb_agg(jsonb_build_object(
                                      'prompt', x.prompt, 'kind', x.kind, 'answer', x.answer)
                                    order by x.position)
                               from reference_answer x where x.referee_id = f.id), '[]'::jsonb)
                     as answers
              from referee f
              join reference_request r on r.id = f.request_id
              left join system_email m on m.id = f.invite_email_id
             where r.application_id = %s
             order by f.created_at
            """,
            (application_id,),
        )
    ).fetchall()
    return [
        ReferenceRequestRow(
            **row,
            referees=[
                RefereeRow(**{k: v for k, v in f.items() if k != "request_id"})
                for f in referees
                if f["request_id"] == row["id"]
            ],
        )
        for row in requests
    ]


@router.get("/{application_id}/references", response_model=list[ReferenceRequestRow])
async def list_references(
    application_id: uuid.UUID, conn: Tx, caller: Caller
) -> list[ReferenceRequestRow]:
    await _require_manage(conn, application_id)
    return await _requests(conn, application_id)


# ---------------------------------------------------------------------------
# Asking
# ---------------------------------------------------------------------------


async def _about(conn: Conn, application_id: uuid.UUID) -> dict[str, Any]:
    row = await (
        await conn.execute(
            """
            select o.name as org_name, o.slug, j.title as job_title,
                   coalesce(nullif(trim(concat_ws(' ', coalesce(c.preferred_name, c.first_name),
                                                  c.last_name)), ''), 'A candidate') as candidate,
                   coalesce(c.preferred_name, c.first_name) as first_name
              from application a
              join job j on j.id = a.job_id
              join organization o on o.id = a.org_id
              join candidate c on c.id = canonical_candidate(a.candidate_id)
             where a.id = %s
            """,
            (application_id,),
        )
    ).fetchone()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such application.")
    return dict(row)


def referee_email(
    about: dict[str, Any], referee_name: str, link: str, expires: dt.datetime
) -> tuple[str, str]:
    """The subject and body asking a referee. Kept apart so the wording is testable."""
    subject = f"A reference for {about['candidate']}, from {about['org_name']}"
    body = "\n".join(
        [
            f"Hello {referee_name.split()[0] if referee_name.strip() else 'there'},",
            "",
            f"{about['candidate']} is being considered for {about['job_title']} at"
            f" {about['org_name']}, and you were named as someone who knows their work.",
            "",
            "Would you answer a few short questions about working with them? It takes about five"
            " minutes:",
            link,
            "",
            f"The link works once, until {_date(expires)}. If you would rather not give a"
            " reference, the page lets you say so.",
        ]
    )
    return subject, body


async def _invite(
    conn: Conn, referee_id: uuid.UUID, referee_name: str, about: dict[str, Any]
) -> str | None:
    """Email a referee a fresh link. Returns why it could not be sent, if it could not."""
    base = site_address()
    if not base:
        return (
            "Not emailed: this site has no address yet (Integrations → Email), so the link"
            " would not open."
        )
    token = secrets.token_urlsafe(32)
    expires = dt.datetime.now(dt.UTC) + dt.timedelta(days=REFEREE_LINK_DAYS)
    subject, body = referee_email(about, referee_name, f"{base}/reference/{token}", expires)
    await conn.execute(
        "select * from reference_invite(%s, %s, %s, %s, %s)",
        (referee_id, token_hash(token), subject, body, expires),
    )
    return None


async def _ask_candidate(
    conn: Conn, request_id: uuid.UUID, wanted: int, note: str | None, about: dict[str, Any]
) -> str | None:
    base = site_address()
    if not base:
        return "The candidate was not emailed: this site has no address yet (Integrations → Email)."
    token = secrets.token_urlsafe(32)
    lines = [
        f"Hello {about['first_name'] or 'there'},",
        "",
        f"{about['org_name']} would like {wanted} reference{'' if wanted == 1 else 's'} for your"
        f" application for {about['job_title']}. Name the people who know your work in your"
        " candidate portal, and we will ask them.",
    ]
    if note and note.strip():
        lines += ["", note.strip()]
    lines += [
        "",
        f"{base}/portal/sign-in#{token}",
        "",
        f"The link works once, for {CANDIDATE_LINK_DAYS} days. If it has run out, ask for a new"
        f" one at {base}/careers/{about['slug']}/portal",
    ]
    sent = await (
        await conn.execute(
            "select * from reference_ask_candidate(%s, %s, %s, %s,"
            " now() + make_interval(hours => 24 * %s))",
            (
                request_id,
                token_hash(token),
                f"{about['org_name']} would like your references",
                "\n".join(lines),
                CANDIDATE_LINK_DAYS,
            ),
        )
    ).fetchone()
    if sent is None:
        return "The candidate was not emailed: there is no address to write to."
    return None


async def _add_referee(
    conn: Tx, caller: Caller, request_id: uuid.UUID, body: NewReferee
) -> uuid.UUID:
    try:
        async with conn.transaction():
            row = await (
                await conn.execute(
                    "insert into referee (org_id, request_id, name, email, relationship,"
                    " organization, added_by) values (%s,%s,%s,%s,%s,%s,%s) returning id",
                    (
                        caller.org_id,
                        request_id,
                        body.name,
                        body.email,
                        (body.relationship or "").strip() or None,
                        (body.organization or "").strip() or None,
                        caller.user_id,
                    ),
                )
            ).fetchone()
    except psycopg.errors.UniqueViolation:
        raise HTTPException(
            status.HTTP_409_CONFLICT, f"{body.email} is already a referee here."
        ) from None
    assert row is not None
    return uuid.UUID(str(row["id"]))


@router.post(
    "/{application_id}/references",
    response_model=list[ReferenceRequestRow],
    status_code=status.HTTP_201_CREATED,
)
async def ask_for_references(
    application_id: uuid.UUID, body: NewReferenceRequest, conn: Tx, caller: Caller
) -> list[ReferenceRequestRow]:
    await _require_manage(conn, application_id)
    about = await _about(conn, application_id)
    created = await (
        await conn.execute(
            "insert into reference_request (org_id, application_id, requested_by, wanted, note,"
            " ask_candidate, due_at) values (%s,%s,%s,%s,%s,%s,%s) returning id",
            (
                caller.org_id,
                application_id,
                caller.user_id,
                body.wanted,
                (body.note or "").strip() or None,
                body.ask_candidate,
                body.due_at,
            ),
        )
    ).fetchone()
    assert created is not None
    request_id = created["id"]
    notices = []
    if body.ask_candidate:
        notices.append(await _ask_candidate(conn, request_id, body.wanted, body.note, about))
    for referee in body.referees:
        referee_id = await _add_referee(conn, caller, request_id, referee)
        notices.append(await _invite(conn, referee_id, referee.name, about))
    rows = await _requests(conn, application_id)
    told = next((notice for notice in notices if notice), None)
    return [
        row.model_copy(update={"notice": told}) if row.id == request_id else row for row in rows
    ]


async def _open_request(conn: Tx, application_id: uuid.UUID, request_id: uuid.UUID) -> None:
    row = await (
        await conn.execute(
            "select cancelled_at from reference_request where id = %s and application_id = %s",
            (request_id, application_id),
        )
    ).fetchone()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such request for references.")
    if row["cancelled_at"] is not None:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "These references are no longer being asked for."
        )


@router.post(
    "/{application_id}/references/{request_id}/referees",
    response_model=list[ReferenceRequestRow],
    status_code=status.HTTP_201_CREATED,
)
async def add_referee(
    application_id: uuid.UUID, request_id: uuid.UUID, body: NewReferee, conn: Tx, caller: Caller
) -> list[ReferenceRequestRow]:
    await _require_manage(conn, application_id)
    await _open_request(conn, application_id, request_id)
    about = await _about(conn, application_id)
    referee_id = await _add_referee(conn, caller, request_id, body)
    notice = await _invite(conn, referee_id, body.name, about)
    rows = await _requests(conn, application_id)
    return [
        row.model_copy(update={"notice": notice}) if row.id == request_id else row for row in rows
    ]


@router.post(
    "/{application_id}/references/{request_id}/referees/{referee_id}/resend",
    response_model=list[ReferenceRequestRow],
)
async def resend(
    application_id: uuid.UUID,
    request_id: uuid.UUID,
    referee_id: uuid.UUID,
    conn: Tx,
    caller: Caller,
) -> list[ReferenceRequestRow]:
    """A new link for a referee who has not answered; the old one stops working."""
    await _require_manage(conn, application_id)
    await _open_request(conn, application_id, request_id)
    referee = await (
        await conn.execute(
            "select name from referee where id = %s and request_id = %s", (referee_id, request_id)
        )
    ).fetchone()
    if referee is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such referee.")
    try:
        notice = await _invite(
            conn, referee_id, referee["name"], await _about(conn, application_id)
        )
    except psycopg.errors.RestrictViolation as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc).splitlines()[0] + ".") from None
    rows = await _requests(conn, application_id)
    return [
        row.model_copy(update={"notice": notice}) if row.id == request_id else row for row in rows
    ]


@router.post(
    "/{application_id}/references/{request_id}/cancel", response_model=list[ReferenceRequestRow]
)
async def cancel_references(
    application_id: uuid.UUID, request_id: uuid.UUID, conn: Tx, caller: Caller
) -> list[ReferenceRequestRow]:
    """Stop asking. Links stop working and emails not yet sent are not; answers stay."""
    await _require_manage(conn, application_id)
    await _open_request(conn, application_id, request_id)
    await conn.execute(
        "update reference_request set cancelled_at = now(), cancelled_by = %s where id = %s",
        (caller.user_id, request_id),
    )
    return await _requests(conn, application_id)


# ---------------------------------------------------------------------------
# The questions, in Settings
# ---------------------------------------------------------------------------


async def _questions(conn: Tx) -> list[ReferenceQuestionRow]:
    rows = await (
        await conn.execute(
            "select id, prompt, help_text, kind, options, is_required from reference_question"
            " order by position, id"
        )
    ).fetchall()
    return [ReferenceQuestionRow(**row) for row in rows]


@questions.get("", response_model=list[ReferenceQuestionRow])
async def list_questions(conn: Tx, caller: Caller) -> list[ReferenceQuestionRow]:
    return await _questions(conn)


@questions.put("", response_model=list[ReferenceQuestionRow])
async def replace_questions(
    body: ReferenceQuestionList, conn: Tx, caller: Caller, admin: Admin
) -> list[ReferenceQuestionRow]:
    """The whole list, in order. Answers already given keep the question as it was asked."""
    await conn.execute("delete from reference_question")
    for position, question in enumerate(body.questions):
        await conn.execute(
            "insert into reference_question (org_id, position, prompt, help_text, kind, options,"
            " is_required) values (%s,%s,%s,%s,%s,%s,%s)",
            (
                caller.org_id,
                position,
                question.prompt,
                (question.help_text or "").strip() or None,
                question.kind,
                Jsonb(question.options),
                question.is_required,
            ),
        )
    return await _questions(conn)


# ---------------------------------------------------------------------------
# The referee's page
# ---------------------------------------------------------------------------


def _token(token: str) -> str:
    if len(token) > 200:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such reference link.")
    return token_hash(token)


async def _form(hashed: str) -> ReferenceForm:
    async with unscoped_tx() as conn:
        try:
            row = await (
                await conn.execute("select reference_form(%s) as form", (hashed,))
            ).fetchone()
        except psycopg.errors.NoDataFound:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "No such reference link.") from None
    assert row is not None
    return ReferenceForm(**row["form"], brand=await brand_for_page("reference", hashed))


@public.get("/{token}", response_model=ReferenceForm)
async def reference_page(token: str) -> ReferenceForm:
    return await _form(_token(token))


@public.post("/{token}", response_model=ReferenceForm)
async def submit_reference(token: str, body: ReferenceAnswers) -> ReferenceForm:
    hashed = _token(token)
    answers = {str(question): text for question, text in body.answers.items()}
    async with unscoped_tx() as conn:
        try:
            await conn.execute(
                "select reference_submit(%s, %s, %s)", (hashed, Jsonb(answers), body.consent)
            )
        except psycopg.Error as exc:
            raise _refusal(exc) from None
    return await _form(hashed)


@public.post("/{token}/decline", response_model=ReferenceForm)
async def decline_reference(token: str, body: ReferenceDecline) -> ReferenceForm:
    hashed = _token(token)
    async with unscoped_tx() as conn:
        try:
            await conn.execute("select reference_decline(%s, %s)", (hashed, body.reason or ""))
        except psycopg.Error as exc:
            raise _refusal(exc) from None
    return await _form(hashed)


# ---------------------------------------------------------------------------
# The candidate's side, in the portal
# ---------------------------------------------------------------------------


async def _portal_requests(hashed: str) -> list[PortalReferenceRequest]:
    async with unscoped_tx() as conn:
        try:
            row = await (
                await conn.execute("select portal_reference_requests(%s) as requests", (hashed,))
            ).fetchone()
        except psycopg.Error as exc:
            raise _refusal(exc) from None
    assert row is not None
    return [PortalReferenceRequest(**item) for item in row["requests"]]


@portal.get("", response_model=list[PortalReferenceRequest])
async def portal_requests(request: Request) -> list[PortalReferenceRequest]:
    return await _portal_requests(_session(request))


@portal.post("/{request_id}/referees", response_model=list[PortalReferenceRequest])
async def portal_name_referee(
    request_id: uuid.UUID, body: NewReferee, request: Request
) -> list[PortalReferenceRequest]:
    """The candidate names a referee, who is emailed a link straight away."""
    hashed = _session(request)
    base = site_address()
    if not base:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Referees cannot be emailed from this site yet. Please send their details to the"
            " hiring team instead.",
        )
    token = secrets.token_urlsafe(32)
    expires = dt.datetime.now(dt.UTC) + dt.timedelta(days=REFEREE_LINK_DAYS)
    async with unscoped_tx() as conn:
        try:
            # Who the email is about, read through the same session check.
            mine = await (
                await conn.execute("select portal_reference_requests(%s) as requests", (hashed,))
            ).fetchone()
            assert mine is not None
            match = next((r for r in mine["requests"] if r["id"] == str(request_id)), None)
            if match is None:
                raise HTTPException(status.HTTP_404_NOT_FOUND, "No such request for references.")
            about = {
                "org_name": match["organization"],
                "candidate": match["candidate_name"],
                "job_title": match["job_title"],
            }
            subject, text = referee_email(about, body.name, f"{base}/reference/{token}", expires)
            await conn.execute(
                "select portal_add_referee(%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (
                    hashed,
                    request_id,
                    body.name,
                    body.email,
                    body.relationship or "",
                    body.organization or "",
                    token_hash(token),
                    subject,
                    text,
                    expires,
                ),
            )
        except psycopg.errors.UniqueViolation as exc:
            raise HTTPException(status.HTTP_409_CONFLICT, str(exc).splitlines()[0] + ".") from None
        except psycopg.Error as exc:
            raise _refusal(exc) from None
    return await _portal_requests(hashed)
