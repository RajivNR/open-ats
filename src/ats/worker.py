"""Background work: sending what is queued, reminders, surveys, outreach, retention.

It runs inside the API process (RUN_WORKER, on by default), so starting openATS
starts it. It can also run on its own: `python -m ats.worker`, or
`python -m ats.worker --once` for a single pass. However many processes run
it, one at a time does the work, by holding a database lock; the others wait
to take over if that one stops.

Each pass also deletes stored files that erasure left without a document, and
about once an hour erases records past their retention period in organizations
that enabled enforcement, and deletes interview recordings that have expired.
Every pass also makes a written transcript of a finished interview recording
waiting for one, where the server and the organization have them switched on.
About once a minute it runs follow-up automation and
queues reminders for offer letters running out of time, emails to the team
member something waits on, candidate experience surveys and outreach
emails, emails about saved candidate searches with new people in them, job
alerts for new jobs on the careers site and, where switched on, a word to
candidates waiting longer than usual and to referrers whose referral has
moved on, which the next delivery pass sends,
together with interview invitations, and a reminder about any candidate's
reply left unanswered two working days, each morning a list of the day's new
applicants to each open job's hiring team, and on Monday mornings the weekly
summary to everyone who asked for it. Job alert sign-ups never confirmed are
forgotten after a week, checked hourly.
Due webhook deliveries, chat channel messages and Google indexing notifications
are sent on every pass.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import logging
import sys
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

import psycopg

from ats import error_reporting, logs
from ats.config import settings
from ats.core.applicant_digest import send_applicant_digests
from ats.core.calendar_sync import sync_calendar_events
from ats.core.candidate_imports import run_candidate_imports
from ats.core.chat_notices import deliver_chat_messages
from ats.core.docuseal import sync_offer_signatures
from ats.core.email_config import load_site_address, site_address
from ats.core.experience_survey import send_experience_surveys
from ats.core.invites import (
    cancel_closed_interviews,
    complete_held_interviews,
    deliver_invites,
)
from ats.core.job_alerts import send_job_alerts, send_status_updates, tidy_job_alerts
from ats.core.mail_delivery import deliver_messages, deliver_system_emails
from ats.core.mail_receiving import receive_replies
from ats.core.offer_reminders import send_offer_reminders
from ats.core.outreach import send_outreach_steps
from ats.core.referral_updates import send_referral_updates
from ats.core.saved_searches import send_saved_search_alerts
from ats.core.search_indexing import notify_google
from ats.core.storage_purges import purge_files
from ats.core.team_notices import send_team_notices
from ats.core.text_messages import deliver_text_messages
from ats.core.transcription import transcribe_recordings
from ats.core.webhooks import deliver_webhooks
from ats.core.weekly_summary import send_weekly_summaries
from ats.core.zoom_meetings import sync_zoom_meetings
from ats.db import close_pool, open_pool, unscoped_tx

RETENTION_INTERVAL_SECONDS = 3600
AUTOMATION_INTERVAL_SECONDS = 60
# Between passes, and between attempts to take over from another process.
PASS_PAUSE_SECONDS = 10
WAITING_PAUSE_SECONDS = 30
# The advisory lock whose holder does the work. Any fixed number would do.
WORKER_LOCK = 7_302_118_465
# Independent from delivery and schema migration locks. Slow media/import work
# must not delay the next pass that sends invitations and candidate replies.
BATCH_WORKER_LOCK = 7_302_118_467
log = logging.getLogger("ats.worker")


async def enforce_retention() -> None:
    async with unscoped_tx() as conn:
        rows = await (await conn.execute("select * from retention_sweep(500)")).fetchall()
    for row in rows:
        if row["erased"]:
            log.info(
                "Retention erased %s records in organization %s.", row["erased"], row["org_id"]
            )


async def expire_recordings() -> None:
    async with unscoped_tx() as conn:
        row = await (await conn.execute("select expire_interview_recordings(500) as n")).fetchone()
    if row and row["n"]:
        log.info("Deleted %s expired interview recordings.", row["n"])


async def escalate_feedback() -> None:
    """Feedback past the organization's limit goes to the job's recruiters (0094)."""
    base = site_address()
    if not base:
        return
    async with unscoped_tx() as conn:
        row = await (
            await conn.execute("select escalate_late_feedback(%s, 200) as n", (base,))
        ).fetchone()
    if row and row["n"]:
        log.info("Told recruiters about %s late scorecards.", row["n"])


async def remind_about_starters() -> None:
    """A week and a day before a new hire starts, open items go to their owners (0095)."""
    base = site_address()
    if not base:
        return
    async with unscoped_tx() as conn:
        row = await (await conn.execute("select onboarding_reminders(%s) as n", (base,))).fetchone()
    if row and row["n"]:
        log.info("Reminded the team about %s new starters.", row["n"])


async def remind_about_replies() -> None:
    """A candidate's reply unanswered two working days goes to whoever it waits on (0097)."""
    base = site_address()
    if not base:
        return
    async with unscoped_tx() as conn:
        row = await (await conn.execute("select inbox_reminders(%s, 200) as n", (base,))).fetchone()
    if row and row["n"]:
        log.info("Reminded the team about %s unanswered replies.", row["n"])


