"""Interview invitations by email.

Queued in the same transaction as the scheduling change that causes them, and
sent by the worker. Each call works out who should now hold the invitation and
what it should say, and queues only the difference: a first invitation, a
revision to people whose invitation changed, and a cancellation to anyone no
longer invited. Calling it again with nothing changed queues nothing.

The candidate's invitation also says whom they will meet, what to prepare, and
how to ask for an adjustment (0094). For an interview day the candidate holds
one invitation, for the whole day with its itinerary, on the day's first
session; interviewers hold only the session they are on.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging
import uuid
from dataclasses import dataclass
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from ats.config import settings
from ats.core.calendar import invitation
from ats.core.email_config import organization_from_address, server_config, site_address
from ats.core.recordings import invitation_note
from ats.db import Conn, Principal, tenant_tx, unscoped_tx

log = logging.getLogger("ats.invites")


@dataclass(frozen=True, slots=True)
class Recipient:
    kind: str  # 'candidate' or 'interviewer'
    email: str
    name: str | None
    user_id: uuid.UUID | None


# Zones some systems still store under names since retired.
NOW_CALLED = {
    "Asia/Calcutta": "Asia/Kolkata", "Asia/Katmandu": "Asia/Kathmandu",
    "Asia/Saigon": "Asia/Ho_Chi_Minh", "Asia/Rangoon": "Asia/Yangon", "Europe/Kiev": "Europe/Kyiv",
}


def zone_label(zone: dt.tzinfo, at: dt.datetime) -> str:
    """A zone as a person reads it: Kolkata time, IST. Never Asia/Calcutta."""
    key = getattr(zone, "key", "UTC")
    if key in ("UTC", "Etc/UTC"):
        return "UTC"
    city = NOW_CALLED.get(key, key).rsplit("/", 1)[-1].replace("_", " ")
    short = at.astimezone(zone).tzname() or ""
    if not short.isalpha():
        # No abbreviation of its own, only "+04": say the offset.
        offset = at.astimezone(zone).utcoffset() or dt.timedelta()
        minutes = int(offset.total_seconds() // 60)
        sign = "+" if minutes >= 0 else "-"
        hours, rest = divmod(abs(minutes), 60)
        short = f"UTC{sign}{hours}" + (f":{rest:02d}" if rest else "")
    return f"{city} time, {short}"


def when_label(start: dt.datetime, end: dt.datetime | None, timezone: str | None) -> str:
    zone: dt.tzinfo = dt.UTC
    if timezone:
        try:
            zone = ZoneInfo(timezone)
        except (ZoneInfoNotFoundError, ValueError):
            zone = dt.UTC
    local = start.astimezone(zone)
    text = f"{local:%A} {local.day} {local:%B %Y, %H:%M}"
    if end:
        text += "–" + end.astimezone(zone).strftime("%H:%M")
    return f"{text} ({zone_label(zone, start)})"


async def queue_invites(conn: Conn, caller: Principal, interview_id: uuid.UUID) -> int:
    """Queue whatever invitations the interview's current state calls for. Returns how many."""
    interview = await (
        await conn.execute(
            """
            select i.id, i.title, i.kind::text as kind, i.status::text as status,
                   i.scheduled_start, i.scheduled_end, i.timezone, i.location_text, i.video_url,
                   i.send_invites, i.invite_sequence, i.org_id, i.prep_notes, i.loop_id,
                   canonical_candidate(a.candidate_id) as candidate_id,
                   j.title as job_title, o.name as org_name
              from interview i
              join application a on a.id = i.application_id
              join job j on j.id = a.job_id
              join organization o on o.id = i.org_id
             where i.id = %s
            """,
            (interview_id,),
        )
    ).fetchone()
    if interview is None:
        return 0

    candidate = await (
        await conn.execute(
            """
            select c.first_name, c.last_name, c.preferred_name, c.redacted_at,
                   (select e.email::text from candidate_email e
                     where e.candidate_id = any(candidate_family(c.id))
                     order by e.is_primary desc, e.email limit 1) as email,
                   coalesce((select cr.granted = false from consent_record cr
                     where cr.candidate_id = any(candidate_family(c.id))
                       and cr.purpose = 'application_processing'
                     order by cr.occurred_at desc, cr.id desc limit 1), false) as withdrawn
              from candidate c where c.id = %s
            """,
            (interview["candidate_id"],),
        )
    ).fetchone()
    candidate_name = (
        " ".join(
            part
            for part in (
                (candidate or {}).get("preferred_name") or (candidate or {}).get("first_name"),
                (candidate or {}).get("last_name"),
            )
            if part
        )
        or "a candidate"
    )

    live = (
        interview["send_invites"]
        and interview["scheduled_start"] is not None
        and interview["status"] not in ("cancelled", "no_show", "unscheduled")
    )
    # An interview day: the candidate's invitation is the day's, on its first live session.
    day: list[dict[str, object]] = []
    if interview["loop_id"]:
        day = list(
            await (
                await conn.execute(
                    """
                    select i.id, i.title, i.scheduled_start, i.scheduled_end, i.timezone,
                           l.title as loop_title,
                           (select string_agg(coalesce(u.full_name, u.email::text)
                                              || coalesce(' (' || u.job_title || ')', ''), ', '
                                              order by u.full_name)
                              from interview_participant p join app_user u on u.id = p.user_id
                             where p.interview_id = i.id and p.role = 'interviewer') as panel
                      from interview i join interview_loop l on l.id = i.loop_id
                     where i.loop_id = %s and i.send_invites and i.scheduled_start is not null
                       and i.status not in ('cancelled', 'no_show', 'unscheduled')
                     order by i.scheduled_start, i.loop_position
                    """,
                    (interview["loop_id"],),
                )
            ).fetchall()
        )
    holds_day = bool(day) and day[0]["id"] == interview_id

    desired: dict[str, Recipient] = {}
    if live:
        if (
            candidate
            and candidate["email"]
            and candidate["redacted_at"] is None
            and not candidate["withdrawn"]
            and (not interview["loop_id"] or holds_day)
        ):
            desired[candidate["email"].lower()] = Recipient(
                "candidate", candidate["email"], candidate_name, None
            )
        interviewers = await (
            await conn.execute(
                """
                select u.id, u.email::text as email, u.full_name
                  from interview_participant p
                  join app_user u on u.id = p.user_id
                  join membership m on m.user_id = u.id and m.org_id = %s and m.is_active
                 where p.interview_id = %s
                   -- A shadow sits in on the interview, so they are invited to it.
                   and p.role in ('interviewer', 'shadow', 'organizer')
                 order by u.full_name, u.email
                """,
                (interview["org_id"], interview_id),
            )
        ).fetchall()
        for person in interviewers:
            desired.setdefault(
                person["email"].lower(),
                Recipient("interviewer", person["email"], person["full_name"], person["id"]),
            )

    latest = {
        row["email"].lower(): row
        for row in await (
            await conn.execute(
                """
                select distinct on (lower(email)) email::text as email, method::text as method,
                       fingerprint, recipient_kind::text as recipient_kind, user_id
                  from interview_invite
                 where interview_id = %s
                 order by lower(email), created_at desc, id desc
                """,
                (interview_id,),
            )
        ).fetchall()
    }

    cfg = settings()
    sender = await (
        await conn.execute(
            "select email::text as email from app_user where id = %s", (caller.user_id,)
        )
    ).fetchone()
    organizer = (
        cfg.imap_reply_address
        or await organization_from_address(conn)
        or cfg.smtp_from_address
        or (sender["email"] if sender else "")
    )
    if not organizer:
        return 0

    interviewer_names = [r.name or r.email for r in desired.values() if r.kind == "interviewer"]
    profile = f"{site_address()}/candidates/{interview['candidate_id']}" if site_address() else None
    # Asked about recording ahead (migration 0090): the candidate answers in the portal.
    asked = await (
        await conn.execute(
            "select recording_asked(%s) as asked, o.slug from organization o where o.id = %s",
            (interview_id, interview["org_id"]),
        )
    ).fetchone()
    recording_line = ""
    if asked and asked["asked"]:
        portal = f"{site_address()}/careers/{asked['slug']}/portal" if site_address() else None
        recording_line = invitation_note(portal)

    panel = await (
        await conn.execute(
            """
            select coalesce(u.full_name, u.email::text) as name, u.job_title
              from interview_participant p join app_user u on u.id = p.user_id
             where p.interview_id = %s and p.role = 'interviewer'
             order by u.full_name
            """,
            (interview_id,),
        )
    ).fetchall()
    meeting = ", ".join(
        row["name"] + (f" ({row['job_title']})" if row["job_title"] else "") for row in panel
    )
    portal_slug = asked["slug"] if asked else None
    portal_link = (
        f"{site_address()}/careers/{portal_slug}/portal" if site_address() and portal_slug else None
    )
    adjustments_line = (
        " If anything would help you do your best, such as step-free access, extra time or"
        f" captions, ask in your candidate portal: {portal_link}"
        if portal_link
        else ""
    )

    def times(recipient: Recipient) -> tuple[dt.datetime | None, dt.datetime | None]:
        if recipient.kind == "candidate" and holds_day:
            last = day[-1]
            return (
                day[0]["scheduled_start"],  # type: ignore[return-value]
                last["scheduled_end"] or last["scheduled_start"],
            )
        return interview["scheduled_start"], interview["scheduled_end"]

    def content(recipient: Recipient) -> tuple[str, str]:
        kind = interview["kind"].replace("_", " ")
        # "Systems design (technical)", but not "Phone screen (phone screen)".
        detail = interview["title"] + ("" if kind in interview["title"].lower() else f" ({kind})")
        if recipient.kind == "candidate" and holds_day:
            summary = f"Interview day with {interview['org_name']}: {interview['job_title']}"
            stops = [
                f"{when_label(row['scheduled_start'], row['scheduled_end'], row['timezone'])}"  # type: ignore[arg-type]
                f" {row['title']}" + (f", with {row['panel']}" if row["panel"] else "")
                for row in day
            ]
            description = (
                f"{day[0]['loop_title']} for the {interview['job_title']} role at"
                f" {interview['org_name']}. The day: " + "; ".join(stops) + "."
                + (f" To prepare: {interview['prep_notes']}" if interview["prep_notes"] else "")
                + adjustments_line
                + recording_line
            )
        elif recipient.kind == "candidate":
            summary = f"Interview with {interview['org_name']}: {interview['job_title']}"
            description = (
                f"{detail} for the {interview['job_title']} role at {interview['org_name']}."
                + (f" You will meet {meeting}." if meeting else "")
                + (f" To prepare: {interview['prep_notes']}" if interview["prep_notes"] else "")
                + adjustments_line
                + recording_line
            )
        else:
            summary = f"Interview: {candidate_name}, {interview['job_title']}"
            description = f"{detail} with {candidate_name} for {interview['job_title']}."
            if interviewer_names:
                description += " Interviewers: " + ", ".join(interviewer_names) + "."
            if profile:
                description += f" Candidate profile: {profile}"
        if interview["video_url"]:
            description += f" Join: {interview['video_url']}"
        return summary, description

    def fingerprint(recipient: Recipient) -> str:
        summary, description = content(recipient)
        begins, ends = times(recipient)
        payload = [
            summary,
            description,
            interview["location_text"],
            begins.isoformat() if begins else None,
            ends.isoformat() if ends else None,
        ]
        return hashlib.sha256(json.dumps(payload).encode()).hexdigest()

    requests = [
        r
        for key, r in desired.items()
        if key not in latest
        or latest[key]["method"] == "cancel"
        or latest[key]["fingerprint"] != fingerprint(r)
    ]
    cancels = [
        Recipient(row["recipient_kind"], row["email"], None, row["user_id"])
        for key, row in latest.items()
        if row["method"] == "request" and key not in desired
    ]
    if not requests and not cancels:
        return 0

    sequence = interview["invite_sequence"] + 1
    await conn.execute(
        "update interview set invite_sequence = %s where id = %s", (sequence, interview_id)
    )
    async def insert(recipient: Recipient, method: str) -> None:
        summary, description = content(recipient)
        start, finish = times(recipient)
        when = when_label(start, finish, interview["timezone"]) if start else ""
        if method == "REQUEST":
            subject = f"Invitation: {summary}"
            body = f"{summary}\n\nWhen: {when}\n"
            if interview["location_text"]:
                body += f"Where: {interview['location_text']}\n"
            if interview["video_url"]:
                body += f"Join: {interview['video_url']}\n"
                # The description ends with it too, for the calendar event.
                description = description.removesuffix(f" Join: {interview['video_url']}")
            body += f"\n{description}\n\nThe attached invitation adds this to your calendar."
            ics_start = start or dt.datetime.now(dt.UTC)
        else:
            subject = f"Cancelled: {summary}"
            body = f"{summary}\n\nThis interview is no longer planned for you"
            body += f" ({when}).\n" if when else ".\n"
            body += "\nThe attached cancellation removes it from your calendar."
            # A cancellation of an event that lost its time still needs one to name the event.
            ics_start = start or dt.datetime.now(dt.UTC)
        ics = invitation(
            interview_id=str(interview_id),
            method=method,
            sequence=sequence,
            start=ics_start,
            end=finish if start else None,
            summary=summary,
            description=description,
            location=interview["location_text"],
            organizer_email=organizer,
            organizer_name=interview["org_name"],
            attendees=[(recipient.email, recipient.name)],
        )
        await conn.execute(
            """
            insert into interview_invite (org_id, interview_id, recipient_kind, user_id, email,
                method, sequence, fingerprint, subject, body_text, ics, queued_by)
            values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            """,
            (
                interview["org_id"],
                interview_id,
                recipient.kind,
                recipient.user_id,
                recipient.email,
                method.lower(),
                sequence,
                fingerprint(recipient) if method == "REQUEST" else "cancelled",
                subject,
                body,
                ics,
                caller.user_id,
            ),
        )

    for recipient in requests:
        await insert(recipient, "REQUEST")
    for recipient in cancels:
        await insert(recipient, "CANCEL")
    return len(requests) + len(cancels)


