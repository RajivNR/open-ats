"""Text messages: the provider set-up, texting a candidate, and replies (migration 0121).

Administrators connect Twilio or Meta under Integrations → Text messages. The
team texts a candidate from their profile once the candidate has agreed to be
texted. Replies come back through the provider's signed webhook.
"""

from __future__ import annotations

import datetime as dt
import secrets
import uuid
from typing import Annotated, Any, Literal

import httpx
import psycopg
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field

from ats.api.deps import Caller, Tx, require_role
from ats.core import text_messages as texts
from ats.core.auth import SessionContext
from ats.core.email_config import site_address
from ats.db import unscoped_tx

router = APIRouter(tags=["text messages"])
webhooks = APIRouter(prefix="/text", tags=["text messages"])
Admin = Annotated[SessionContext, Depends(require_role("owner", "admin"))]
Channel = Literal["sms", "whatsapp"]


# ---------------------------------------------------------------------------
# Set-up
# ---------------------------------------------------------------------------


class TextSettings(BaseModel):
    provider: Literal["twilio", "meta"]
    sms_enabled: bool = False
    whatsapp_enabled: bool = False
    default_country_code: str = Field(default="+91", pattern=r"^\+[0-9]{1,4}$")
    twilio_account_sid: str | None = Field(default=None, pattern=r"^AC[0-9a-fA-F]{32}$")
    # Secrets: left out to keep the saved one. Never sent back.
    twilio_auth_token: str | None = Field(default=None, max_length=200)
    twilio_sms_from: str | None = Field(
        default=None, pattern=r"^(\+[0-9]{6,15}|MG[0-9a-fA-F]{32})$"
    )
    twilio_whatsapp_from: str | None = Field(default=None, pattern=r"^\+[0-9]{6,15}$")
    twilio_content_sid: str | None = Field(default=None, pattern=r"^HX[0-9a-fA-F]{32}$")
    meta_phone_number_id: str | None = Field(default=None, pattern=r"^[0-9]{5,30}$")
    meta_access_token: str | None = Field(default=None, max_length=1000)
    meta_app_secret: str | None = Field(default=None, max_length=200)
    meta_template_name: str | None = Field(default=None, pattern=r"^[a-z0-9_]{1,512}$")
    meta_template_language: str | None = Field(default=None, pattern=r"^[a-z]{2,3}(_[A-Z]{2})?$")


class TextSetup(BaseModel):
    provider: Literal["twilio", "meta"] | None
    sms_enabled: bool
    whatsapp_enabled: bool
    default_country_code: str
    twilio_account_sid: str | None = None
    twilio_sms_from: str | None = None
    twilio_whatsapp_from: str | None = None
    twilio_content_sid: str | None = None
    meta_phone_number_id: str | None = None
    meta_template_name: str | None = None
    meta_template_language: str | None = None
    has_secret: bool = False
    # Where the provider sends replies, and Meta's verify token, to paste there.
    inbound_url: str | None = None
    meta_verify_token: str | None = None
    status: Literal["ok", "error"] = "ok"
    last_error: str | None = None


def _setup(row: dict[str, Any] | None) -> TextSetup:
    if row is None:
        return TextSetup(
            provider=None, sms_enabled=False, whatsapp_enabled=False, default_country_code="+91"
        )
    base = site_address()
    kind = "twilio" if row["provider"] == "twilio" else "meta"
    return TextSetup(
        **{
            k: row[k]
            for k in TextSetup.model_fields
            if k in row and k not in ("meta_verify_token",)
        },
        has_secret=bool(row["twilio_token_sealed"] or row["meta_token_sealed"]),
        inbound_url=f"{base}/api/text/{kind}/{row['inbound_key']}" if base else None,
        meta_verify_token=row["meta_verify_token"] if kind == "meta" else None,
    )


async def _check_twilio(sid: str, token: str) -> None:
    async with httpx.AsyncClient(timeout=texts.TIMEOUT_SECONDS) as client:
        response = await client.get(f"{texts.TWILIO_API}/Accounts/{sid}.json", auth=(sid, token))
    if response.status_code != 200:
        raise HTTPException(422, "Twilio did not accept that Account SID and auth token.")


