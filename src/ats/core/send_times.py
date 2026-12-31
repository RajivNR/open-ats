"""When an email to a candidate goes, in their own time (migration 0097).

Two things a person can ask for: a set time in the candidate's timezone ("send
at 9 tomorrow, their time"), or, with the organization's quiet hours on, that
anything written late at night or at the weekend waits for the next morning.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


@dataclass(frozen=True)
class QuietHours:
    start: int = 19
    end: int = 8
    skip_weekends: bool = True

    def quiet(self, local: dt.datetime) -> bool:
        if self.skip_weekends and local.isoweekday() >= 6:
            return True
        hour = local.hour
        if self.start > self.end:
            # Overnight: 19:00 to 08:00.
            return hour >= self.start or hour < self.end
        return self.start <= hour < self.end


def zone(name: str | None) -> ZoneInfo:
    try:
        return ZoneInfo(name or "UTC")
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("UTC")


def next_allowed(now: dt.datetime, tz: ZoneInfo, hours: QuietHours) -> dt.datetime | None:
    """When a message written now may go, or None when it may go now."""
    local = now.astimezone(tz)
    if not hours.quiet(local):
        return None
    # The next time quiet hours end on a day that is not skipped.
    day = local.date()
    for _ in range(9):
        candidate = dt.datetime.combine(day, dt.time(hours.end), tzinfo=tz)
        if candidate > local and not hours.quiet(candidate):
            return candidate.astimezone(dt.UTC)
        day += dt.timedelta(days=1)
    return None


def local_to_utc(local: dt.datetime, tz: ZoneInfo) -> dt.datetime:
    """A wall-clock time in the candidate's timezone, as an instant."""
    if local.tzinfo is not None:
        return local.astimezone(dt.UTC)
    return local.replace(tzinfo=tz).astimezone(dt.UTC)