async def run_automation() -> None:
    async with unscoped_tx() as conn:
        row = await (await conn.execute("select * from automation_process(500)")).fetchone()
    if row and (row["done"] or row["skipped"] or row["cancelled"]):
        log.info(
            "Automation: %s done, %s skipped, %s cancelled.",
            row["done"],
            row["skipped"],
            row["cancelled"],
        )


@dataclass
class Clock:
    """When the less frequent work last ran. Never, to begin with."""

    automation: float = float("-inf")
    retention: float = float("-inf")


async def step(name: str, action: Callable[[], Awaitable[object]], once: bool) -> None:
    """One piece of a pass. A failure is logged and the rest of the pass goes on."""
    try:
        await action()
    except Exception:
        log.exception("%s failed.", name)
        if once:
            raise


async def run_pass(clock: Clock, *, once: bool = False, include_batch: bool = True) -> None:
    async with unscoped_tx() as conn:
        await conn.execute("select worker_heartbeat()")
        # Saved in the app by another process, perhaps; every link is built on it.
        await load_site_address(conn)
    if time.monotonic() - clock.automation >= AUTOMATION_INTERVAL_SECONDS or once:
        await step("Automation", run_automation, once)
        await step("Offer letter reminders", send_offer_reminders, once)
        await step("Team notices", send_team_notices, once)
        await step("Candidate experience surveys", send_experience_surveys, once)
        await step("Outreach sequences", send_outreach_steps, once)
        await step("Saved search alerts", send_saved_search_alerts, once)
        await step("Late feedback", escalate_feedback, once)
        await step("New starter reminders", remind_about_starters, once)
        await step("Job alerts", send_job_alerts, once)
        await step("Candidate status updates", send_status_updates, once)
        await step("Referral updates", send_referral_updates, once)
        await step("Unanswered replies", remind_about_replies, once)
        await step("New applicant digests", send_applicant_digests, once)
        await step("Weekly summaries", send_weekly_summaries, once)
        clock.automation = time.monotonic()
    await step("Removing erased files", purge_files, once)
    if time.monotonic() - clock.retention >= RETENTION_INTERVAL_SECONDS or once:
        await step("Retention enforcement", enforce_retention, once)
        await step("Interview recording expiry", expire_recordings, once)
        await step("Unconfirmed job alerts", tidy_job_alerts, once)
        clock.retention = time.monotonic()
    await step("Message delivery", deliver_messages, once)
    await step("Interviews that have been held", complete_held_interviews, once)
    await step("Cancelling interviews of closed applications", cancel_closed_interviews, once)
    await step("Interview invitations", deliver_invites, once)
    await step("System email delivery", deliver_system_emails, once)
    await step("Calendar event synchronization", sync_calendar_events, once)
    await step("Zoom meetings", sync_zoom_meetings, once)
    await step("Text messages", deliver_text_messages, once)
    await step("DocuSeal signatures", sync_offer_signatures, once)
    await step("Webhook delivery", deliver_webhooks, once)
    await step("Chat channel messages", deliver_chat_messages, once)
    await step("Google indexing notifications", notify_google, once)
    await step("Incoming mail check", receive_replies, once)
    if include_batch:
        await run_batch_pass(once=once)


