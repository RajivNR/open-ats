"""Conservative, one-to-one matching of new CV rows to reviewed records.

Positions are presentation, never identity. Compare both a person's correction
and its original parse. Ambiguous rows remain unconfirmed for a human to review.
"""

from __future__ import annotations

import datetime as dt
import re
import unicodedata
from typing import Any


def normalized(value: Any) -> str:
    return " ".join(re.findall(r"\w+", unicodedata.normalize("NFKC", str(value or "")).casefold()))


def _date(value: Any) -> str:
    if isinstance(value, dt.date):
        return value.isoformat()
    parts = str(value or "").split("-")
    try:
        return dt.date(*[int(p) for p in (parts + ["1", "1"])[:3]]).isoformat()
    except ValueError:
        return normalized(value)


def _name(value: Any, work: bool) -> str:
    name = normalized(value)
    if work:
        name = re.sub(r"(?: (?:ltd|limited|inc|incorporated|llc|plc|corp|corporation))+$", "", name)
    return name


def _score(new: dict[str, Any], old: dict[str, Any], work: bool) -> int:
    anchor = "company" if work else "institution"
    if not _name(new.get(anchor), work) or _name(new.get(anchor), work) != _name(
        old.get(anchor), work
    ):
        return 0
    start, previous_start = _date(new.get("start_date")), _date(old.get("start_date"))
    if start and previous_start and start != previous_start:
        return 0  # Separate periods at the same employer or institution.
    fields = ("title",) if work else ("degree", "field_of_study")
    if any(new.get(f) and old.get(f) and normalized(new[f]) != normalized(old[f]) for f in fields):
        return 0  # A shared date alone must not hide a different role or degree.
    agreements = sum(
        bool(normalized(new.get(f))) and normalized(new.get(f)) == normalized(old.get(f))
        for f in fields
    )
    date_match = bool(start and start == previous_start)
    if agreements or date_match:
        return 3 + agreements + int(date_match)
    # Sparse rows can match by name only if neither side contradicts the other.
    if any(new.get(f) and old.get(f) for f in fields):
        return 0
    return 1


def reviewed_matches(
    incoming: list[dict[str, Any]], reviewed: list[dict[str, Any]], *, work: bool
) -> set[int]:
    scores = {
        (i, j): max(_score(row, old, work), _score(row, old.get("original") or {}, work))
        for i, row in enumerate(incoming)
        for j, old in enumerate(reviewed)
    }
    matched: set[int] = set()
    used: set[int] = set()
    # Resolve only mutual, unique best matches. A tie must not hide a new entry.
    while True:
        pairs = []
        for i in range(len(incoming)):
            if i in matched:
                continue
            choices = [(s, j) for (n, j), s in scores.items() if n == i and j not in used and s]
            if not choices:
                continue
            best = max(s for s, _ in choices)
            winners = [j for s, j in choices if s == best]
            if len(winners) != 1:
                continue
            j = winners[0]
            rivals = [(s, n) for (n, r), s in scores.items() if r == j and n not in matched]
            if [n for s, n in rivals if s >= best] == [i]:
                pairs.append((i, j))
        if not pairs:
            return matched
        matched.update(i for i, _ in pairs)
        used.update(j for _, j in pairs)
