"""Candidate self-scheduling: which times can be offered, and who is busy.

Two ways to offer times. A recruiter can pick them, which needs no knowledge of
anyone's calendar and so cannot double-book against it. Or they come from the
weekly hours interviewers set for themselves, less whatever they are already
busy with; every interviewer on the panel has to be free for a time to appear.

What "busy" means is behind `BusySource`: interviews already scheduled in openATS,
and the calendars members have connected. Either one being busy is busy.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Protocol
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from ats.db import Conn

# A candidate choosing from hundreds of times is not choosing. The page groups
# them by day, and this is several weeks of half-hour steps at most.
MAX_SLOTS = 300


@dataclass(frozen=True, slots=True, order=True)
class Interval:
    start: dt.datetime
    end: dt.datetime

    def overlaps(self, other: Interval) -> bool:
        return self.start < other.end and other.start < self.end


@dataclass(frozen=True, slots=True)
class WeeklyHours:
    """One stretch of a working week, in the interviewer's own wall-clock time.

    `weekday` is ISO: Monday is 1. Kept as wall-clock time rather than UTC so
    that 09:00 stays 09:00 on both sides of a daylight-saving change.
    """

    weekday: int
    start: dt.time
    end: dt.time
    timezone: str


def zone(name: str | None) -> ZoneInfo:
    try:
        return ZoneInfo(name or "UTC")
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("UTC")


def valid_timezone(name: str) -> bool:
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return False
    return True


def _wall(day: dt.date, time: dt.time, tz: ZoneInfo) -> dt.datetime:
    """A local time on a date, as an aware instant.

    In the hour a clock skips, the local time does not exist; fold=0 moves it
    forward, which keeps the stretch inside the hours the person gave.
    """
    return dt.datetime.combine(day, time, tzinfo=tz).astimezone(dt.UTC)


def expand(hours: Iterable[WeeklyHours], start: dt.datetime, end: dt.datetime) -> list[Interval]:
    """Concrete stretches of availability between two instants, merged."""
    stretches: list[Interval] = []
    for row in hours:
        tz = zone(row.timezone)
        # A day either side, because a day in the person's zone can begin
        # before or end after the same date in UTC.
        day = start.astimezone(tz).date() - dt.timedelta(days=1)
        last = end.astimezone(tz).date() + dt.timedelta(days=1)
        while day <= last:
            if day.isoweekday() == row.weekday:
                stretch = Interval(_wall(day, row.start, tz), _wall(day, row.end, tz))
                clipped = Interval(max(stretch.start, start), min(stretch.end, end))
                if clipped.start < clipped.end:
                    stretches.append(clipped)
            day += dt.timedelta(days=1)
    return merge(stretches)


def merge(intervals: Iterable[Interval]) -> list[Interval]:
    merged: list[Interval] = []
    for current in sorted(intervals):
        if merged and current.start <= merged[-1].end:
            last = merged[-1]
            merged[-1] = Interval(last.start, max(last.end, current.end))
        else:
            merged.append(current)
    return merged


def subtract(free: Sequence[Interval], busy: Iterable[Interval]) -> list[Interval]:
    remaining = list(free)
    for block in merge(busy):
        after: list[Interval] = []
        for stretch in remaining:
            if not stretch.overlaps(block):
                after.append(stretch)
                continue
            if stretch.start < block.start:
                after.append(Interval(stretch.start, block.start))
            if block.end < stretch.end:
                after.append(Interval(block.end, stretch.end))
        remaining = after
    return remaining


def intersect(a: Sequence[Interval], b: Sequence[Interval]) -> list[Interval]:
    result: list[Interval] = []
    i = j = 0
    while i < len(a) and j < len(b):
        start, end = max(a[i].start, b[j].start), min(a[i].end, b[j].end)
        if start < end:
            result.append(Interval(start, end))
        if a[i].end < b[j].end:
            i += 1
        else:
            j += 1
    return result


def _align(value: dt.datetime, step: dt.timedelta, tz: ZoneInfo) -> dt.datetime:
    """Round up to the step, counted from the hour where the times are read.

    Counted in that zone rather than UTC, so a half-hour step still reads as
    :00 and :30 in a zone whose offset is not a whole number of hours.
    """
    local = value.astimezone(tz)
    hour = local.replace(minute=0, second=0, microsecond=0)
    steps = -(-(local - hour) // step)
    return (hour + steps * step).astimezone(dt.UTC)


def open_slots(
    *,
    hours: Mapping[uuid.UUID, Sequence[WeeklyHours]],
    busy: Mapping[uuid.UUID, Sequence[Interval]],
    window: Interval,
    duration: dt.timedelta,
    step: dt.timedelta = dt.timedelta(minutes=30),
    buffer: dt.timedelta = dt.timedelta(0),
    timezone: str | None = None,
    limit: int = MAX_SLOTS,
) -> list[Interval]:
    """Times of `duration` inside `window` when every interviewer is free.

    An interviewer with no hours set is never free. `buffer` keeps that much
    clear either side of anything they are already busy with. Start times fall
    on whole steps in `timezone`.
    """
    if not hours or duration <= dt.timedelta(0) or step <= dt.timedelta(0):
        return []
    common: list[Interval] | None = None
    for user_id, rows in hours.items():
        padded = (
            Interval(block.start - buffer, block.end + buffer) for block in busy.get(user_id, ())
        )
        free = subtract(expand(rows, window.start, window.end), padded)
        common = free if common is None else intersect(common, free)
        if not common:
            return []
    tz = zone(timezone)
    slots: list[Interval] = []
    for stretch in common or []:
        begin = _align(stretch.start, step, tz)
        while begin + duration <= stretch.end:
            slots.append(Interval(begin, begin + duration))
            if len(slots) >= limit:
                return slots
            begin += step
    return slots


def clashes(slot: Interval, busy: Mapping[uuid.UUID, Sequence[Interval]]) -> list[uuid.UUID]:
    """Who among the panel is busy at some point during `slot`."""
    return [user_id for user_id, blocks in busy.items() if any(slot.overlaps(b) for b in blocks)]


# ---------------------------------------------------------------------------
# Where busy time comes from
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class BusyTimes:
    """Busy stretches per person, and whose calendar could not be checked."""

    blocks: dict[uuid.UUID, list[Interval]] = field(default_factory=dict)
    # A source that could not be read says why, rather than making up an answer.
    unreadable: dict[uuid.UUID, str] = field(default_factory=dict)


class BusySource(Protocol):
    async def busy(
        self,
        conn: Conn,
        user_ids: Sequence[uuid.UUID],
        window: Interval,
        *,
        ignore_interview: uuid.UUID | None = None,
    ) -> BusyTimes:
        """Busy stretches per person inside the window. Times only, no details.

        `ignore_interview` leaves out the interview being moved, so its own
        current time does not stop it moving to an overlapping one.
        """
        ...


class InterviewBusy:
    """Interviews already scheduled in openATS, across every job in the organization.

    Read through a database function that returns start and end only, so
    working out a panel's free time does not reveal which candidates or jobs
    they are interviewing for, including to a candidate's booking page.
    """

    async def busy(
        self,
        conn: Conn,
        user_ids: Sequence[uuid.UUID],
        window: Interval,
        *,
        ignore_interview: uuid.UUID | None = None,
    ) -> BusyTimes:
        result = BusyTimes({user_id: [] for user_id in user_ids})
        if not user_ids:
            return result
        rows = await (
            await conn.execute(
                "select user_id, busy_start, busy_end from member_busy_intervals(%s, %s, %s, %s)",
                (list(user_ids), window.start, window.end, ignore_interview),
            )
        ).fetchall()
        for row in rows:
            result.blocks.setdefault(row["user_id"], []).append(
                Interval(row["busy_start"], row["busy_end"])
            )
        return result


class ConnectedCalendarBusy:
    """Busy time in members' connected Google or Microsoft calendars."""

    async def busy(
        self,
        conn: Conn,
        user_ids: Sequence[uuid.UUID],
        window: Interval,
        *,
        ignore_interview: uuid.UUID | None = None,
    ) -> BusyTimes:
        from ats.core.calendar_sync import read_busy

        reading = await read_busy(conn, user_ids, window)
        blocks = reading.busy
        if ignore_interview is not None and blocks:
            # The interview being moved is in its panel's calendars too, by
            # invitation or written directly. Its own time is not a clash.
            own = await (
                await conn.execute(
                    "select scheduled_start, scheduled_end from interview where id = %s",
                    (ignore_interview,),
                )
            ).fetchone()
            if own and own["scheduled_start"]:
                end = own["scheduled_end"] or own["scheduled_start"] + dt.timedelta(minutes=30)
                current = [Interval(own["scheduled_start"], end)]
                blocks = {user: subtract(found, current) for user, found in blocks.items()}
        return BusyTimes(blocks, reading.unreadable)


