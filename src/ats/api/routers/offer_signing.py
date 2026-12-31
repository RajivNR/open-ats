"""The candidate's side of an offer letter: read it, sign it, or decline it.

No account. The token from the link is the authority, sent in request bodies
rather than URLs so it does not land in logs or browser history. Everything the
candidate does goes through the functions in migration 0053, which lock the
letter and record the evidence with the outcome.
"""

from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal

import psycopg
from fastapi import APIRouter, HTTPException, Request, Response, status
from pydantic import BaseModel, Field

from ats.core import offer_letters, storage
from ats.core.auth import token_hash
from ats.core.careers_site import PublicOrg, brand_for_org
from ats.db import unscoped_tx

router = APIRouter(prefix="/offer-signing", tags=["offer signing"])


class TokenBody(BaseModel):
    token: str = Field(min_length=20, max_length=200)


class DeclineReason(BaseModel):
    id: uuid.UUID
    label: str
    requires_note: bool


class Terms(BaseModel):
    base_salary: Decimal | None
    currency: str | None
    pay_interval: str | None
    bonus: Decimal | None
    equity: str | None
    start_date: dt.date | None


class OfferToSign(BaseModel):
    organization_name: str
    brand: PublicOrg | None = None
    candidate_name: str | None
    job_title: str
    body: str
    status: str
    # The hash of the PDF being signed. Sent back when signing, so a letter that
    # changed while the candidate read it cannot be signed unseen.
    document_sha256: str
    expires_at: dt.datetime
    terms: Terms
    signed_at: dt.datetime | None
    signer_name: str | None
    declined_at: dt.datetime | None
    decline_reasons: list[DeclineReason]
    # Where the letter needs the employer's signature too: true between the
    # candidate's signature and the employer's, and then who signed it back.
    awaiting_countersignature: bool = False
    countersigned_at: dt.datetime | None = None
    countersigner_name: str | None = None
    # Signed through DocuSeal rather than by typing a name here (0123).
    esign: bool = False


def _refusal(exc: psycopg.Error) -> HTTPException:
    message = str(exc).splitlines()[0].rstrip(".") + "."
    if isinstance(exc, psycopg.errors.NoDataFound):
        return HTTPException(status.HTTP_404_NOT_FOUND, message)
    if isinstance(exc, psycopg.errors.CheckViolation):
        return HTTPException(422, message)
    if isinstance(exc, psycopg.errors.RestrictViolation):
        return HTTPException(status.HTTP_409_CONFLICT, message)
    raise exc


async def _letter(hashed: str) -> dict:  # type: ignore[type-arg]
    async with unscoped_tx() as conn:
        row = await (
            await conn.execute("select * from offer_letter_for_token(%s)", (hashed,))
        ).fetchone()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "This offer letter is no longer available.")
    return dict(row)


# The work behind each route takes the token's hash, so the candidate portal can
# reach the same letter with a portal session instead of the emailed link.


async def view_letter(hashed: str) -> OfferToSign:
    letter = await _letter(hashed)
    async with unscoped_tx() as conn:
        await conn.execute("select mark_offer_letter_viewed(%s)", (hashed,))
        reasons = await (
            await conn.execute("select * from offer_letter_decline_reasons(%s)", (hashed,))
        ).fetchall()
        esign = await (
            await conn.execute("select offer_esign_available(%s) as on", (hashed,))
        ).fetchone()
    return OfferToSign(
        organization_name=letter["organization_name"],
        brand=await brand_for_org(letter["org_id"]),
        candidate_name=letter["candidate_name"],
        job_title=letter["job_title"],
        body=letter["body"],
        status=letter["status"],
        document_sha256=letter["document_sha256"],
        expires_at=letter["expires_at"],
        terms=Terms(**{k: letter[k] for k in Terms.model_fields}),
        signed_at=letter["signed_at"],
        signer_name=letter["signer_name"],
        declined_at=letter["declined_at"],
        decline_reasons=[DeclineReason(**row) for row in reasons],
        awaiting_countersignature=letter["awaiting_countersignature"],
        countersigned_at=letter["countersigned_at"],
        countersigner_name=letter["countersigner_name"],
        esign=bool(esign and esign["on"]),
    )


def _pdf(content: bytes, filename: str) -> Response:
    return Response(
        content=content,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )


