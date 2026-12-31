"""RFC 5545 calendar files: the download, and the invitations sent by email.

The download never sends anything. Invitations follow RFC 5546 (iTIP): the same
UID as the download, a SEQUENCE that rises with each revision, and METHOD
REQUEST or CANCEL, which is what lets a calendar update or remove the event it
already holds.
"""

from __future__ import annotations

import datetime as dt
from typing import Any


def escape(value: str) -> str:
    return (
        value.replace("\\", "\\\\")
        .replace("\r\n", "\n")
        .replace("\r", "\n")
        .replace("\n", r"\n")
        .replace(";", r"\;")
        .replace(",", r"\,")
    )


def fold(line: str) -> str:
    """Fold at 75 octets without splitting a UTF-8 character."""
    chunks = []
    current = ""
    for char in line:
        if len((current + char).encode("utf-8")) > 75:
            chunks.append(current)
            current = " "
        current += char
    chunks.append(current)
    return "\r\n".join(chunks)


def _stamp(value: dt.datetime) -> str:
    return value.astimezone(dt.UTC).strftime("%Y%m%dT%H%M%SZ")


def calendar_event(row: dict[str, Any]) -> str:
    start = row["scheduled_start"]
    end = row["scheduled_end"] or start + dt.timedelta(minutes=30)
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//ATS//Interview//EN",
        "CALSCALE:GREGORIAN",
        "BEGIN:VEVENT",
        f"UID:{row['id']}@ats",
        "DTSTAMP:" + _stamp(dt.datetime.now(dt.UTC)),
        "DTSTART:" + _stamp(start),
        "DTEND:" + _stamp(end),
        "SUMMARY:" + escape(row["title"]),
        "LOCATION:" + escape(row.get("location_text") or ""),
        "DESCRIPTION:" + escape(row.get("video_url") or ""),
        "STATUS:" + ("CANCELLED" if row["status"] == "cancelled" else "CONFIRMED"),
        "LAST-MODIFIED:" + _stamp(row["updated_at"]),
        "END:VEVENT",
        "END:VCALENDAR",
    ]
    return "\r\n".join(fold(line) for line in lines) + "\r\n"


def _address(email: str, name: str | None) -> str:
    """A calendar user address with an optional display name.

    CN is a quoted parameter value, so a quote or line break in a name would end
    it early; both are replaced rather than escaped, which RFC 5545 does not allow.
    """
    common = " ".join((name or "").replace('"', "'").split())
    if any(ch in email for ch in ('"', ";", ":", "\r", "\n", " ")):
        raise ValueError("unusable email address for a calendar invitation")
    return (f';CN="{common}"' if common else "") + f":mailto:{email}"


def invitation(
    *,
    interview_id: str,
    method: str,
    sequence: int,
    start: dt.datetime,
    end: dt.datetime | None,
    summary: str,
    description: str,
    location: str | None,
    organizer_email: str,
    organizer_name: str,
    attendees: list[tuple[str, str | None]],
    now: dt.datetime | None = None,
) -> str:
    """One iTIP message. `method` is REQUEST or CANCEL."""
    if method not in ("REQUEST", "CANCEL"):
        raise ValueError("method must be REQUEST or CANCEL")
    finish = end or start + dt.timedelta(minutes=30)
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//ATS//Interview//EN",
        "CALSCALE:GREGORIAN",
        f"METHOD:{method}",
        "BEGIN:VEVENT",
        # The download's UID, so an exported event and an invitation are one event.
        f"UID:{interview_id}@ats",
        f"SEQUENCE:{sequence}",
        "DTSTAMP:" + _stamp(now or dt.datetime.now(dt.UTC)),
        "DTSTART:" + _stamp(start),
        "DTEND:" + _stamp(finish),
        "SUMMARY:" + escape(summary),
        "DESCRIPTION:" + escape(description),
        *(["LOCATION:" + escape(location)] if location else []),
        "ORGANIZER" + _address(organizer_email, organizer_name),
        *(
            "ATTENDEE;ROLE=REQ-PARTICIPANT;PARTSTAT=NEEDS-ACTION;RSVP=FALSE" + _address(email, name)
            for email, name in attendees
        ),
        "STATUS:" + ("CANCELLED" if method == "CANCEL" else "CONFIRMED"),
        "TRANSP:OPAQUE",
        "END:VEVENT",
        "END:VCALENDAR",
    ]
    return "\r\n".join(fold(line) for line in lines) + "\r\n"
