"""Import replies from a configured TLS mailbox without changing mailbox flags.

Thread only via an outbound Message-ID visible to the configured organization
member, and require the sender to be one of that message's recipients. Unmatched
mail stays in the mailbox. Email content never grants account access.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import imaplib
import logging
import re
import ssl
import uuid
from dataclasses import dataclass
from email import policy
from email.parser import BytesParser
from email.utils import getaddresses, parsedate_to_datetime
from html.parser import HTMLParser

from ats.config import Settings, settings
from ats.db import Conn, Principal, tenant_tx

logger = logging.getLogger("ats.mail_receiving")
MESSAGE_ID = re.compile(r"<[^<>\s]{1,500}>")


class _Text(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.hidden = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"script", "style"}:
            self.hidden += 1
        if tag in {"br", "p", "div", "li"} and not self.hidden:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in {"script", "style"}:
            self.hidden = max(0, self.hidden - 1)

    def handle_data(self, data: str) -> None:
        if not self.hidden:
            self.parts.append(data)


@dataclass(frozen=True)
class Reply:
    sender: str
    recipients: list[str]
    subject: str
    body: str
    message_id: str
    references: list[str]
    sent_at: dt.datetime | None


def parse_reply(raw: bytes) -> Reply | None:
    try:
        return _parse_reply(raw)
    except (ValueError, LookupError):
        return None


def _parse_reply(raw: bytes) -> Reply | None:
    message = BytesParser(policy=policy.default).parsebytes(raw)
    senders = getaddresses([str(h) for h in message.get_all("From", [])])
    if len(senders) != 1 or "@" not in senders[0][1]:
        return None
    refs = MESSAGE_ID.findall(str(message.get("In-Reply-To", "")))
    refs += list(reversed(MESSAGE_ID.findall(str(message.get("References", "")))))
    if not refs or len(refs) > 100:
        return None
    body_part = message.get_body(preferencelist=("plain", "html"))
    if body_part is None:
        return None
    content = body_part.get_content()
    if not isinstance(content, str):
        return None
    if body_part.get_content_subtype() == "html":
        text = _Text()
        text.feed(content)
        content = "".join(text.parts)
    body = content.strip()[:20000]
    if not body:
        return None
    ids = MESSAGE_ID.findall(str(message.get("Message-ID", "")))
    sent_at = None
    try:
        date = parsedate_to_datetime(str(message.get("Date", "")))
        if date.tzinfo:
            sent_at = date
    except (ValueError, TypeError, OverflowError):
        pass
    return Reply(
        sender=senders[0][1].strip().casefold(),
        recipients=[
            email
            for _, email in getaddresses(
                [str(h) for h in message.get_all("To", []) + message.get_all("Cc", [])]
            )
            if "@" in email
        ][:50],
        subject=str(message.get("Subject", ""))[:300],
        body=body,
        message_id=ids[0] if len(ids) == 1 else "sha256:" + hashlib.sha256(raw).hexdigest(),
        references=list(dict.fromkeys(refs)),
        sent_at=sent_at,
    )


async def ingest_reply(conn: Conn, principal: Principal, raw: bytes) -> str:
    reply = parse_reply(raw)
    if reply is None:
        return "unmatched"
    # Do not infer an organization or candidate from an untrusted From header.
    rows = await (
        await conn.execute(
            "select m.conversation_id,m.provider_message_id from message m"
            " join conversation c on c.id=m.conversation_id"
            " where m.direction='outbound'"
            " and (m.delivery_started_at is not null or m.status in ('sent','delivered'))"
            " and m.provider_message_id=any(%s) and can_access_candidate(c.candidate_id,true)"
            " and exists(select 1 from unnest(m.to_addresses) address where lower(address)=%s)",
            (reply.references, reply.sender),
        )
    ).fetchall()
    conversations = {row["conversation_id"] for row in rows}
    if len(conversations) != 1:
        return "unmatched"
    conversation_id = conversations.pop()
    parent = next(
        ref for ref in reply.references if any(r["provider_message_id"] == ref for r in rows)
    )
    row = await (
        await conn.execute(
            "insert into message(org_id,conversation_id,direction,status,from_address,to_addresses,"
            "subject,body_text,provider,provider_message_id,in_reply_to,sent_at)"
            " values(%s,%s,'inbound','received',%s,%s,%s,%s,'imap',%s,%s,%s)"
            " on conflict do nothing returning id",
            (
                principal.org_id,
                conversation_id,
                reply.sender,
                reply.recipients or [settings().imap_reply_address or "undisclosed@invalid"],
                reply.subject,
                reply.body,
                reply.message_id,
                parent,
                reply.sent_at,
            ),
        )
    ).fetchone()
    return "received" if row else "duplicate"


def _fetch(
    cfg: Settings, validity: str | None, last_uid: int
) -> tuple[str, list[tuple[int, bytes | None]]]:
    # PEEK plus readonly prevents the worker from changing read/unread state.
    with imaplib.IMAP4_SSL(
        cfg.imap_host, cfg.imap_port, ssl_context=ssl.create_default_context(), timeout=20
    ) as mailbox:
        mailbox.login(cfg.imap_username, cfg.imap_password)
        name = '"' + cfg.imap_mailbox.replace("\\", "\\\\").replace('"', '\\"') + '"'
        status, _ = mailbox.select(name, readonly=True)
        if status != "OK":
            raise ValueError("The configured mailbox could not be opened.")
        uid_data = mailbox.response("UIDVALIDITY")[1]
        if not uid_data or not uid_data[0]:
            raise ValueError("The mailbox did not provide UIDVALIDITY.")
        current = uid_data[0].decode("ascii")
        after = last_uid if current == validity else 0
        status, data = mailbox.uid("search", "UID", f"{after + 1}:*")
        if status != "OK":
            raise ValueError("The mailbox search failed.")
        uids = sorted(int(uid) for uid in (data[0] or b"").split() if int(uid) > after)[:50]
        messages: list[tuple[int, bytes | None]] = []
        batch_bytes = 0
        for uid in uids:
            if batch_bytes >= 16 * 1024 * 1024:
                break
            status, size_data = mailbox.uid("fetch", str(uid), "(RFC822.SIZE)")
            info = b" ".join(part for part in size_data if isinstance(part, bytes))
            size = re.search(rb"RFC822.SIZE (\d+)", info)
            if status != "OK" or size is None:
                break  # Retry this UID; never advance past a transient failure.
            if int(size[1]) > cfg.imap_max_message_bytes:
                messages.append((uid, None))
                continue
            status, fetched = mailbox.uid("fetch", str(uid), "(BODY.PEEK[])")
            payloads = [part[1] for part in fetched if isinstance(part, tuple)]
            if status != "OK" or len(payloads) != 1:
                break
            raw = payloads[0]
            batch_bytes += len(raw)
            messages.append((uid, raw if len(raw) <= cfg.imap_max_message_bytes else None))
        return current, messages


async def receive_replies() -> None:
    cfg = settings()
    if cfg.inbound_email_backend == "disabled":
        return
    if not all((cfg.imap_host, cfg.imap_username, cfg.imap_password, cfg.imap_reply_address)):
        raise ValueError("Configure IMAP host, credentials and reply address.")
    principal = Principal(uuid.UUID(cfg.imap_org_id), uuid.UUID(cfg.imap_user_id))
    key = hashlib.sha256(
        f"{cfg.imap_host}:{cfg.imap_port}/{cfg.imap_username}/{cfg.imap_mailbox}".encode()
    ).hexdigest()
    async with tenant_tx(principal) as conn:
        member = await (
            await conn.execute(
                "select 1 from membership where org_id=%s and user_id=%s and is_active"
                " and role in ('owner','admin','recruiter')",
                (principal.org_id, principal.user_id),
            )
        ).fetchone()
        if not member:
            raise ValueError("The mail worker needs an active recruiting member.")
        cursor = await (
            await conn.execute(
                "select uid_validity,last_uid from mailbox_cursor"
                " where org_id=%s and mailbox_key=%s",
                (principal.org_id, key),
            )
        ).fetchone()
    validity, messages = await asyncio.to_thread(
        _fetch,
        cfg,
        cursor["uid_validity"] if cursor else None,
        cursor["last_uid"] if cursor else 0,
    )
    for uid, raw in messages:
        async with tenant_tx(principal) as conn:
            outcome = await ingest_reply(conn, principal, raw) if raw is not None else "oversized"
            await conn.execute(
                "insert into mailbox_cursor(org_id,mailbox_key,uid_validity,last_uid)"
                " values(%s,%s,%s,%s) on conflict(org_id,mailbox_key) do update"
                " set last_uid=case when mailbox_cursor.uid_validity=excluded.uid_validity"
                " then greatest(mailbox_cursor.last_uid,excluded.last_uid)"
                " else excluded.last_uid end,"
                " uid_validity=excluded.uid_validity,updated_at=now()",
                (principal.org_id, key, validity, uid),
            )
        logger.info("Mailbox reply processing: %s", outcome)