async def _check_meta(phone_id: str, token: str) -> None:
    async with httpx.AsyncClient(timeout=texts.TIMEOUT_SECONDS) as client:
        response = await client.get(
            f"{texts.META_API}/{phone_id}",
            params={"fields": "display_phone_number"},
            headers={"Authorization": f"Bearer {token}"},
        )
    if response.status_code != 200:
        raise HTTPException(
            422,
            "Meta did not accept that phone number ID and access token. Check both in"
            " WhatsApp Manager, and that the token has whatsapp_business_messaging.",
        )


@router.get("/integrations/text-messages", response_model=TextSetup)
async def text_setup(conn: Tx, caller: Caller, admin: Admin) -> TextSetup:
    row = await (await conn.execute("select * from text_message_setting")).fetchone()
    return _setup(dict(row) if row else None)


@router.put("/integrations/text-messages", response_model=TextSetup)
async def save_text_setup(body: TextSettings, conn: Tx, caller: Caller, admin: Admin) -> TextSetup:
    """Save the provider. New secrets are checked with the provider before they are kept."""
    saved = await (await conn.execute("select * from text_message_setting for update")).fetchone()
    old = dict(saved) if saved else {}
    same = old.get("provider") == body.provider
    try:
        if body.provider == "twilio":
            if not body.twilio_account_sid:
                raise HTTPException(422, "Enter the Twilio Account SID.")
            token = body.twilio_auth_token or (
                texts.unseal(old["twilio_token_sealed"])
                if same
                and old.get("twilio_token_sealed")
                and old.get("twilio_account_sid") == body.twilio_account_sid
                else None
            )
            if not token:
                raise HTTPException(422, "Enter the Twilio auth token.")
            if body.twilio_auth_token or not same:
                await _check_twilio(body.twilio_account_sid, token)
            if body.sms_enabled and not body.twilio_sms_from:
                raise HTTPException(
                    422, "SMS needs a Twilio number or messaging service to send from."
                )
            if body.whatsapp_enabled and not body.twilio_whatsapp_from:
                raise HTTPException(422, "WhatsApp needs the Twilio WhatsApp sender number.")
            sealed = {
                "twilio_token_sealed": texts.seal(token),
                "meta_token_sealed": None,
                "meta_app_secret_sealed": None,
            }
        else:
            if body.sms_enabled:
                raise HTTPException(422, "Meta sends WhatsApp only. Use Twilio for SMS.")
            if not body.meta_phone_number_id:
                raise HTTPException(422, "Enter the WhatsApp phone number ID.")
            token = body.meta_access_token or (
                texts.unseal(old["meta_token_sealed"])
                if same and old.get("meta_token_sealed")
                else None
            )
            secret = body.meta_app_secret or (
                texts.unseal(old["meta_app_secret_sealed"])
                if same and old.get("meta_app_secret_sealed")
                else None
            )
            if not token or not secret:
                raise HTTPException(422, "Enter the access token and the app secret.")
            if body.meta_access_token or not same:
                await _check_meta(body.meta_phone_number_id, token)
            sealed = {
                "twilio_token_sealed": None,
                "meta_token_sealed": texts.seal(token),
                "meta_app_secret_sealed": texts.seal(secret),
            }
    except httpx.TransportError:
        raise HTTPException(502, "Could not reach the provider to check the details.") from None

    fields = body.model_dump(exclude={"twilio_auth_token", "meta_access_token", "meta_app_secret"})
    if body.provider == "twilio":
        fields |= {
            "meta_phone_number_id": None,
            "meta_template_name": None,
            "meta_template_language": None,
        }
    else:
        fields |= {
            "twilio_account_sid": None,
            "twilio_sms_from": None,
            "twilio_whatsapp_from": None,
            "twilio_content_sid": None,
        }
    values = {
        **fields,
        **sealed,
        "inbound_key": old.get("inbound_key") or secrets.token_urlsafe(24),
        "meta_verify_token": (old.get("meta_verify_token") or secrets.token_urlsafe(24))
        if body.provider == "meta"
        else None,
    }
    columns = list(values)
    row = await (
        await conn.execute(
            f"insert into text_message_setting (org_id, updated_by, {', '.join(columns)})"
            f" values (%s, %s, {', '.join(['%s'] * len(columns))})"
            f" on conflict (org_id) do update set updated_by = excluded.updated_by, status = 'ok',"
            f" last_error = null, {', '.join(f'{c} = excluded.{c}' for c in columns)}"
            " returning *",
            (caller.org_id, caller.user_id, *values.values()),
        )
    ).fetchone()
    assert row is not None
    return _setup(dict(row))