class CombinedBusy:
    """Busy in any source is busy."""

    def __init__(self, *sources: BusySource) -> None:
        self.sources = sources

    async def busy(
        self,
        conn: Conn,
        user_ids: Sequence[uuid.UUID],
        window: Interval,
        *,
        ignore_interview: uuid.UUID | None = None,
    ) -> BusyTimes:
        result = BusyTimes({user_id: [] for user_id in user_ids})
        for source in self.sources:
            found = await source.busy(conn, user_ids, window, ignore_interview=ignore_interview)
            for user_id, blocks in found.blocks.items():
                result.blocks.setdefault(user_id, []).extend(blocks)
            result.unreadable.update(found.unreadable)
        result.blocks = {user_id: merge(blocks) for user_id, blocks in result.blocks.items()}
        return result


def busy_source() -> BusySource:
    return CombinedBusy(InterviewBusy(), ConnectedCalendarBusy())


def day_starts(
    *,
    free: Sequence[Sequence[Interval]],
    durations: Sequence[dt.timedelta],
    gap: dt.timedelta,
    window: Interval,
    step: dt.timedelta = dt.timedelta(minutes=30),
    timezone: str | None = None,
    limit: int = 20,
) -> list[list[Interval]]:
    """Ways to fit an interview day: sessions in order, `gap` apart, each inside
    the free time of its own panel (`free[n]` for session n). Each answer is the
    list of session times; starts fall on whole steps in `timezone`."""
    if not free or len(free) != len(durations) or any(d <= dt.timedelta(0) for d in durations):
        return []
    total = sum(durations, dt.timedelta(0)) + gap * (len(durations) - 1)
    tz = zone(timezone)
    found: list[list[Interval]] = []
    begin = _align(window.start, step, tz)
    while begin + total <= window.end and len(found) < limit:
        sessions: list[Interval] = []
        at = begin
        for stretches, length in zip(free, durations, strict=True):
            slot = Interval(at, at + length)
            if not any(s.start <= slot.start and slot.end <= s.end for s in stretches):
                break
            sessions.append(slot)
            at = slot.end + gap
        if len(sessions) == len(durations):
            found.append(sessions)
            # An hour on, so the choices differ by more than a step.
            begin = _align(begin + max(step, dt.timedelta(hours=1)), step, tz)
            continue
        begin += step
    return found