async def run_batch_pass(*, once: bool = False) -> None:
    await step("Candidate imports", run_candidate_imports, once)
    await step("Interview transcripts", transcribe_recordings, once)


async def take_lock(
    lock_id: int = WORKER_LOCK,
) -> psycopg.AsyncConnection[tuple[object, ...]] | None:
    """A connection holding the worker lock, or None when another process holds it.

    Its own connection rather than one from the pool: the lock lasts as long
    as the connection, and goes with it if this process dies.
    """
    conn = await psycopg.AsyncConnection.connect(settings().database_url, autocommit=True)
    try:
        row = await (
            await conn.execute("select pg_try_advisory_lock(%s)", (lock_id,))
        ).fetchone()
    except BaseException:
        await conn.close()
        raise
    if row and row[0]:
        return conn
    await conn.close()
    return None


async def still_held(conn: psycopg.AsyncConnection[tuple[object, ...]]) -> bool:
    """False once the connection, and so the lock, is gone: after a database restart, say."""
    try:
        await conn.execute("select 1")
    except psycopg.Error:
        return False
    return True


async def pause(stop: asyncio.Event, seconds: float) -> None:
    with contextlib.suppress(TimeoutError):
        await asyncio.wait_for(stop.wait(), seconds)


async def keep_batch_working(stop: asyncio.Event) -> None:
    """Import/transcription lane, claimed by at most one process at a time."""
    lock: psycopg.AsyncConnection[tuple[object, ...]] | None = None
    try:
        while not stop.is_set():
            try:
                if lock is not None and not await still_held(lock):
                    with contextlib.suppress(psycopg.Error):
                        await lock.close()
                    lock = None
                if lock is None:
                    lock = await take_lock(BATCH_WORKER_LOCK)
                if lock is not None:
                    await run_batch_pass()
            except Exception:
                log.exception("Batch work failed; it tries again shortly.")
            await pause(stop, PASS_PAUSE_SECONDS if lock is not None else WAITING_PAUSE_SECONDS)
    finally:
        if lock is not None:
            with contextlib.suppress(psycopg.Error):
                await lock.close()


async def keep_working(stop: asyncio.Event, *, work: bool = True) -> None:
    """Pass after pass until `stop` is set, in whichever one process holds the lock.

    A process that does not hold it, or is not to work at all, still keeps the
    site address it builds links with up to date.
    """
    clock = Clock()
    lock: psycopg.AsyncConnection[tuple[object, ...]] | None = None
    batch = asyncio.create_task(keep_batch_working(stop), name="ats-batch-work") if work else None
    try:
        while not stop.is_set():
            try:
                if lock is not None and not await still_held(lock):
                    with contextlib.suppress(psycopg.Error):
                        await lock.close()
                    lock = None
                if work and lock is None:
                    lock = await take_lock()
                if lock is not None:
                    await run_pass(clock, include_batch=False)
                else:
                    async with unscoped_tx() as conn:
                        await load_site_address(conn)
            except Exception:
                log.exception("Background work failed; it tries again shortly.")
            await pause(stop, PASS_PAUSE_SECONDS if lock is not None else WAITING_PAUSE_SECONDS)
    finally:
        if batch is not None:
            batch.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await batch
        if lock is not None:
            with contextlib.suppress(psycopg.Error):
                await lock.close()


async def run(once: bool) -> None:
    await open_pool()
    try:
        if once:
            await run_pass(Clock(), once=True)
        else:
            await keep_working(asyncio.Event())
    finally:
        await close_pool()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    logs.configure()
    error_reporting.configure("worker")
    if sys.platform == "win32":
        with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as runner:
            runner.run(run(args.once))
    else:
        asyncio.run(run(args.once))
