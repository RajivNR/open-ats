"""Offer letter templates, and preparing, sending and voiding a letter for an offer.

The candidate's side, reached with the link and no account, is in
routers/offer_signing.py. Migration 0053 holds the rules that matter.
"""

from __future__ import annotations

import datetime as dt
import secrets
import uuid
from typing import Annotated, Literal

import psycopg
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from psycopg.rows import DictRow
from pydantic import BaseModel, Field

from ats.api.deps import Caller, Tx, require_role
from ats.api.routers.messaging import NewMessage, _queue_message
from ats.api.routers.offers import managed_application
from ats.api.routers.pipeline import DispositionRequest, _disposition
from ats.core import offer_letters, storage
from ats.core.auth import SessionContext, token_hash
from ats.core.decisions import DecisionType
from ats.core.email_config import site_address

router = APIRouter(tags=["offer letters"])
Admin = Annotated[SessionContext, Depends(require_role("owner", "admin"))]

# How long a signing link lasts when the offer itself sets no expiry.
LINK_DAYS = 30


# ---------------------------------------------------------------------------
# Templates
# ---------------------------------------------------------------------------


class Placeholder(BaseModel):
    name: str
    description: str


class LetterTemplate(BaseModel):
    id: uuid.UUID
    name: str
    body: str
    is_active: bool
    # Letters from this template are executed only once the employer signs too.
    requires_countersignature: bool
    updated_at: dt.datetime


