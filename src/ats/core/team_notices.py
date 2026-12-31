"""Email the person something is waiting on (migration 0072).

A follow-up, a requisition or offer to approve, feedback owed after an
interview: each already waits in the workspace. This writes one short email to
the one person it waits on, with a link straight to it, and the database
remembers who was told so nobody is told twice. People can turn these off from
their account.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

from ats.core.email_config import site_address
from ats.db import Principal, tenant_tx, unscoped_tx

BATCH = 200
log = logging.getLogger("ats.team_notices")

FOOTER = (
    "You get these emails because notifications are on for your account."
    " Turn them off under Account, Security."
)


def notice_text(notice: Mapping[str, Any], base: str) -> tuple[str, str]:
    """The subject and body for one notice. Kept apart so the wording is testable."""
    who = notice["candidate_name"] or "a candidate"
    job = notice["job_title"] or "a role"
    greeting = f"Hello {notice['first_name'] or 'there'},"
    kind = notice["kind"]
    if kind == "follow_up":
        due = notice["due_at"]
        subject = f"Follow-up: {notice['about']}"
        lines = [
            f"A follow-up is waiting for you: {notice['about']}",
            f"{who}, {job}." + (f" Due {due.day} {due:%B}." if due else ""),
            "",
            f"Open it: {base}/candidates/{notice['candidate_id']}",
        ]
    elif kind == "requisition_approval":
        subject = f"Approval needed: {job}"
        lines = [
            f"The {job} requisition is waiting for your approval before it can open.",
            "",
            f"Review it: {base}/jobs/{notice['job_id']}/settings",
        ]
    elif kind == "offer_approval":
        subject = f"Offer to approve: {who}, {job}"
        lines = [
            f"An offer for {who} ({job}) is waiting for approval.",
            "",
            f"Review it: {base}/candidates/{notice['candidate_id']}?tab=applications",
        ]
    elif kind == "requisition_decided":
        approved = notice["about"] == "approved"
        subject = f"{'Approved' if approved else 'Sent back'}: {job}"
        lines = [
            f"The {job} requisition was approved and is open."
            if approved
            else f"The {job} requisition was sent back. The approver's note says why.",
            "",
            f"Open it: {base}/jobs/{notice['job_id']}/settings",
        ]
    elif kind == "offer_approved":
        subject = f"Offer approved: {who}, {job}"
        lines = [
            f"Your offer for {who} ({job}) was approved and can go to them.",
            "",
            f"Open it: {base}/candidates/{notice['candidate_id']}?tab=applications",
        ]
    elif kind == "data_request":
        due = notice["due_at"]
        asked = {
            "access": "asked for a copy of their data",
            "portability": "asked for their data to take elsewhere",
            "erasure": "asked for their data to be deleted",
            "rectification": "asked for their data to be corrected",
            "objection": "objected to how their data is used",
            "restriction": "asked for how their data is used to be restricted",
        }.get(notice["about"], "made a request about their data")
        subject = f"Data request: {who} {asked}"
        lines = [
            f"{who} {asked}."
            + (f" It must be answered by {due.day} {due:%B %Y}." if due else ""),
            "",
            f"Open it: {base}/privacy",
        ]
    elif kind == "mention":
        # The note itself stays in the workspace; the email only points to it.
        subject = f"{notice['about']} mentioned you: {who}"
        lines = [
            f"{notice['about']} mentioned you in a note about {who}.",
            "",
            f"Read it: {base}/candidates/{notice['candidate_id']}?tab=notes",
        ]
    elif kind in ("offer_step", "offer_step_reminder"):
        # An offer's approval chain (0095): the approver whose turn it is.
        step = f" You approve as: {notice['about']}." if notice["about"] else ""
        subject = (f"Reminder: offer to approve: {who}, {job}" if kind == "offer_step_reminder"
                   else f"Offer to approve: {who}, {job}")
        lines = [
            (f"An offer for {who}, {job}, has been waiting a day for your approval.{step}"
             if kind == "offer_step_reminder"
             else f"It is your turn to approve an offer for {who}, {job}.{step}"),
            "",
            # Straight to the offer, where the approve button is.
            f"Review it: {base}/candidates/{notice['candidate_id']}?tab=applications"
            if notice.get("candidate_id") else f"Review it: {base}/",
        ]
    elif kind == "feedback_owed":
        # Straight to the scorecard when the interview is known (0099).
        interview = notice.get("interview_id")
        subject = f"Feedback owed: {notice['about']} with {who}"
        lines = [
            f"Your scorecard for {notice['about']} with {who} ({job}) has not been submitted.",
            "",
            f"Submit it: {base}/candidates/{notice['candidate_id']}?tab=interviews"
            + (f"&interview={interview}" if interview else ""),
        ]
    elif kind == "offer_answered":
        # The candidate signed or declined the letter themselves (0099).
        accepted = notice["about"] == "accepted"
        subject = f"{'Offer accepted' if accepted else 'Offer declined'}: {who}, {job}"
        lines = [
            f"{who} signed the offer letter for {job}, and is on New starters now."
            if accepted
            else f"{who} declined the offer for {job}. Their reason is on the offer.",
            "",
            f"Open it: {base}/candidates/{notice['candidate_id']}?tab=applications",
        ]
    elif kind == "panel_done":
        # Every scorecard for the stage is in (0156); `about` is the application.
        subject = f"Ready to decide: {who}, {job}"
        lines = [
            f"The interview feedback for {who} ({job}) is all in.",
            "",
            f"Read it and decide: {base}/applications/{notice['about']}/debrief",
        ]
    else:
        raise ValueError(f"Unknown notice kind {kind!r}")
    body = "\n".join([greeting, "", *lines, "", f"{notice['org_name']} on openATS", "", FOOTER])
    return subject, body


async def send_team_notices(limit: int = BATCH) -> int:
    """Queue the notices that are owed. Returns how many were queued."""
    base = site_address()
    if not base:
        # Every notice is a link into the workspace; without the address it
        # would open nothing. They are owed again once there is one.
        return 0
    async with unscoped_tx() as conn:
        due = await (
            await conn.execute("select * from team_notices_due(%s)", (limit,))
        ).fetchall()
    queued = 0
    for notice in due:
        if notice["kind"] == "feedback_owed":
            # The notice is about a seat on the panel; the link wants its interview,
            # which the interviewer can see.
            panelist = Principal(org_id=notice["org_id"], user_id=notice["user_id"])
            async with tenant_tx(panelist) as conn:
                seat = await (
                    await conn.execute(
                        "select interview_id from interview_participant where id = %s",
                        (notice["ref_id"],),
                    )
                ).fetchone()
            notice = {**notice, "interview_id": seat["interview_id"] if seat else None}
        subject, body = notice_text(notice, base)
        async with unscoped_tx() as conn:
            row = await (
                await conn.execute(
                    "select team_notice_queue(%s, %s, %s, %s, %s) as queued",
                    (notice["kind"], notice["ref_id"], notice["user_id"], subject, body),
                )
            ).fetchone()
        queued += int(bool(row and row["queued"]))
    if queued:
        log.info("Queued %s team notice(s).", queued)
    return queued