async def complete_held_interviews(limit: int = 500) -> int:
    """Mark interviews whose window has passed as completed (0140).

    Nothing used to write 'completed', so every reader that needed to know
    whether an interview had happened inferred it from the clock. The helpers
    in 0140 still answer that way, so this running late changes no permission
    and blocks nobody; it is what makes the stored status true for reporting,
    the interview list and anything else reading the column.
    """
    async with unscoped_tx() as conn:
        row = await (
            await conn.execute("select complete_due_interviews(%s) as done", (limit,))
        ).fetchone()
    done = int(row["done"]) if row else 0
    if done:
        log.info("Marked %s interview(s) as completed.", done)
    return done


async def cancel_closed_interviews(limit: int = 50) -> int:
    """Cancel the invitations to interviews that closed with their application (0100).

    The database cancels the interviews themselves the moment an application is
    rejected or withdrawn, by whatever route; this tells the people invited.
    """
    async with unscoped_tx() as conn:
        owed = await (
            await conn.execute("select * from interview_cancellations_owed(%s)", (limit,))
        ).fetchall()
    queued = 0
    for row in owed:
        if row["user_id"] is None:
            continue
        acting = Principal(org_id=row["org_id"], user_id=row["user_id"])
        async with tenant_tx(acting) as conn:
            queued += await queue_invites(conn, acting, row["interview_id"])
    if queued:
        log.info("Queued %s cancellation(s) for interviews of closed applications.", queued)
    return queued


