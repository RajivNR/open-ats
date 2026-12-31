"""SMTP delivery and an outbox that never mistakes local logging for sending."""

from __future__ import annotations

import asyncio
import logging
import smtplib
import socket
import ssl
import uuid
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import formatdate, make_msgid

from ats.core import storage
from ats.core.email_config import (
    SmtpConfig,
    UnsafeMailServer,
    check_mail_server,
    sending_config,
    server_config,
    site_address,
)
from ats.db import Principal, tenant_tx, unscoped_tx

log = logging.getLogger("ats.mail")


@dataclass(frozen=True)
class Attachment:
    """One file sent with a message: its name as the recipient sees it."""

    filename: str
    content_type: str
    data: bytes


def compose(
    *,
    to: list[str],
    subject: str,
    body_text: str,
    from_address: str,
    reply_to: str,
    message_id: str,
    calendar: tuple[str, str] | None = None,
    attachment: Attachment | None = None,
) -> EmailMessage:
    """The message as it goes on the wire.

    An invitation is a text/calendar alternative carrying its METHOD, which is
    what Gmail and Outlook act on, plus the same body as an .ics attachment for
    clients that only look at attachments.
    """
    message = EmailMessage()
    message["From"] = from_address
    message["Reply-To"] = reply_to
    message["To"] = ", ".join(to)
    message["Subject"] = subject
    message["Date"] = formatdate(localtime=False)
    message["Message-ID"] = message_id
    message.set_content(body_text)
    if calendar is not None:
        method, ics = calendar
        message.add_alternative(ics, subtype="calendar", params={"method": method})
        message.add_attachment(
            ics.encode("utf-8"), maintype="application", subtype="ics", filename="invite.ics"
        )
    if attachment is not None:
        maintype, _, subtype = attachment.content_type.partition("/")
        message.add_attachment(
            attachment.data, maintype=maintype, subtype=subtype or "octet-stream",
            filename=attachment.filename,
        )
    return message


def smtp_problem(exc: BaseException, config: SmtpConfig) -> str:
    """What went wrong talking to the mail server, in words someone can act on."""
    where = f"{config.host} on port {config.port}"
    if isinstance(exc, UnsafeMailServer):
        return str(exc)
    if isinstance(exc, smtplib.SMTPAuthenticationError):
        return (
            "The mail server turned down the username or password. Gmail and Microsoft 365 need"
            " an app password rather than your usual one."
        )
    if isinstance(exc, smtplib.SMTPSenderRefused):
        return (
            f"The mail server would not send from {config.from_address}. Use an address this"
            " account is allowed to send from."
        )
    if isinstance(exc, smtplib.SMTPRecipientsRefused):
        return "The mail server refused the address it was sent to."
    if isinstance(exc, smtplib.SMTPNotSupportedError):
        if "AUTH" in str(exc):
            return (
                "The mail server does not take a username and password here. Check the port,"
                " or leave the username empty."
            )
        return "The mail server does not offer STARTTLS on this port. Try TLS on port 465."
    if isinstance(exc, ssl.SSLError):
        return (
            "The secure connection failed. Most servers use STARTTLS on port 587, or TLS on"
            " port 465."
        )
    if isinstance(exc, (socket.timeout, TimeoutError)):
        return f"{where} did not answer in time. Check the server name and port."
    if isinstance(exc, socket.gaierror):
        return f"No mail server called {config.host} could be found. Check the name."
    if isinstance(exc, (ConnectionError, smtplib.SMTPConnectError, smtplib.SMTPServerDisconnected)):
        return f"Could not connect to {where}. Check the server name, port and security."
    if isinstance(exc, smtplib.SMTPException):
        return f"The mail server said: {exc}"[:300]
    return f"Sending failed: {exc}"[:300]


class SmtpEmailSender:
    def __init__(self, config: SmtpConfig) -> None:
        self.config = config

    async def send(
        self,
        *,
        to: list[str],
        subject: str,
        body_text: str,
        from_address: str,
        message_id: str | None = None,
        calendar: tuple[str, str] | None = None,
        attachment: Attachment | None = None,
    ) -> str:
        """Submit one message. Replies reach `from_address` when there is no reply mailbox."""
        stable_id = message_id or make_msgid()
        cfg = self.config

        def deliver() -> str:
            if cfg.source == "organization":
                check_mail_server(cfg.host, cfg.port)
            message = compose(
                to=to,
                subject=subject,
                body_text=body_text,
                from_address=cfg.sender(),
                reply_to=cfg.reply_address or from_address or cfg.from_address,
                message_id=stable_id,
                calendar=calendar,
                attachment=attachment,
            )
            context = ssl.create_default_context()
            smtp: smtplib.SMTP
            if cfg.security == "tls":
                smtp = smtplib.SMTP_SSL(cfg.host, cfg.port, timeout=cfg.timeout, context=context)
            else:
                smtp = smtplib.SMTP(cfg.host, cfg.port, timeout=cfg.timeout)
            with smtp:
                smtp.ehlo()
                if cfg.security == "starttls":
                    smtp.starttls(context=context)
                    smtp.ehlo()
                if cfg.username:
                    smtp.login(cfg.username, cfg.password)
                refused = smtp.send_message(message)
                if refused:
                    raise ValueError(
                        "Some recipients were refused; other recipients may have received it."
                    )
            return stable_id

        return await asyncio.to_thread(deliver)


Accounts = dict[uuid.UUID, tuple[SmtpConfig | None, str | None]]


