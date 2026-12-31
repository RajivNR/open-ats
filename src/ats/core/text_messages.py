"""SMS and WhatsApp to and from candidates, through Twilio or Meta (migration 0121).

Sending: the worker claims queued messages (claim_text_messages) and posts
each to the organization's provider. WhatsApp lets a business write freely
only within 24 hours of the person's last message; outside it, the message
goes as the organization's approved template with the text as its one
variable ({{1}}), or is refused before sending when there is no template.

Receiving: each provider calls a webhook ending in the organization's inbound
key. Twilio signs with HMAC-SHA1 of the address and form fields under the auth
token; Meta signs the raw body with HMAC-SHA256 under the app secret. Nothing
unsigned is stored.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import re
from typing import Any

import httpx

from ats.config import settings
from ats.core import installation_keys, sealing
from ats.db import unscoped_tx

log = logging.getLogger("ats.texts")

TWILIO_API = "https://api.twilio.com/2010-04-01"
META_API = "https://graph.facebook.com/v21.0"
TIMEOUT_SECONDS = 15
NO_TEMPLATE = (
    "WhatsApp only allows a business to start a conversation with an approved template, and"
    " this candidate has not written in the last 24 hours. Add a template under Integrations"
    " → Text messages, or send an SMS."
)


class TextProviderError(Exception):
    def __init__(self, message: str, retry: bool = False) -> None:
        super().__init__(message)
        self.retry = retry


def _keys() -> str:
    return installation_keys.keys(settings().texting_secret_keys, "texting")


def seal(secret: str) -> str:
    return sealing.seal(secret, _keys(), "TEXTING_SECRET_KEYS")


def unseal(sealed: str) -> str:
    return sealing.unseal(sealed, _keys(), "TEXTING_SECRET_KEYS")


def normalise_phone(raw: str, default_country_code: str) -> str | None:
    """A number as +<country><number>, or None when it cannot be one.

    "+91 98765 43210", "0091 98765 43210", "098765 43210" and "98765 43210"
    (with +91 as the default) all become +919876543210.
    """
    text = raw.strip()
    digits = re.sub(r"[^0-9]", "", text)
    if text.startswith("+"):
        number = "+" + digits
    elif digits.startswith("00"):
        number = "+" + digits[2:]
    else:
        number = default_country_code + digits.lstrip("0")
    return number if re.fullmatch(r"\+[0-9]{8,15}", number) else None


# ---------------------------------------------------------------------------
# Sending
# ---------------------------------------------------------------------------


async def _twilio(client: httpx.AsyncClient, row: dict[str, Any]) -> tuple[str, bool]:
    sid = row["twilio_account_sid"]
    token = unseal(row["twilio_token_sealed"])
    form: dict[str, str] = {}
    template = False
    if row["channel"] == "whatsapp":
        if not row["twilio_whatsapp_from"]:
            raise TextProviderError("No WhatsApp sender number is set for Twilio.")
        form["From"] = f"whatsapp:{row['twilio_whatsapp_from']}"
        form["To"] = f"whatsapp:{row['phone']}"
        if row["window_open"]:
            form["Body"] = row["body"]
        elif row["twilio_content_sid"]:
            form["ContentSid"] = row["twilio_content_sid"]
            form["ContentVariables"] = json.dumps({"1": row["body"]})
            template = True
        else:
            raise TextProviderError(NO_TEMPLATE)
    else:
        sender = row["twilio_sms_from"]
        if not sender:
            raise TextProviderError("No SMS sender number is set for Twilio.")
        form["MessagingServiceSid" if sender.startswith("MG") else "From"] = sender
        form["To"] = row["phone"]
        form["Body"] = row["body"]
    response = await client.post(
        f"{TWILIO_API}/Accounts/{sid}/Messages.json", data=form, auth=(sid, token)
    )
    if response.status_code in (200, 201):
        return str(response.json().get("sid", "")), template
    body = _json(response)
    message = body.get("message") or response.text[:200]
    raise TextProviderError(
        f"Twilio refused the message ({body.get('code', response.status_code)}): {message}",
        retry=response.status_code == 429 or response.status_code >= 500,
    )


async def _meta(client: httpx.AsyncClient, row: dict[str, Any]) -> tuple[str, bool]:
    token = unseal(row["meta_token_sealed"])
    payload: dict[str, Any] = {"messaging_product": "whatsapp", "to": row["phone"].lstrip("+")}
    template = False
    if row["window_open"]:
        payload |= {"type": "text", "text": {"body": row["body"], "preview_url": False}}
    elif row["meta_template_name"]:
        payload |= {
            "type": "template",
            "template": {
                "name": row["meta_template_name"],
                "language": {"code": row["meta_template_language"] or "en"},
                "components": [
                    {"type": "body", "parameters": [{"type": "text", "text": row["body"]}]}
                ],
            },
        }
        template = True
    else:
        raise TextProviderError(NO_TEMPLATE)
    response = await client.post(
        f"{META_API}/{row['meta_phone_number_id']}/messages",
        json=payload,
        headers={"Authorization": f"Bearer {token}"},
    )
    if response.status_code == 200:
        messages = _json(response).get("messages") or [{}]
        return str(messages[0].get("id", "")), template
    error = _json(response).get("error") or {}
    raise TextProviderError(
        f"WhatsApp refused the message ({error.get('code', response.status_code)}):"
        f" {error.get('message') or response.text[:200]}",
        retry=response.status_code == 429 or response.status_code >= 500,
    )


def _json(response: httpx.Response) -> dict[str, Any]:
    try:
        body = response.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


async def deliver_text_messages(limit: int = 50) -> int:
    """Send what is queued. Returns how many were sent."""
    async with unscoped_tx() as conn:
        rows = await (
            await conn.execute("select * from claim_text_messages(%s)", (limit,))
        ).fetchall()
    if not rows:
        return 0
    sent = 0
    async with httpx.AsyncClient(timeout=TIMEOUT_SECONDS) as client:
        for raw in rows:
            row = dict(raw)
            provider_id, template, error, retry = None, False, None, False
            try:
                if row["provider"] is None:
                    raise TextProviderError(
                        "Text messages are no longer set up for this organization."
                    )
                if row["channel"] == "sms" and row["provider"] != "twilio":
                    raise TextProviderError("SMS needs Twilio; Meta sends WhatsApp only.")
                send = _twilio if row["provider"] == "twilio" else _meta
                provider_id, template = await send(client, row)
            except TextProviderError as exc:
                error, retry = str(exc), exc.retry
            except httpx.TransportError as exc:
                error, retry = f"Could not reach the provider: {type(exc).__name__}", True
            except Exception as exc:  # noqa: BLE001 - one bad row must not stop the rest
                error = f"{type(exc).__name__}: {exc}"
            async with unscoped_tx() as conn:
                await conn.execute(
                    "select finish_text_message(%s, %s, %s, %s, %s, %s)",
                    (row["id"], error is None, provider_id, error, template, retry),
                )
            if error:
                log.info("Text message %s failed: %s", row["id"], error)
            sent += int(error is None)
    return sent


# ---------------------------------------------------------------------------
# Webhook signatures
# ---------------------------------------------------------------------------


def twilio_signature(token: str, url: str, params: dict[str, str]) -> str:
    """What Twilio puts in X-Twilio-Signature for this request."""
    data = url + "".join(f"{key}{params[key]}" for key in sorted(params))
    digest = hmac.new(token.encode(), data.encode(), hashlib.sha1).digest()
    return base64.b64encode(digest).decode()


def twilio_signed(token: str, url: str, params: dict[str, str], signature: str) -> bool:
    return hmac.compare_digest(twilio_signature(token, url, params), signature or "")


def meta_signature(app_secret: str, body: bytes) -> str:
    return "sha256=" + hmac.new(app_secret.encode(), body, hashlib.sha256).hexdigest()


def meta_signed(app_secret: str, body: bytes, signature: str) -> bool:
    return hmac.compare_digest(meta_signature(app_secret, body), signature or "")


def meta_messages(payload: dict[str, Any]) -> list[tuple[str, str, str]]:
    """(from, text, message id) for each text message in a Meta webhook body."""
    found = []
    for entry in payload.get("entry") or []:
        for change in entry.get("changes") or []:
            for message in (change.get("value") or {}).get("messages") or []:
                text = (message.get("text") or {}).get("body")
                if message.get("type") == "button":
                    text = (message.get("button") or {}).get("text")
                if text and message.get("from"):
                    found.append((str(message["from"]), str(text), str(message.get("id", ""))))
    return found
