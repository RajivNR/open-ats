"""Webhook delivery: signed, retried, and never aimed at the server's own network.

Events are queued by database triggers (migration 0044) in the transaction that
caused them; this module sends what is due and records how it went.

Each request carries `ATS-Signature: t=<unix seconds>,v1=<hex>`, where the hex
is HMAC-SHA256 over `<t>.<body>` with the endpoint's secret. A receiver checks
the signature and that `t` is recent, which rejects forged and replayed calls.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import ipaddress
import json
import logging
import secrets
import time
from typing import Any
from urllib.parse import urlsplit

import httpx

from ats.config import settings
from ats.db import unscoped_tx

log = logging.getLogger("ats.webhooks")

EVENT_TYPES = (
    "application.created",
    "application.stage_changed",
    "application.on_hold",
    "application.resumed",
    "application.rejected",
    "application.withdrawn",
    "application.reopened",
    "application.hired",
    "offer.extended",
    "offer.accepted",
    "offer.declined",
    "onboarding.started",
    "candidate.erased",
)
TIMEOUT_SECONDS = 10


class UnsafeWebhookUrl(ValueError):
    pass


def new_secret() -> str:
    return "whsec_" + secrets.token_urlsafe(32)


def signature(secret: str, timestamp: int, body: bytes) -> str:
    digest = hmac.new(secret.encode(), f"{timestamp}.".encode() + body, hashlib.sha256)
    return f"t={timestamp},v1={digest.hexdigest()}"


def check_url_shape(url: str) -> None:
    """Refuse URLs that could never be a safe public receiver, before any lookup."""
    parts = urlsplit(url)
    if parts.scheme not in ("https", "http") or not parts.hostname:
        raise UnsafeWebhookUrl("Use an http or https URL with a host name.")
    if parts.username or parts.password:
        raise UnsafeWebhookUrl("Put credentials in the receiver's configuration, not the URL.")
    if parts.scheme == "http" and not settings().webhook_allow_private_addresses:
        raise UnsafeWebhookUrl("Webhooks must use https.")


async def check_destination(url: str) -> None:
    """Resolve the host and refuse internal addresses.

    Checked immediately before each delivery as well as when the URL is saved,
    because what a name resolves to can change after it was accepted.
    """
    check_url_shape(url)
    if settings().webhook_allow_private_addresses:
        return
    parts = urlsplit(url)
    host = parts.hostname or ""
    port = parts.port or (443 if parts.scheme == "https" else 80)
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, port)
    except OSError as exc:
        raise UnsafeWebhookUrl(f"The host {host} could not be resolved.") from exc
    for info in infos:
        address = ipaddress.ip_address(info[4][0])
        if not address.is_global or address.is_multicast:
            raise UnsafeWebhookUrl(f"{host} resolves to a private or reserved address.")


async def _send(
    client: httpx.AsyncClient, row: dict[str, Any]
) -> tuple[bool, int | None, str | None]:
    try:
        await check_destination(row["url"])
    except UnsafeWebhookUrl as exc:
        return False, None, str(exc)
    body = json.dumps(row["payload"], separators=(",", ":"), default=str).encode()
    timestamp = int(time.time())
    headers = {
        "Content-Type": "application/json",
        "User-Agent": "ATS-Webhooks/1",
        "ATS-Event-Type": row["event_type"],
        "ATS-Event-Id": str(row["event_id"]),
        "ATS-Delivery-Id": str(row["id"]),
        "ATS-Delivery-Attempt": str(row["attempts"]),
        "ATS-Signature": signature(row["secret"], timestamp, body),
    }
    try:
        response = await client.post(row["url"], content=body, headers=headers)
    except httpx.HTTPError as exc:
        return False, None, f"{type(exc).__name__}: {exc}"[:500]
    if 200 <= response.status_code < 300:
        return True, response.status_code, None
    return False, response.status_code, f"The receiver answered {response.status_code}."


async def deliver_webhooks(limit: int = 50) -> int:
    """Send what is due. Returns how many were delivered."""
    async with unscoped_tx() as conn:
        rows = await (
            await conn.execute("select * from claim_webhook_deliveries(%s)", (limit,))
        ).fetchall()
    if not rows:
        return 0
    delivered = 0
    # Redirects are not followed: a receiver moving is a configuration change,
    # and following one would let an allowed host bounce the request elsewhere.
    async with httpx.AsyncClient(timeout=TIMEOUT_SECONDS, follow_redirects=False) as client:
        for row in rows:
            ok, status_code, error = await _send(client, dict(row))
            async with unscoped_tx() as conn:
                await conn.execute(
                    "select finish_webhook_delivery(%s, %s, %s, %s)",
                    (row["id"], ok, status_code, error),
                )
            if not ok:
                log.info("Webhook delivery %s failed: %s", row["id"], error)
            delivered += int(ok)
    return delivered