async def worker_config(
    org_id: uuid.UUID, accounts: Accounts
) -> tuple[SmtpConfig | None, str | None]:
    """An organization's account for sending on nobody's behalf, asked once per pass.

    Read without a person behind it: the account's password leaves the
    database only this way, or to that organization's administrators testing it.
    """
    if org_id not in accounts:
        async with unscoped_tx() as conn:
            accounts[org_id] = await sending_config(conn, org_id)
    return accounts[org_id]


async def deliver_messages(limit: int = 100) -> int:
    """Send queued messages to candidates, each through its organization's account."""
    if not site_address():
        return 0
    async with unscoped_tx() as conn:
        jobs = await (
            await conn.execute(
                "select * from sendable_messages(%s, %s)", (server_config() is not None, limit)
            )
        ).fetchall()
    accounts: Accounts = {}
    for job in jobs:
        await deliver_message(Principal(job["org_id"], job["user_id"]), job["message_id"], accounts)
    return len(jobs)


async def deliver_message(
    principal: Principal, message_id: uuid.UUID, accounts: Accounts | None = None
) -> None:
    from ats.core.messaging import get_email_sender

    config, problem = await worker_config(principal.org_id, {} if accounts is None else accounts)
    if problem or config is None:
        return
    # Commit the attempt before talking to SMTP. A crash after SMTP accepts the
    # message leaves an uncertain attempt for a person to review, never an
    # automatic retry that silently sends the same offer/rejection twice.
    async with tenant_tx(principal) as conn:
        row = await (
            await conn.execute(
                "update message set provider_message_id=coalesce(provider_message_id,%s),"
                "delivery_started_at=now(),failed_reason='Delivery in progress;"
                " if it does not finish, confirm with the mail server before retrying.'"
                " where id=%s and status='queued' and delivery_started_at is null"
                # Not one cancelled, or still waiting for its time (0097).
                " and cancelled_at is null and (send_after is null or send_after <= now())"
                " returning *",
                (make_msgid(), message_id),
            )
        ).fetchone()
    if not row:
        return
    message_status, provider_id, error = "sent", None, None
    try:
        provider_id = await get_email_sender(config).send(
            to=row["to_addresses"],
            subject=row["subject"] or "",
            body_text=row["body_text"] or "",
            from_address=row["from_address"],
            message_id=row["provider_message_id"],
        )
        if provider_id is None:
            message_status, error = "failed", "The mail adapter did not confirm submission."
    except (OSError, ValueError) as exc:
        message_status = "failed"
        error = smtp_problem(exc, config) + " Check the mail server before retrying."
    async with tenant_tx(principal) as conn:
        await conn.execute(
            "update message set status=%s,provider='smtp',"
            "provider_message_id=coalesce(%s,provider_message_id),failed_reason=%s,"
            " sent_at=case when %s='sent' then now() else null end where id=%s",
            (message_status, provider_id, error, message_status, message_id),
        )


async def deliver_system_emails(limit: int = 100) -> int:
    """Send email openATS sends itself, such as portal sign-in links. Bodies are cleared after."""
    from ats.core.messaging import get_email_sender

    if not site_address():
        return 0
    async with unscoped_tx() as conn:
        # A notice whose offer was approved, or whose follow-up was done, while
        # it waited is no longer news (0085).
        await conn.execute("select expire_settled_team_notices()")
    async with unscoped_tx() as conn:
        pending = await (
            await conn.execute(
                "select * from sendable_system_emails(%s, %s)",
                (server_config() is not None, limit),
            )
        ).fetchall()
    accounts: Accounts = {}
    sent = 0
    for email in pending:
        config, problem = await worker_config(email["org_id"], accounts)
        if problem or config is None:
            # Waits in the outbox until this organization can send.
            continue
        async with unscoped_tx() as conn:
            claimed = await (
                await conn.execute("select * from claim_system_email(%s)", (email["id"],))
            ).fetchone()
        if claimed is None:
            continue
        ok, reason = False, None
        attachment = None
        if claimed["attachment_key"]:
            # Read now, not stored in the outbox: the row holds only the key.
            try:
                attachment = Attachment(
                    filename=claimed["attachment_name"],
                    content_type=claimed["attachment_type"],
                    data=await storage.get_storage().get(claimed["attachment_key"]),
                )
            except Exception:
                log.exception("System email attachment could not be read.")
                async with unscoped_tx() as conn:
                    await conn.execute(
                        "select finish_system_email(%s, %s, %s)",
                        (email["id"], False, "The attached file could not be read from storage."),
                    )
                continue
        try:
            sender = get_email_sender(config)
            # Only named when there is a file, so a sender that never sends
            # files need not know the argument exists.
            if attachment is not None:
                provider_id = await sender.send(
                    to=[claimed["to_address"]],
                    subject=claimed["subject"],
                    body_text=claimed["body_text"],
                    from_address=config.from_address,
                    attachment=attachment,
                )
            else:
                provider_id = await sender.send(
                    to=[claimed["to_address"]],
                    subject=claimed["subject"],
                    body_text=claimed["body_text"],
                    from_address=config.from_address,
                )
            ok = provider_id is not None
            reason = None if ok else "The mail adapter did not confirm submission."
        except (OSError, ValueError) as exc:
            log.exception("System email delivery failed.")
            reason = smtp_problem(exc, config)
        async with unscoped_tx() as conn:
            await conn.execute("select finish_system_email(%s, %s, %s)", (email["id"], ok, reason))
        sent += int(ok)
    return sent
