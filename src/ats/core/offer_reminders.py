"""One reminder for an offer letter whose time is running out.

Organizations turn this on by choosing how many days before a letter's deadline
to write (`organization.offer_reminder_days`). A letter earns exactly one
reminder, claimed before the message is queued so a failure part way through
costs the reminder rather than repeating it.

The reminder cannot carry the signing link. Only that link's hash was ever
stored, so nobody, including this code, can reproduce it. It points at the
candidate portal instead, where the letter is waiting behind a sign-in link the
candidate asks for themselves.

The message is an ordinary outbound message on the candidate's conversation,
sent as whoever sent the letter, so the team sees it alongside everything else
and the existing outbox delivers it.
"""

from __future__ import annotations

import datetime as dt
import logging

from ats.core.email_config import site_address
from ats.db import Principal, tenant_tx, unscoped_tx

log = logging.getLogger("ats.offer_reminders")

BATCH = 50


def reminder_text(
    *, first_name: str | None, organization: str, job_title: str, expires_at: dt.datetime, url: str
) -> tuple[str, str]:
    """The subject and body. Separate so a test can read it without a database."""
    return (
        f"Your offer from {organization} is waiting",
        f"Hi {first_name or 'there'},\n\n"
        f"Your offer letter for the {job_title} role at {organization} has not been "
        f"signed yet. It is open until {expires_at.astimezone(dt.UTC).day}"
        f" {expires_at.astimezone(dt.UTC):%B %Y}.\n\n"
        f"The signing link we emailed you still works. If you no longer have it, you can "
        f"read and sign the letter in your candidate portal:\n\n{url}\n\n"
        "If you have decided against the role, you can decline there too, or reply to "
        "this email and let us know.",
    )


async def send_offer_reminders() -> int:
    """Queue reminders for letters that have earned one. Returns how many."""
    # A reminder is a link to the portal; without the site's address it would
    # open nothing, so none is claimed until there is one.
    if not site_address():
        return 0
    async with unscoped_tx() as conn:
        due = await (
            await conn.execute("select * from offer_letters_due_reminder(%s)", (BATCH,))
        ).fetchall()

    queued = 0
    base = site_address()
    for letter in due:
        subject, body = reminder_text(
            first_name=letter["candidate_first_name"],
            organization=letter["org_name"],
            job_title=letter["job_title"],
            expires_at=letter["expires_at"],
            url=f"{base}/careers/{letter['org_slug']}/portal",
        )
        principal = Principal(letter["org_id"], letter["sent_by"])
        async with tenant_tx(principal) as conn:
            claimed = await (
                await conn.execute(
                    "select claim_offer_letter_reminder(%s) as claimed", (letter["letter_id"],)
                )
            ).fetchone()
            if not claimed or not claimed["claimed"]:
                continue
            conversation = await (
                await conn.execute(
                    "select id from conversation where candidate_id = %s and not is_archived"
                    " order by created_at desc limit 1",
                    (letter["candidate_id"],),
                )
            ).fetchone()
            if conversation is None:
                conversation = await (
                    await conn.execute(
                        "insert into conversation (org_id, candidate_id, application_id, subject)"
                        " values (%s,%s,%s,%s) returning id",
                        (
                            letter["org_id"],
                            letter["candidate_id"],
                            letter["application_id"],
                            subject,
                        ),
                    )
                ).fetchone()
            assert conversation is not None
            sender = await (
                await conn.execute(
                    "select email from app_user where id = %s", (letter["sent_by"],)
                )
            ).fetchone()
            await conn.execute(
                "insert into message (org_id, conversation_id, direction, status, from_address,"
                " to_addresses, subject, body_text, sent_by)"
                " values (%s,%s,'outbound','queued',%s,%s,%s,%s,%s)",
                (
                    letter["org_id"],
                    conversation["id"],
                    sender["email"] if sender else "unknown@invalid",
                    [letter["sent_to"]],
                    subject,
                    body,
                    letter["sent_by"],
                ),
            )
            queued += 1
    if queued:
        log.info("Queued %s offer letter reminders.", queued)
    return queued
