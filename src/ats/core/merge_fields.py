"""Filling {{placeholders}} in an email for one person (migration 0097).

An email that goes out with braces in it, or with a blank where a name should
be, reads as a form letter gone wrong. So a placeholder that cannot be filled
is never sent empty: the caller is told which, and refuses or skips.
"""

from __future__ import annotations

import re

# What a person's email can say about the candidate and themselves.
PLACEHOLDERS: dict[str, str] = {
    "candidate_first_name": "The candidate's first name",
    "candidate_name": "The candidate's full name",
    "job_title": "The job they applied for, their newest open application",
    "organization_name": "Your organization's name",
    "sender_name": "Your name",
    "sender_first_name": "Your first name",
}

_PLACEHOLDER = re.compile(r"\{\{\s*([^}]*?)\s*\}\}")


def unfilled(*texts: str | None) -> list[str]:
    """Placeholders still in the text, in the order they first appear."""
    found: list[str] = []
    for text in texts:
        for match in _PLACEHOLDER.finditer(text or ""):
            if match.group(1) not in found:
                found.append(match.group(1))
    return found


def render(text: str, facts: dict[str, str | None]) -> tuple[str, list[str]]:
    """The text with every placeholder it can fill filled, and those it could not."""
    missing: list[str] = []

    def fill(match: re.Match[str]) -> str:
        key = match.group(1)
        value = (facts.get(key) or "").strip() if key in PLACEHOLDERS else ""
        if not value:
            if key not in missing:
                missing.append(key)
            return match.group(0)
        return value

    return _PLACEHOLDER.sub(fill, text), missing


def first_name(name: str | None) -> str | None:
    parts = (name or "").split()
    return parts[0] if parts else None
