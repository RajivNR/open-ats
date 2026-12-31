"""Resume parsing.

Two adapters behind one protocol. Which one runs is deployment configuration,
not a code path, because the choice is a policy decision an operator makes:
sending candidate documents to a third party is exactly the kind of thing a data
protection officer wants to decide rather than inherit.
"""

from __future__ import annotations

from typing import Protocol

from ats.config import settings
from ats.core.parsing.types import (
    ParsedEducation,
    ParsedLink,
    ParsedResume,
    ParsedWorkExperience,
    ParseOutcome,
)


class ResumeParser(Protocol):
    name: str
    version: str
    model_key: str | None
    model_version: str | None

    async def parse(self, data: bytes, mime_type: str, filename: str) -> ParseOutcome: ...


def get_parser(name: str | None = None) -> ResumeParser:
    choice = (name or settings().resume_parser).lower()

    # "model" sends the CV to whichever provider AI_PROVIDER names; "claude"
    # is its original name and still works.
    if choice in ("claude", "model"):
        from ats.core.parsing.claude import ClaudeResumeParser

        return ClaudeResumeParser(api_key=settings().anthropic_api_key)

    if choice == "heuristic":
        from ats.core.parsing.heuristic import HeuristicResumeParser

        return HeuristicResumeParser()

    raise ValueError(f"Unknown resume parser {choice!r}. Use 'model' or 'heuristic'.")


__all__ = [
    "ParseOutcome",
    "ParsedEducation",
    "ParsedLink",
    "ParsedResume",
    "ParsedWorkExperience",
    "ResumeParser",
    "get_parser",
]
