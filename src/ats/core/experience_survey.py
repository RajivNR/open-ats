"""Emailing the candidate experience survey (migration 0079).

An organization that switches the survey on asks each candidate who is not
taken forward, or is hired, once, a little while afterwards. The database
decides who is owed a survey and remembers who was asked; this writes the
email, because only the worker knows the site's address for the link in it.
"""

from __future__ import annotations

import datetime as dt
import logging
import secrets
from collections.abc import Mapping
from typing import Any

from ats.core.auth import token_hash
from ats.core.email_config import site_address
from ats.db import unscoped_tx

BATCH = 200
LINK_DAYS = 14
log = logging.getLogger("ats.experience_survey")


def survey_text(invite: Mapping[str, Any], link: str, expires: dt.datetime) -> tuple[str, str]:
    """The subject and body of one survey email. Kept apart so the wording is testable."""
    job, org = invite["job_title"], invite["org_name"]
    if invite["moment"] == "hired":
        opening = (
            f"Congratulations on your new role as {job} at {org}. Before the process fades from"
            " memory, we would like to know what it was like, so we can improve it for others."
        )
    else:
        opening = (
            f"Thank you for applying for {job} at {org}. We would like to know what the process"
            " was like for you, so we can improve it for others."
        )
    body = "\n".join(
        [
            f"Hello {invite['first_name'] or 'there'},",
            "",
            opening,
            "",
            "It is four quick questions and takes about a minute. Your answers are anonymous: the"
            " team sees totals, never who said what.",
            "",
            link,
            "",
            "This is the only time we will ask. The link works until"
            f" {expires.day} {expires:%B %Y}.",
        ]
    )
    return f"How was applying to {org}?", body


async def send_experience_surveys(limit: int = BATCH) -> int:
    """Queue the surveys that are owed. Returns how many were queued."""
    base = site_address()
    if not base:
        # The survey is a link; without the site's address it would open nothing.
        return 0
    async with unscoped_tx() as conn:
        due = await (
            await conn.execute("select * from experience_surveys_due(%s)", (limit,))
        ).fetchall()
    queued = 0
    for invite in due:
        token = secrets.token_urlsafe(32)
        expires = dt.datetime.now(dt.UTC) + dt.timedelta(days=LINK_DAYS)
        subject, body = survey_text(invite, f"{base}/survey/{token}", expires)
        async with unscoped_tx() as conn:
            row = await (
                await conn.execute(
                    "select experience_survey_queue(%s, %s, %s, %s, %s, %s) as queued",
                    (
                        invite["application_id"],
                        invite["moment"],
                        token_hash(token),
                        subject,
                        body,
                        expires,
                    ),
                )
            ).fetchone()
        queued += int(bool(row and row["queued"]))
    if queued:
        log.info("Queued %s candidate experience survey(s).", queued)
    return queued