class LetterTemplateInput(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    body: str = Field(min_length=1, max_length=20000)
    is_active: bool = True
    requires_countersignature: bool = False


class TemplateCatalogue(BaseModel):
    templates: list[LetterTemplate]
    placeholders: list[Placeholder]
    # A starting point for a first template.
    standard_body: str
    # Days before a letter expires to remind the candidate once. None: never.
    reminder_days: int | None


@router.get("/offer-letter-templates", response_model=TemplateCatalogue)
async def list_templates(conn: Tx, caller: Caller) -> TemplateCatalogue:
    rows = await (
        await conn.execute(
            "select id, name, body, is_active, requires_countersignature, updated_at"
            " from offer_letter_template order by is_active desc, name"
        )
    ).fetchall()
    reminder = await (
        await conn.execute(
            "select offer_reminder_days from organization where id = %s", (caller.org_id,)
        )
    ).fetchone()
    assert reminder is not None
    return TemplateCatalogue(
        templates=[LetterTemplate(**row) for row in rows],
        placeholders=[
            Placeholder(name=name, description=text)
            for name, text in offer_letters.PLACEHOLDERS.items()
        ],
        standard_body=offer_letters.STANDARD_TEMPLATE,
        reminder_days=reminder["offer_reminder_days"],
    )


class ReminderSettings(BaseModel):
    # Null turns reminders off, which is where every organization starts.
    reminder_days: int | None = Field(default=None, ge=1, le=30)


@router.put("/offer-letter-settings", response_model=ReminderSettings)
async def set_reminders(
    body: ReminderSettings, conn: Tx, caller: Caller, admin: Admin
) -> ReminderSettings:
    """How long before a letter expires to remind the candidate, once."""
    await conn.execute(
        "update organization set offer_reminder_days = %s where id = %s",
        (body.reminder_days, caller.org_id),
    )
    return body


def _checked(body: LetterTemplateInput) -> LetterTemplateInput:
    if not body.name.strip() or not body.body.strip():
        raise HTTPException(422, "A template needs a name and some text.")
    try:
        offer_letters.check_template(body.body)
    except offer_letters.TemplateInvalid as exc:
        raise HTTPException(422, str(exc)) from None
    return body


@router.post("/offer-letter-templates", response_model=LetterTemplate, status_code=201)
async def create_template(
    body: LetterTemplateInput, conn: Tx, caller: Caller, admin: Admin
) -> LetterTemplate:
    _checked(body)
    try:
        async with conn.transaction():
            row = await (
                await conn.execute(
                    "insert into offer_letter_template (org_id, name, body, is_active,"
                    " requires_countersignature, created_by) values (%s,%s,%s,%s,%s,%s)"
                    " returning id, name, body, is_active, requires_countersignature, updated_at",
                    (
                        caller.org_id,
                        body.name.strip(),
                        body.body,
                        body.is_active,
                        body.requires_countersignature,
                        caller.user_id,
                    ),
                )
            ).fetchone()
    except psycopg.errors.UniqueViolation:
        raise HTTPException(409, "Another template already has that name.") from None
    assert row is not None
    return LetterTemplate(**row)


@router.put("/offer-letter-templates/{template_id}", response_model=LetterTemplate)
async def edit_template(
    template_id: uuid.UUID, body: LetterTemplateInput, conn: Tx, caller: Caller, admin: Admin
) -> LetterTemplate:
    """Change a template. Letters already prepared keep their own wording."""
    _checked(body)
    try:
        async with conn.transaction():
            row = await (
                await conn.execute(
                    "update offer_letter_template set name = %s, body = %s, is_active = %s,"
                    " requires_countersignature = %s where id = %s"
                    " returning id, name, body, is_active, requires_countersignature, updated_at",
                    (
                        body.name.strip(),
                        body.body,
                        body.is_active,
                        body.requires_countersignature,
                        template_id,
                    ),
                )
            ).fetchone()
    except psycopg.errors.UniqueViolation:
        raise HTTPException(409, "Another template already has that name.") from None
    if row is None:
        raise HTTPException(404, "No such template.")
    return LetterTemplate(**row)


# ---------------------------------------------------------------------------
# A letter for an offer
# ---------------------------------------------------------------------------


class Letter(BaseModel):
    id: uuid.UUID
    offer_id: uuid.UUID
    template_id: uuid.UUID | None
    body: str
    status: Literal["draft", "sent", "signed", "declined", "void"]
    created_at: dt.datetime
    sent_at: dt.datetime | None
    sent_to: str | None
    expires_at: dt.datetime | None
    viewed_at: dt.datetime | None
    signed_at: dt.datetime | None
    signer_name: str | None
    signer_ip: str | None
    document_sha256: str | None
    declined_at: dt.datetime | None
    decline_reason: str | None
    decline_note: str | None
    voided_at: dt.datetime | None
    void_reason: str | None
    # The employer's half: asked for when the letter was prepared, and waiting
    # from the moment the candidate signs until someone signs back.
    requires_countersignature: bool
    awaiting_countersignature: bool
    countersigned_at: dt.datetime | None
    countersigner_name: str | None
    countersigned_by_name: str | None
    # The hash of the copy a counter-signature signs, sent back when signing.
    signed_document_sha256: str | None
    reminded_at: dt.datetime | None


class LetterState(BaseModel):
    # The letter in play, if any: a draft, one sent, or its answer.
    letter: Letter | None
    # Earlier letters that were voided.
    voided: list[Letter]


_LETTER_COLUMNS = """
    l.id, l.offer_id, l.template_id, l.body, l.status::text as status, l.created_at, l.sent_at,
    l.sent_to, l.expires_at, l.viewed_at, l.signed_at, l.signer_name,
    host(l.signer_ip) as signer_ip,
    l.document_sha256, l.declined_at, r.label as decline_reason, l.decline_note, l.voided_at,
    l.void_reason, l.requires_countersignature,
    (l.requires_countersignature and l.status = 'signed' and l.countersigned_at is null)
      as awaiting_countersignature,
    l.countersigned_at, l.countersigner_name, u.full_name as countersigned_by_name,
    l.signed_document_sha256, l.reminded_at
"""


async def _offer(conn: Tx, application_id: uuid.UUID, offer_id: uuid.UUID) -> DictRow:
    await managed_application(conn, application_id)
    offer = await (
        await conn.execute(
            "select * from offer where id = %s and application_id = %s for update",
            (offer_id, application_id),
        )
    ).fetchone()
    if offer is None:
        raise HTTPException(404, "No such offer.")
    return offer


async def _state(conn: Tx, offer_id: uuid.UUID) -> LetterState:
    rows = await (
        await conn.execute(
            f"select {_LETTER_COLUMNS} from offer_letter l"
            " left join reason_code r on r.id = l.decline_reason_code_id"
            " left join app_user u on u.id = l.countersigned_by"
            " where l.offer_id = %s order by l.created_at desc",
            (offer_id,),
        )
    ).fetchall()
    letters = [Letter(**row) for row in rows]
    return LetterState(
        letter=next((item for item in letters if item.status != "void"), None),
        voided=[item for item in letters if item.status == "void"],
    )


async def _live(conn: Tx, offer_id: uuid.UUID) -> DictRow | None:
    return await (
        await conn.execute(
            "select * from offer_letter where offer_id = %s and status <> 'void' for update",
            (offer_id,),
        )
    ).fetchone()


async def _facts(conn: Tx, offer: DictRow, caller: Caller) -> offer_letters.LetterFacts:
    row = await (
        await conn.execute(
            """
            select c.first_name,
                   nullif(trim(concat_ws(' ', c.first_name, c.last_name)), '') as full,
                   j.title, o.name as organization, u.full_name as sender
              from application a
              join candidate c on c.id = canonical_candidate(a.candidate_id)
              join job j on j.id = a.job_id
              join organization o on o.id = a.org_id
              left join app_user u on u.id = %s
             where a.id = %s
            """,
            (caller.user_id, offer["application_id"]),
        )
    ).fetchone()
    assert row is not None
    return offer_letters.LetterFacts(
        candidate_first_name=row["first_name"],
        candidate_full_name=row["full"],
        job_title=row["title"],
        organization_name=row["organization"],
        base_salary=offer["base_salary"],
        currency=offer["currency"],
        pay_interval=offer["pay_interval"],
        bonus=offer["bonus"],
        equity=offer["equity"],
        start_date=offer["start_date"],
        expires_at=offer["expires_at"],
        sender_name=row["sender"],
    )


@router.get("/applications/{application_id}/offers/{offer_id}/letter", response_model=LetterState)
async def get_letter(
    application_id: uuid.UUID, offer_id: uuid.UUID, conn: Tx, caller: Caller
) -> LetterState:
    await _offer(conn, application_id, offer_id)
    return await _state(conn, offer_id)


class Prepare(BaseModel):
    template_id: uuid.UUID


@router.post("/applications/{application_id}/offers/{offer_id}/letter", response_model=LetterState)
async def prepare_letter(
    application_id: uuid.UUID, offer_id: uuid.UUID, body: Prepare, conn: Tx, caller: Caller
) -> LetterState:
    """Fill a template with the offer's terms, replacing any unsent draft."""
    offer = await _offer(conn, application_id, offer_id)
    if offer["status"] in ("accepted", "declined", "rescinded"):
        raise HTTPException(409, "This offer is closed.")
    template = await (
        await conn.execute(
            "select body, requires_countersignature from offer_letter_template"
            " where id = %s and is_active",
            (body.template_id,),
        )
    ).fetchone()
    if template is None:
        raise HTTPException(404, "No such active template.")
    current = await _live(conn, offer_id)
    if current is not None and current["status"] != "draft":
        raise HTTPException(409, "A letter has already been sent. Void it to prepare another.")
    text = offer_letters.fill(template["body"], await _facts(conn, offer, caller))
    if current is None:
        await conn.execute(
            "insert into offer_letter (org_id, offer_id, template_id, body,"
            " requires_countersignature, created_by) values (%s,%s,%s,%s,%s,%s)",
            (
                caller.org_id,
                offer_id,
                body.template_id,
                text,
                template["requires_countersignature"],
                caller.user_id,
            ),
        )
    else:
        await conn.execute(
            "update offer_letter set template_id = %s, body = %s,"
            " requires_countersignature = %s where id = %s",
            (body.template_id, text, template["requires_countersignature"], current["id"]),
        )
    return await _state(conn, offer_id)


class Wording(BaseModel):
    body: str = Field(min_length=1, max_length=30000)


@router.put("/applications/{application_id}/offers/{offer_id}/letter", response_model=LetterState)
async def edit_letter(
    application_id: uuid.UUID, offer_id: uuid.UUID, body: Wording, conn: Tx, caller: Caller
) -> LetterState:
    await _offer(conn, application_id, offer_id)
    if not body.body.strip():
        raise HTTPException(422, "A letter needs some text.")
    updated = await (
        await conn.execute(
            "update offer_letter set body = %s where offer_id = %s and status = 'draft'"
            " returning id",
            (body.body, offer_id),
        )
    ).fetchone()
    if updated is None:
        raise HTTPException(409, "Only a draft letter can be edited.")
    return await _state(conn, offer_id)


def _pdf(content: bytes, filename: str) -> Response:
    return Response(
        content=content,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )


async def _letter_context(conn: Tx, letter: DictRow) -> tuple[str, str]:
    row = await (
        await conn.execute(
            "select o.name as organization, j.title from offer f"
            " join application a on a.id = f.application_id join job j on j.id = a.job_id"
            " join organization o on o.id = a.org_id where f.id = %s",
            (letter["offer_id"],),
        )
    ).fetchone()
    assert row is not None
    return row["organization"], row["title"]


@router.get("/applications/{application_id}/offers/{offer_id}/letter/pdf")
async def letter_document(
    application_id: uuid.UUID,
    offer_id: uuid.UUID,
    conn: Tx,
    caller: Caller,
    signed: bool = False,
) -> Response:
    """The letter as a PDF: a preview of a draft, the copy sent, or the signed copy."""
    await _offer(conn, application_id, offer_id)
    letter = await _live(conn, offer_id)
    if letter is None:
        raise HTTPException(404, "No letter has been prepared.")
    if signed:
        if letter["status"] != "signed":
            raise HTTPException(404, "This letter has not been signed.")
        if letter["executed_document_key"]:
            content = await storage.get_storage().get(letter["executed_document_key"])
            return _pdf(content, f"offer-letter-{letter['id']}-executed.pdf")
        content = await storage.get_storage().get(letter["signed_document_key"])
        return _pdf(content, f"offer-letter-{letter['id']}-signed.pdf")
    if letter["status"] == "draft":
        organization, title = await _letter_context(conn, letter)
        content = offer_letters.letter_pdf(
            organization=organization,
            job_title=title,
            body=letter["body"],
            letter_id=str(letter["id"]),
        )
        return _pdf(content, "offer-letter-preview.pdf")
    content = await storage.get_storage().get(letter["document_key"])
    return _pdf(content, f"offer-letter-{letter['id']}.pdf")


class Sent(BaseModel):
    state: LetterState
    # The private signing link. Shown to the sender once, to share if email is off.
    signing_url: str
    emailed_to: str | None


@router.post("/applications/{application_id}/offers/{offer_id}/letter/send", response_model=Sent)
async def send_letter(
    application_id: uuid.UUID, offer_id: uuid.UUID, conn: Tx, caller: Caller
) -> Sent:
    """Freeze the letter, extend the offer, and send the candidate a signing link."""
    offer = await _offer(conn, application_id, offer_id)
    if offer["status"] not in ("approved", "extended"):
        raise HTTPException(409, "An offer must be approved before its letter is sent.")
    if offer["expires_at"] and offer["expires_at"] <= dt.datetime.now(dt.UTC):
        raise HTTPException(409, "This offer has expired. Return it to draft to change the expiry.")
    letter = await _live(conn, offer_id)
    if letter is None or letter["status"] != "draft":
        raise HTTPException(409, "Prepare a letter before sending it.")

    application = await (
        await conn.execute(
            "select a.candidate_id,"
            " (select e.email from candidate_email e"
            "   where e.candidate_id = any(candidate_family(a.candidate_id))"
            "   order by e.is_primary desc, e.email limit 1) as email"
            " from application a where a.id = %s",
            (application_id,),
        )
    ).fetchone()
    assert application is not None
    organization, title = await _letter_context(conn, letter)
    document = offer_letters.letter_pdf(
        organization=organization, job_title=title, body=letter["body"], letter_id=str(letter["id"])
    )
    digest = storage.checksum(document)
    key = storage.content_key(str(caller.org_id), digest, "offer-letter.pdf")
    await storage.get_storage().put(key, document, "application/pdf")

    token = secrets.token_urlsafe(32)
    now = dt.datetime.now(dt.UTC)
    expires = offer["expires_at"] or now + dt.timedelta(days=LINK_DAYS)
    if offer["status"] == "approved":
        await _disposition(
            conn, caller, application_id, DecisionType.OFFER_EXTEND, DispositionRequest()
        )
        await conn.execute(
            "update offer set status = 'extended', extended_at = now(), updated_at = now()"
            " where id = %s",
            (offer_id,),
        )
    await conn.execute(
        "update offer_letter set status = 'sent', document_key = %s, document_sha256 = %s,"
        " sent_by = %s, sent_at = %s, sent_to = %s, token_hash = %s, expires_at = %s"
        " where id = %s",
        (
            key,
            digest,
            caller.user_id,
            now,
            application["email"],
            token_hash(token),
            expires,
            letter["id"],
        ),
    )

    url = site_address() + "/offer/sign#" + token
    # Without the site's address the emailed link would open nothing: the letter
    # is still sent, and the link is there to copy.
    emailed = bool(application["email"]) and bool(site_address())
    if emailed:
        first = (await _facts(conn, offer, caller)).candidate_first_name or "there"
        await _queue_message(
            application["candidate_id"],
            NewMessage(
                to=[application["email"]],
                subject=f"Your offer from {organization}",
                body_text=(
                    f"Hi {first},\n\n{organization} has sent you an offer letter for the "
                    f"{title} role. Read it and sign it here:\n\n{url}\n\n"
                    f"The link is private to you and works until "
                    f"{expires.astimezone(dt.UTC).day} {expires.astimezone(dt.UTC):%B %Y}."
                    " If you did not expect this, "
                    "reply to this email."
                ),
            ),
            conn,
            caller,
        )
    return Sent(
        state=await _state(conn, offer_id),
        signing_url=url,
        emailed_to=application["email"] if emailed else None,
    )


class VoidRequest(BaseModel):
    reason: str = Field(min_length=1, max_length=500)


async def void_live_letter(conn: Tx, offer_id: uuid.UUID, reason: str) -> None:
    """Stop a letter that has not been answered from being signed."""
    await conn.execute(
        "update offer_letter set status = 'void', voided_at = now(), void_reason = %s"
        " where offer_id = %s and status in ('draft', 'sent')",
        (reason, offer_id),
    )


@router.post(
    "/applications/{application_id}/offers/{offer_id}/letter/void", response_model=LetterState
)
async def void_letter(
    application_id: uuid.UUID, offer_id: uuid.UUID, body: VoidRequest, conn: Tx, caller: Caller
) -> LetterState:
    """Withdraw a letter so its link stops working. The offer itself is unchanged."""
    await _offer(conn, application_id, offer_id)
    letter = await _live(conn, offer_id)
    if letter is None or letter["status"] not in ("draft", "sent"):
        raise HTTPException(409, "Only a draft or unanswered letter can be voided.")
    await void_live_letter(conn, offer_id, body.reason.strip())
    return await _state(conn, offer_id)


# ---------------------------------------------------------------------------
# The employer's signature
# ---------------------------------------------------------------------------


class Countersign(BaseModel):
    signer_name: str = Field(min_length=1, max_length=200)
    # The signed copy's hash, so a letter cannot change between reading and signing.
    document_sha256: str = Field(min_length=64, max_length=64)
    agree: bool = False


@router.post(
    "/applications/{application_id}/offers/{offer_id}/letter/countersign",
    response_model=LetterState,
)
async def countersign_letter(
    application_id: uuid.UUID,
    offer_id: uuid.UUID,
    body: Countersign,
    request: Request,
    conn: Tx,
    caller: Caller,
) -> LetterState:
    """Sign back a letter the candidate has signed, which is what accepts the offer.

    Only for letters prepared from a template that asks for it. The executed
    copy carries both names and one certificate.
    """
    if not body.agree:
        raise HTTPException(422, "Confirm that typing your name signs the letter.")
    await _offer(conn, application_id, offer_id)
    letter = await _live(conn, offer_id)
    if letter is None:
        raise HTTPException(404, "No letter has been prepared.")
    ip = request.client.host if request.client else None
    agent = request.headers.get("user-agent")
    try:
        row = await (
            await conn.execute(
                "select * from countersign_offer_letter(%s, %s, %s, %s, %s)",
                (letter["id"], body.signer_name, body.document_sha256, ip, agent),
            )
        ).fetchone()
    except psycopg.errors.InsufficientPrivilege:
        raise HTTPException(403, "You cannot sign for this job.") from None
    except psycopg.errors.RestrictViolation as exc:
        raise HTTPException(409, str(exc).splitlines()[0].rstrip(".") + ".") from None
    except psycopg.errors.CheckViolation as exc:
        raise HTTPException(422, str(exc).splitlines()[0].rstrip(".") + ".") from None
    assert row is not None

    executed = offer_letters.signed_pdf(
        organization=row["organization_name"],
        job_title=row["job_title"],
        body=row["body"],
        letter_id=str(row["letter_id"]),
        signature=offer_letters.Signature(
            signer_name=row["signer_name"],
            signed_at=row["signed_at"],
            ip_address=row["signer_ip"],
            user_agent=row["signer_user_agent"],
            sent_to=row["sent_to"],
            sent_at=row["sent_at"],
            document_sha256=row["document_sha256"],
        ),
        countersignature=offer_letters.Countersignature(
            signer_name=body.signer_name.strip(),
            signed_at=row["countersigned_at"],
            ip_address=ip,
            user_agent=agent,
            signed_document_sha256=body.document_sha256,
        ),
    )
    digest = storage.checksum(executed)
    key = storage.content_key(str(caller.org_id), digest, "offer-letter-executed.pdf")
    # Stored before the counter-signature commits, as the candidate's copy is:
    # a signature is never recorded without the document it produced.
    await storage.get_storage().put(key, executed, "application/pdf")
    await conn.execute(
        "select attach_executed_offer_letter(%s, %s, %s, %s)",
        (row["letter_id"], row["countersigned_at"], key, digest),
    )
    # The candidate was told they would hear once it was signed back (0152).
    await conn.execute("select queue_offer_letter_copy(%s, 'completed')", (row["letter_id"],))
    return await _state(conn, offer_id)