async def deliver_invites(limit: int = 100) -> int:
    """Send queued invitations, each through its organization's account.

    An organization that cannot send yet keeps its invitations queued, and
    each interview says who holds one.
    """
    from ats.core.mail_delivery import Accounts, smtp_problem, worker_config
    from ats.core.messaging import get_email_sender

    if not site_address():
        return 0
    async with unscoped_tx() as conn:
        pending = await (
            await conn.execute(
                "select * from sendable_interview_invites(%s, %s)",
                (server_config() is not None, limit),
            )
        ).fetchall()
    accounts: Accounts = {}
    sent = 0
    for invite in pending:
        config, problem = await worker_config(invite["org_id"], accounts)
        if problem or config is None:
            continue
        async with unscoped_tx() as conn:
            claimed = await (
                await conn.execute("select * from claim_interview_invite(%s)", (invite["id"],))
            ).fetchone()
        if claimed is None:
            continue
        ok, reason = False, None
        try:
            provider_id = await get_email_sender(config).send(
                to=[claimed["email"]],
                subject=claimed["subject"],
                body_text=claimed["body_text"],
                from_address=config.from_address,
                calendar=(claimed["method"], claimed["ics"]),
            )
            ok = provider_id is not None
            reason = None if ok else "The mail adapter did not confirm submission."
        except (OSError, ValueError) as exc:
            log.exception("Invitation delivery failed.")
            reason = smtp_problem(exc, config) + " Check the mail server before retrying."
        async with unscoped_tx() as conn:
            await conn.execute(
                "select finish_interview_invite(%s, %s, %s)", (invite["id"], ok, reason)
            )
        sent += int(ok)
    return sent


async def queue_loop_invites(
    conn: Conn, caller: Principal, loop_id: uuid.UUID, *, skip: uuid.UUID | None = None
) -> int:
    """Bring every session of an interview day up to date: one changed session
    changes the candidate's itinerary, and which session carries it."""
    rows = await (
        await conn.execute("select id from interview where loop_id = %s", (loop_id,))
    ).fetchall()
    queued = 0
    for row in rows:
        if row["id"] != skip:
            queued += await queue_invites(conn, caller, row["id"])
    return queued