@router.delete("/integrations/text-messages", status_code=204)
async def remove_text_setup(conn: Tx, caller: Caller, admin: Admin) -> Response:
    """Stop texting. Messages already sent and received stay on candidates' records."""
    await conn.execute("delete from text_message_setting")
    return Response(status_code=204)


# ---------------------------------------------------------------------------
# A candidate's texts
# ---------------------------------------------------------------------------


class TextConsent(BaseModel):
    granted: bool
    captured_via: str
    occurred_at: dt.datetime


class TextRow(BaseModel):
    id: uuid.UUID
    direction: Literal["out", "in"]
    channel: Channel
    phone: str
    body: str | None
    status: Literal["queued", "sending", "sent", "failed", "received"]
    as_template: bool
    error: str | None
    sent_by_name: str | None
    created_at: dt.datetime


class CandidateTexts(BaseModel):
    sms: bool
    whatsapp: bool
    phone: str | None
    consent: TextConsent | None
    messages: list[TextRow]


class NewText(BaseModel):
    channel: Channel
    body: str = Field(min_length=1, max_length=1600)
    application_id: uuid.UUID | None = None


class TextConsentChange(BaseModel):
    granted: bool
    how: str = Field(min_length=3, max_length=300)


async def _candidate_texts(conn: Tx, caller: Caller, candidate_id: uuid.UUID) -> CandidateTexts:
    allowed = await (
        await conn.execute("select can_access_candidate(%s) as ok", (candidate_id,))
    ).fetchone()
    if not allowed or not allowed["ok"]:
        raise HTTPException(404, "No such candidate.")
    options = await (
        await conn.execute("select * from texting_options(%s)", (caller.org_id,))
    ).fetchone()
    consent = await (
        await conn.execute("select * from text_consent(%s)", (candidate_id,))
    ).fetchone()
    country = await (
        await conn.execute(
            "select coalesce((select default_country_code from text_message_setting), '+91') as cc"
        )
    ).fetchone()
    phone = await (
        await conn.execute(
            "select p.phone from candidate_phone p"
            " where p.candidate_id = any(candidate_family(%s))"
            " order by p.is_primary desc, p.created_at desc limit 1",
            (candidate_id,),
        )
    ).fetchone()
    rows = await (
        await conn.execute(
            "select m.*, u.full_name as sent_by_name from text_message m"
            " left join app_user u on u.id = m.sent_by"
            " where m.candidate_id = any(candidate_family(%s)) order by m.created_at",
            (candidate_id,),
        )
    ).fetchall()
    assert options is not None and country is not None
    return CandidateTexts(
        sms=options["sms"],
        whatsapp=options["whatsapp"],
        phone=texts.normalise_phone(phone["phone"], country["cc"]) if phone else None,
        consent=TextConsent(**consent) if consent else None,
        messages=[TextRow(**{k: r[k] for k in TextRow.model_fields}) for r in rows],
    )


@router.get("/candidates/{candidate_id}/texts", response_model=CandidateTexts)
async def candidate_texts(candidate_id: uuid.UUID, conn: Tx, caller: Caller) -> CandidateTexts:
    return await _candidate_texts(conn, caller, candidate_id)


@router.post("/candidates/{candidate_id}/texts", response_model=CandidateTexts, status_code=201)
async def send_text(
    candidate_id: uuid.UUID, body: NewText, conn: Tx, caller: Caller
) -> CandidateTexts:
    current = await _candidate_texts(conn, caller, candidate_id)
    if not (current.sms if body.channel == "sms" else current.whatsapp):
        raise HTTPException(
            409,
            f"{'SMS' if body.channel == 'sms' else 'WhatsApp'} is not set up"
            " under Integrations → Text messages.",
        )
    if not current.consent or not current.consent.granted:
        raise HTTPException(
            409,
            "This candidate has not agreed to be texted. Record their"
            " agreement first, or email them.",
        )
    if not current.phone:
        raise HTTPException(409, "This candidate has no phone number we can text.")
    try:
        await conn.execute(
            "insert into text_message (org_id, candidate_id, application_id, direction, channel,"
            " phone, body, status, sent_by)"
            " values (%s, canonical_candidate(%s), %s, 'out', %s, %s, %s, 'queued', %s)",
            (
                caller.org_id,
                candidate_id,
                body.application_id,
                body.channel,
                current.phone,
                body.body.strip(),
                caller.user_id,
            ),
        )
    except psycopg.errors.InsufficientPrivilege:
        raise HTTPException(403, "You cannot write to this candidate.") from None
    return await _candidate_texts(conn, caller, candidate_id)


