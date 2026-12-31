"""Messages to Slack, Teams, Discord and Telegram channels when something happens in hiring.

Channels and their events are set up by an administrator (migration 0106).
Events are queued with webhook events, holding identifiers only; this module
writes the words when it sends them. A candidate's name goes in only when the
channel was set to show names, and never once the person has been erased.

Slack takes an incoming webhook address (hooks.slack.com). Teams takes the
address of a Workflows flow that posts to a channel when a webhook request is
received; it expects an Adaptive Card. Discord takes a channel's webhook
address, and is sent plain text with mentions switched off, so a name in a
message can never ping @everyone. Telegram takes a bot's sendMessage address
with the chat ID (migration 0118), and is sent text with no formatting. The
address is checked against the server's own network before every send, as
webhook addresses are.
"""

from __future__ import annotations

import logging
import re
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx

from ats.config import settings
from ats.core import installation_keys, sealing
from ats.core.email_config import site_address
from ats.core.webhooks import UnsafeWebhookUrl, check_destination
from ats.db import unscoped_tx

log = logging.getLogger("ats.chat")

# What a channel can hear: the pipeline's events, but not erasure, which is
# for connected systems to act on rather than for people to read.
CHAT_EVENTS = (
    "application.created",
    "application.stage_changed",
    "application.on_hold",
    "application.rejected",
    "application.withdrawn",
    "application.hired",
    "offer.extended",
    "offer.accepted",
    "offer.declined",
    "onboarding.started",
)
TIMEOUT_SECONDS = 10


class BadChannelUrl(ValueError):
    pass


def _keys() -> str:
    return installation_keys.keys(settings().chat_secret_keys, "chat")


def seal_url(url: str) -> str:
    return sealing.seal(url, _keys(), "CHAT_SECRET_KEYS")


def open_url(sealed: str) -> str:
    return sealing.unseal(sealed, _keys(), "CHAT_SECRET_KEYS")


DISCORD_HOSTS = {"discord.com", "discordapp.com", "ptb.discord.com", "canary.discord.com"}
TELEGRAM_PATH = re.compile(r"^/bot\d{5,15}:[A-Za-z0-9_-]{30,60}/sendMessage$")
TELEGRAM_CHAT = re.compile(r"^(-?\d{1,20}|@[A-Za-z][A-Za-z0-9_]{4,31})$")
# Discord reads these as markdown; escaped, a job called "C_ and *nix" reads as written.
DISCORD_MARKDOWN = re.compile(r"([\\*_~|`>#-])")


def telegram_chat(url: str) -> str | None:
    """The chat a Telegram address posts to."""
    chats = parse_qs(urlsplit(url).query).get("chat_id") or []
    return chats[0] if len(chats) == 1 and TELEGRAM_CHAT.match(chats[0]) else None


def url_hint(url: str) -> str:
    """Enough to recognise the address in a list, never enough to post to it."""
    parts = urlsplit(url)
    if parts.hostname == "api.telegram.org":
        # The bot token is in the path: show only which chat it posts to.
        return f"Telegram chat {telegram_chat(url) or '?'}"
    return f"{parts.hostname}/…{parts.path[-4:]}" if parts.path else str(parts.hostname)


async def check_channel_url(kind: str, url: str) -> str:
    """The address, trimmed, if it is one this kind of channel can use."""
    url = url.strip()
    host = (urlsplit(url).hostname or "").lower()
    path = urlsplit(url).path
    if kind == "slack" and host != "hooks.slack.com":
        raise BadChannelUrl(
            "Use the channel's incoming webhook address from Slack: it starts with"
            " https://hooks.slack.com/."
        )
    if kind == "discord" and (host not in DISCORD_HOSTS or not path.startswith("/api/webhooks/")):
        raise BadChannelUrl(
            "Use the channel's webhook address from Discord (Edit channel, Integrations,"
            " Webhooks, Copy webhook URL): it starts with https://discord.com/api/webhooks/."
        )
    if kind == "telegram" and (
        host != "api.telegram.org" or not TELEGRAM_PATH.match(path) or telegram_chat(url) is None
    ):
        raise BadChannelUrl(
            "Check the bot token from @BotFather (digits, a colon, then letters) and the chat"
            " ID (a number such as -1001234567890, or @channelname)."
        )
    try:
        await check_destination(url)
    except UnsafeWebhookUrl as exc:
        raise BadChannelUrl(str(exc)) from None
    return url


