"""Reuse a person's Reports dashboard for a short while.

The dashboard is one large read over every application the caller can see, and
people return to it, switch tabs and come back, or have it open while others do
the same. Its numbers describe weeks and months, so an answer up to
ANALYTICS_CACHE_SECONDS old is still the right answer for the question asked.

Entries are keyed by organization, user and every query parameter, so nobody
is shown a report computed under someone else's permissions. The cache belongs
to one API process and is lost on restart; a second process computes its own.
"""

from __future__ import annotations

import time
from collections import OrderedDict
from collections.abc import Hashable

from ats.config import settings

# Enough for every person in a large organization to have a few periods open.
MAX_ENTRIES = 2000


class TtlCache[T]:
    def __init__(self, max_entries: int = MAX_ENTRIES) -> None:
        self.max_entries = max_entries
        self._entries: OrderedDict[Hashable, tuple[float, T]] = OrderedDict()

    def get(self, key: Hashable) -> T | None:
        entry = self._entries.get(key)
        if entry is None:
            return None
        expires, value = entry
        if time.monotonic() >= expires:
            del self._entries[key]
            return None
        return value

    def put(self, key: Hashable, value: T) -> None:
        seconds = settings().analytics_cache_seconds
        if seconds <= 0:
            return
        self._entries[key] = (time.monotonic() + seconds, value)
        self._entries.move_to_end(key)
        while len(self._entries) > self.max_entries:
            self._entries.popitem(last=False)

    def clear(self) -> None:
        self._entries.clear()

    def __len__(self) -> int:
        return len(self._entries)