@router.post("/candidates/{candidate_id}/texts/consent", response_model=CandidateTexts)
async def change_consent(
    candidate_id: uuid.UUID, body: TextConsentChange, conn: Tx, caller: Caller
) -> CandidateTexts:
    """Record that the candidate agreed to texts, or no longer does, some other way than a form."""
    try:
        await conn.execute(
            "select record_text_consent(%s, %s, %s)", (candidate_id, body.granted, body.how)
        )
    except psycopg.errors.InsufficientPrivilege:
        raise HTTPException(403, "You cannot change this candidate.") from None
    return await _candidate_texts(conn, caller, candidate_id)


# ---------------------------------------------------------------------------
# Replies
# ---------------------------------------------------------------------------


async def _inbound(key: str) -> dict[str, Any]:
    if len(key) > 64:
        raise HTTPException(404)
    async with unscoped_tx() as conn:
        row = await (
            await conn.execute("select * from text_inbound_setting(%s)", (key,))
        ).fetchone()
    if row is None:
        raise HTTPException(404)
    return dict(row)


async def _store(org_id: uuid.UUID, channel: str, phone: str, body: str, provider_id: str) -> None:
    async with unscoped_tx() as conn:
        await conn.execute(
            "select text_inbound(%s, %s, %s, %s, %s)", (org_id, channel, phone, body, provider_id)
        )


@webhooks.post("/twilio/{key}")
async def twilio_inbound(key: str, request: Request) -> Response:
    setting = await _inbound(key)
    if setting["provider"] != "twilio" or not setting["twilio_token_sealed"]:
        raise HTTPException(404)
    form = {k: str(v) for k, v in (await request.form()).items()}
    # Twilio signs the address it was given, which is the site's, not ours behind a proxy.
    url = f"{site_address() or str(request.base_url).rstrip('/')}{request.url.path}"
    if not texts.twilio_signed(
        texts.unseal(setting["twilio_token_sealed"]),
        url,
        form,
        request.headers.get("x-twilio-signature", ""),
    ):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Bad signature.")
    sender = form.get("From", "")
    channel = "whatsapp" if sender.startswith("whatsapp:") else "sms"
    if form.get("Body"):
        await _store(
            setting["org_id"],
            channel,
            sender.removeprefix("whatsapp:"),
            form["Body"],
            form.get("MessageSid", ""),
        )
    return Response('<?xml version="1.0" encoding="UTF-8"?><Response/>', media_type="text/xml")


@webhooks.get("/meta/{key}")
async def meta_verify(key: str, request: Request) -> Response:
    """Meta's one-time check that this address is ours."""
    setting = await _inbound(key)
    params = request.query_params
    if (
        setting["provider"] == "meta"
        and params.get("hub.mode") == "subscribe"
        and secrets.compare_digest(
            params.get("hub.verify_token", ""), setting["meta_verify_token"] or ""
        )
    ):
        return Response(params.get("hub.challenge", ""), media_type="text/plain")
    raise HTTPException(status.HTTP_403_FORBIDDEN, "Wrong verify token.")


@webhooks.post("/meta/{key}")
async def meta_inbound(key: str, request: Request) -> Response:
    setting = await _inbound(key)
    if setting["provider"] != "meta" or not setting["meta_app_secret_sealed"]:
        raise HTTPException(404)
    raw = await request.body()
    if not texts.meta_signed(
        texts.unseal(setting["meta_app_secret_sealed"]),
        raw,
        request.headers.get("x-hub-signature-256", ""),
    ):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Bad signature.")
    try:
        import json

        payload = json.loads(raw)
    except ValueError:
        raise HTTPException(400, "Not JSON.") from None
    for phone, text, message_id in texts.meta_messages(payload):
        await _store(setting["org_id"], "whatsapp", phone, text, message_id)
    return Response(status_code=200)