async def letter_document(hashed: str, signed: bool) -> Response:
    letter = await _letter(hashed)
    if signed:
        if letter["status"] != "signed":
            raise HTTPException(status.HTTP_404_NOT_FOUND, "This letter has not been signed.")
        if letter["executed_document_key"]:
            content = await storage.get_storage().get(letter["executed_document_key"])
            return _pdf(content, "offer-letter-executed.pdf")
        content = await storage.get_storage().get(letter["signed_document_key"])
        return _pdf(content, "offer-letter-signed.pdf")
    content = await storage.get_storage().get(letter["document_key"])
    return _pdf(content, "offer-letter.pdf")


class SignFields(BaseModel):
    signer_name: str = Field(min_length=1, max_length=200)
    # Explicit: typing a name signs only when the person says that is what it does.
    agree: bool
    document_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class SignRequest(TokenBody, SignFields):
    pass


class Answered(BaseModel):
    status: str
    message: str


def _client(request: Request) -> tuple[str | None, str | None]:
    return (
        request.client.host if request.client else None,
        request.headers.get("user-agent"),
    )


async def sign_letter(hashed: str, body: SignFields, request: Request) -> Answered:
    if not body.agree:
        raise HTTPException(422, "Confirm that typing your name signs the letter.")
    ip, agent = _client(request)
    try:
        async with unscoped_tx() as conn:
            signed = await (
                await conn.execute(
                    "select * from sign_offer_letter(%s, %s, %s, %s, %s)",
                    (hashed, body.signer_name, body.document_sha256, ip, agent),
                )
            ).fetchone()
            assert signed is not None
            copy = offer_letters.signed_pdf(
                organization=signed["organization_name"],
                job_title=signed["job_title"],
                body=signed["body"],
                letter_id=str(signed["letter_id"]),
                signature=offer_letters.Signature(
                    signer_name=body.signer_name.strip(),
                    signed_at=signed["signed_at"],
                    ip_address=ip,
                    user_agent=agent,
                    sent_to=signed["sent_to"],
                    sent_at=signed["sent_at"],
                    document_sha256=signed["document_sha256"],
                ),
            )
            digest = storage.checksum(copy)
            key = storage.content_key(str(signed["org_id"]), digest, "offer-letter-signed.pdf")
            # Stored before the signature commits: a signature is never recorded
            # without its signed copy.
            await storage.get_storage().put(key, copy, "application/pdf")
            await conn.execute(
                "select attach_signed_offer_letter(%s, %s, %s, %s)",
                (signed["letter_id"], signed["signed_at"], key, digest),
            )
            # Their own copy by email, so it does not live only on this page (0152).
            await conn.execute(
                "select queue_offer_letter_copy(%s, 'signed')", (signed["letter_id"],)
            )
    except psycopg.Error as exc:
        raise _refusal(exc) from None
    # Read back through the same definer function the candidate's view uses;
    # the table itself is tenant-scoped and this request has no tenant.
    if (await _letter(hashed))["awaiting_countersignature"]:
        return Answered(
            status="signed",
            message="Signed. Your copy is ready to download, and on its way to you by email. "
            "The hiring team signs it back to complete it, and you will get the completed "
            "copy by email once they have.",
        )
    return Answered(
        status="signed",
        message="Signed. Your acceptance has been sent to the hiring team. You can download "
        "your signed copy now, and it is on its way to you by email.",
    )


class DeclineFields(BaseModel):
    reason_code_id: uuid.UUID
    note: str | None = Field(default=None, max_length=2000)


class DeclineRequest(TokenBody, DeclineFields):
    pass


async def decline_letter(hashed: str, body: DeclineFields, request: Request) -> Answered:
    ip, agent = _client(request)
    try:
        async with unscoped_tx() as conn:
            await conn.execute(
                "select decline_offer_letter(%s, %s, %s, %s, %s)",
                (hashed, body.reason_code_id, body.note, ip, agent),
            )
    except psycopg.Error as exc:
        raise _refusal(exc) from None
    return Answered(
        status="declined", message="Thank you for letting us know. The hiring team has been told."
    )


@router.post("/view", response_model=OfferToSign)
async def view(body: TokenBody) -> OfferToSign:
    return await view_letter(token_hash(body.token))


@router.post("/document")
async def document(body: TokenBody, signed: bool = False) -> Response:
    """The letter as sent, or once signed, the signed copy with its certificate."""
    return await letter_document(token_hash(body.token), signed)


@router.post("/sign", response_model=Answered)
async def sign(body: SignRequest, request: Request) -> Answered:
    return await sign_letter(token_hash(body.token), body, request)


@router.post("/decline", response_model=Answered)
async def decline(body: DeclineRequest, request: Request) -> Answered:
    return await decline_letter(token_hash(body.token), body, request)
