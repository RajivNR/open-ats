"""Saved candidate searches, and the email when new people match one (0093).

A saved search holds the Candidates page's own filters, as they appear in its
address, so opening one is the same as having typed it. Searches run as their
owner, under the owner's own access: an alert can only ever name people its
owner could have found by searching.
"""

from __future__ import annotations

import datetime as dt
import logging
import uuid
from collections.abc import Mapping, Sequence
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from ats.core import search
from ats.core.email_config import site_address
from ats.db import Principal, tenant_tx, unscoped_tx

BATCH = 100
SHOWN = 5
log = logging.getLogger("ats.saved_searches")

FOOTER = (
    "You get these emails because you asked to be told about this search."
    " Turn it off on the Candidates page, under Saved searches."
)


class SavedFilters(BaseModel):
    """The Candidates page's address, by its own names."""

    model_config = ConfigDict(extra="forbid")

    q: str | None = Field(default=None, max_length=200)
    review: Literal["true"] | None = None
    tag: uuid.UUID | None = None
    status: Literal["active", "on_hold", "hired", "rejected", "withdrawn"] | None = None
    job: uuid.UUID | None = None
    stage: uuid.UUID | None = None
    source: uuid.UUID | None = None
    skill: str | None = Field(default=None, max_length=100)


def search_filters(
    saved: Mapping[str, Any], *, new_since: dt.datetime | None = None, limit: int = 25
) -> search.Filters:
    """What the search itself takes, from a saved search's filters."""
    filters = SavedFilters.model_validate(saved)
    return search.Filters(
        query=filters.q or "",
        status=filters.status,
        job_id=filters.job,
        stage_id=filters.stage,
        source_id=filters.source,
        skill=filters.skill,
        tag_id=filters.tag,
        unreviewed_only=filters.review == "true",
        new_since=new_since,
        limit=limit,
    )


def alert_text(
    name: str, total: int, rows: Sequence[Mapping[str, Any]], base: str, saved_id: uuid.UUID
) -> tuple[str, str]:
    """The subject and body of one alert. Kept apart so the wording is testable."""
    people = "1 new person matches" if total == 1 else f"{total} new people match"
    subject = f"{people} “{name}”"
    lines = [f"{people} your saved search “{name}”.", ""]
    for row in rows[:SHOWN]:
        about = " at ".join(part for part in (row["current_title"], row["current_company"]) if part)
        lines.append(f"- {row['name'] or 'Unnamed candidate'}" + (f", {about}" if about else ""))
    if total > SHOWN:
        lines.append(f"- and {total - SHOWN} more")
    lines += ["", f"See them: {base}/candidates?saved={saved_id}", "", FOOTER]
    return subject, "\n".join(lines)


async def send_saved_search_alerts() -> int:
    """Check the searches due a look, and queue an email for each with someone new."""
    base = site_address()
    if not base:
        return 0
    async with unscoped_tx() as conn:
        due = await (
            await conn.execute("select * from saved_search_alerts_due(%s)", (BATCH,))
        ).fetchall()
    sent = 0
    for row in due:
        try:
            async with tenant_tx(Principal(org_id=row["org_id"], user_id=row["user_id"])) as conn:
                result = await search.search(
                    conn, search_filters(row["filters"], new_since=row["since"], limit=SHOWN)
                )
                subject, body = alert_text(row["name"], result.total, result.rows, base, row["id"])
                await conn.execute(
                    "select saved_search_checked(%s, %s, %s, %s)",
                    (row["id"], result.total, subject, body),
                )
        except Exception:
            # One broken search (a filter naming a deleted job, say) must not
            # stop the others; it is tried again next hour.
            log.exception("Saved search %s could not be checked.", row["id"])
            continue
        sent += 1 if result.total else 0
    if sent:
        log.info("Queued %s saved search alerts.", sent)
    return sent
