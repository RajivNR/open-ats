"""Sending outreach sequences (migration 0080).

Each step goes out as an ordinary queued message from the person who started
the sequence, so the outbox delivers it and a reply threads back onto the
candidate's correspondence, which is what stops the sequence. The database
decides what is due and what has to stop first; this writes the email,
because only the worker knows the site's address for the link to stop them.
"""

from __future__ import annotations

import logging
import re
import secrets
from collections.abc import Mapping
from typing import Any

from ats.core.auth import token_hash
from ats.core.email_config import site_address
from ats.db import unscoped_tx

BATCH = 200
log = logging.getLogger("ats.outreach")

# What a step may name, and what each becomes.
PLACEHOLDERS = ("first_name", "job_title", "sender_name", "organization")
_PLACEHOLDER = re.compile(r"\{\{\s*([a-z_]+)\s*\}\}")


def unknown_placeholders(text: str) -> list[str]:
    """Placeholders a step uses that nothing fills, so they would be sent as written."""
    return sorted({name for name in _PLACEHOLDER.findall(text) if name not in PLACEHOLDERS})


def uses_job(text: str) -> bool:
    return "job_title" in _PLACEHOLDER.findall(text)


def fill(text: str, values: Mapping[str, str | None]) -> str:
    return _PLACEHOLDER.sub(lambda match: values.get(match.group(1)) or "", text)


def outreach_email(step: Mapping[str, Any], stop_link: str) -> tuple[str, str]:
    """The subject and body for one step, with what every outreach email must say."""
    values = {
        "first_name": step["first_name"] or "there",
        "job_title": step["job_title"] or "a role",
        "sender_name": step["sender_name"] or step["org_name"],
        "organization": step["org_name"],
    }
    lines = [fill(step["body"], values).rstrip(), "", "--"]
    if step["step_position"] == 0:
        # Someone contacted first is told how they were found and what is held.
        lines.append(
            f"Why you are hearing from us: {values['sender_name']} at {step['org_name']} came"
            " across your professional profile and thought you might be interested. We keep"
            " your name, contact details and work history only to contact you about roles."
            " Reply to ask what we hold about you, or for it to be deleted."
        )
    lines.append(f"Not interested? Stop these emails: {stop_link}")
    return fill(step["subject"], values), "\n".join(lines)


async def send_outreach_steps(limit: int = BATCH) -> int:
    """Queue the steps that are due. Returns how many were queued."""
    base = site_address()
    if not base:
        # Every email carries a link to stop them; without the address it would not open.
        return 0
    async with unscoped_tx() as conn:
        due = await (await conn.execute("select * from outreach_due(%s)", (limit,))).fetchall()
    queued = 0
    for step in due:
        token = secrets.token_urlsafe(32)
        subject, body = outreach_email(step, f"{base}/outreach/stop/{token}")
        async with unscoped_tx() as conn:
            row = await (
                await conn.execute(
                    "select outreach_queue_step(%s, %s, %s, %s, %s) as queued",
                    (
                        step["enrollment_id"],
                        step["step_position"],
                        subject,
                        body,
                        token_hash(token),
                    ),
                )
            ).fetchone()
        queued += int(bool(row and row["queued"]))
    if queued:
        log.info("Queued %s outreach email(s).", queued)
    return queued