def message(
    event_type: str,
    data: dict[str, Any],
    job_title: str | None,
    candidate_name: str | None,
) -> tuple[str, str | None]:
    """The sentence for an event, and the page in openATS it is about."""
    job = job_title or "a job"
    who = candidate_name or "A candidate"
    whom = candidate_name or "a candidate"
    stage = ((data.get("to_stage") or {}).get("name")) or "the next stage"
    text = {
        "test": "openATS is connected to this channel. Hiring updates you choose will appear here.",
        "application.created": f"New application for {job}"
        + (f" from {candidate_name}." if candidate_name else "."),
        "application.stage_changed": f"{who} moved to {stage} for {job}.",
        "application.on_hold": f"{who} was put on hold for {job}.",
        "application.rejected": f"{who} is no longer being considered for {job}.",
        "application.withdrawn": f"{who} withdrew from {job}.",
        "application.hired": f"Hired for {job}: {whom}.",
        "offer.extended": f"An offer for {job} went to {whom}.",
        "offer.accepted": f"{who} accepted the offer for {job}.",
        "offer.declined": f"{who} declined the offer for {job}.",
        "onboarding.started": f"Getting ready for a new starter on {job}.",
    }.get(event_type, f"{event_type} on {job}.")
    base = site_address()
    link = None
    if base and data.get("candidate_id") and candidate_name:
        link = f"{base}/candidates/{data['candidate_id']}"
    elif base and data.get("job_id"):
        link = f"{base}/jobs/{data['job_id']}"
    elif base:
        link = base
    return text, link


def payload(kind: str, text: str, link: str | None, url: str = "") -> dict[str, Any]:
    """The body each service expects."""
    if kind == "discord":
        safe = DISCORD_MARKDOWN.sub(r"\\\1", text)
        content = f"{safe}\n<{link}>" if link else safe
        return {"content": content[:2000], "allowed_mentions": {"parse": []}}
    if kind == "telegram":
        # No parse_mode: Telegram shows the text exactly as sent.
        return {
            "chat_id": telegram_chat(url),
            "text": f"{text}\n{link}" if link else text,
            "link_preview_options": {"is_disabled": True},
        }
    if kind == "slack":
        # Slack reads &, < and > as markup, so a job called "R&D" is escaped.
        safe = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        return {"text": f"{safe} <{link}|Open in openATS>" if link else safe}
    card: dict[str, Any] = {
        "$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
        "type": "AdaptiveCard",
        "version": "1.4",
        "body": [{"type": "TextBlock", "text": text, "wrap": True}],
    }
    if link:
        card["actions"] = [{"type": "Action.OpenUrl", "title": "Open in openATS", "url": link}]
    return {
        "type": "message",
        "attachments": [
            {"contentType": "application/vnd.microsoft.card.adaptive", "content": card}
        ],
    }


async def _send(
    client: httpx.AsyncClient, row: dict[str, Any]
) -> tuple[bool, int | None, str | None]:
    try:
        url = open_url(row["url_sealed"])
        await check_destination(url)
    except (sealing.CannotOpen, sealing.KeysUnusable, UnsafeWebhookUrl) as exc:
        return False, None, str(exc)
    data = row["data"] or {}
    async with unscoped_tx() as conn:
        context = await (
            await conn.execute(
                "select * from chat_message_context(%s, %s, %s, %s)",
                (row["org_id"], data.get("job_id"), data.get("candidate_id"), row["include_names"]),
            )
        ).fetchone()
    text, link = message(
        row["event_type"],
        data,
        context["job_title"] if context else None,
        context["candidate_name"] if context else None,
    )
    try:
        response = await client.post(url, json=payload(row["kind"], text, link, url))
    except httpx.HTTPError as exc:
        # The address is a secret: say what failed, never where.
        return False, None, f"{type(exc).__name__} sending to {url_hint(url)}"
    if 200 <= response.status_code < 300:
        return True, response.status_code, None
    return False, response.status_code, f"The service answered {response.status_code}."


async def deliver_chat_messages(limit: int = 50) -> int:
    """Send what is due. Returns how many were delivered."""
    async with unscoped_tx() as conn:
        rows = await (
            await conn.execute("select * from claim_chat_deliveries(%s)", (limit,))
        ).fetchall()
    if not rows:
        return 0
    delivered = 0
    async with httpx.AsyncClient(timeout=TIMEOUT_SECONDS, follow_redirects=False) as client:
        for row in rows:
            ok, status_code, error = await _send(client, dict(row))
            async with unscoped_tx() as conn:
                await conn.execute(
                    "select finish_chat_delivery(%s, %s, %s, %s)",
                    (row["id"], ok, status_code, error),
                )
            if not ok:
                log.info("Chat message %s failed: %s", row["id"], error)
            delivered += int(ok)
    return delivered
