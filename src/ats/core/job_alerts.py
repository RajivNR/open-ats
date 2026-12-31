"""Emailing job alerts, and telling candidates who wait that they are not forgotten (0096).

Both run in the worker's once-a-minute pass and need the site's address,
because every email links back to it. An alert gets at most one email a day,
listing every new matching job, with a link of its own to change or stop the
alert. A candidate update goes once per stage, only past that stage's usual
wait, and only where an administrator switched updates on.
"""

from __future__ import annotations

import logging
import secrets
import uuid
from collections import defaultdict
from typing import Any

from ats.core.auth import token_hash
from ats.core.email_config import site_address
from ats.db import unscoped_tx

log = logging.getLogger("ats.worker")


def alert_link(slug: str, token: str) -> str:
    """Where a link in an alert email opens: the alert, to change or stop it."""
    return f"{site_address()}/careers/{slug}/alerts#{token}"


def digest(
    name: str | None, org_name: str, jobs: list[dict[str, Any]], base: str, slug: str, manage: str
) -> tuple[str, str]:
    """The subject and body of one alert email."""
    count = len(jobs)
    subject = (
        f"New at {org_name}: {jobs[0]['job_title']}"
        if count == 1
        else f"{count} new jobs at {org_name}"
    )
    lines = [
        f"Hello {name.split()[0] if name and name.split() else 'there'},",
        "",
        f"{'A new job matches' if count == 1 else 'New jobs match'} the alert you set up"
        f" with {org_name}:",
        "",
    ]
    for job in jobs:
        where = ", ".join(
            part for part in (job["places"], "remote" if job["is_remote"] else None) if part
        )
        lines.append(f"- {job['job_title']}{f' ({where})' if where else ''}")
        lines.append(f"  {base}/careers/{slug}/jobs/{job['job_id']}")
    lines += ["", f"Change what you hear about, or stop these emails: {manage}", "", org_name]
    return subject, "\n".join(lines)


async def send_job_alerts() -> None:
    base = site_address()
    if not base:
        return
    async with unscoped_tx() as conn:
        rows = await (await conn.execute("select * from job_alert_matches(500)")).fetchall()
        alerts: dict[uuid.UUID, list[dict[str, Any]]] = defaultdict(list)
        for row in rows:
            alerts[row["alert_id"]].append(dict(row))
        for alert_id, jobs in alerts.items():
            first = jobs[0]
            token = secrets.token_urlsafe(32)
            subject, body = digest(
                first["name"],
                first["org_name"],
                jobs,
                base,
                first["org_slug"],
                alert_link(first["org_slug"], token),
            )
            await conn.execute(
                "select job_alert_send(%s, %s, %s, %s, %s)",
                (alert_id, [job["job_id"] for job in jobs], token_hash(token), subject, body),
            )
    if alerts:
        log.info("Queued job alerts for %s people.", len(alerts))


async def send_status_updates() -> None:
    base = site_address()
    if not base:
        return
    async with unscoped_tx() as conn:
        row = await (
            await conn.execute("select candidate_status_updates(%s, 200) as n", (base,))
        ).fetchone()
    if row and row["n"]:
        log.info("Told %s candidates their application is still with the team.", row["n"])


async def tidy_job_alerts() -> None:
    async with unscoped_tx() as conn:
        row = await (await conn.execute("select job_alert_tidy() as n")).fetchone()
    if row and row["n"]:
        log.info("Forgot %s job alert sign-ups never confirmed.", row["n"])
