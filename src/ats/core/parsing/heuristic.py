"""Resume parsing with no external service.

This exists so that self-hosting does not require an Anthropic account, and so
that an organization unwilling to send candidate documents to a third party
still has a working intake. That is a real constraint for the EU buyers this
project targets, not a hypothetical one.

It is deliberately worse than the model parser and says so: it reports `partial`
even when it finds plenty, because contact details are reliable here and work
history is not. The product surfaces that difference, since a recruiter should
know whether a pre-filled field came from a model or from a regular expression.
"""

from __future__ import annotations

import asyncio
import io
import re
import time
from typing import Any

from ats.core.parsing.types import (
    ParsedEducation,
    ParsedLink,
    ParsedResume,
    ParsedWorkExperience,
    ParseOutcome,
)

PARSER_NAME = "heuristic"
PARSER_VERSION = "1.0.0"

EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
# Deliberately loose. A missed number costs a retype; a wrong one is worse, so
# the shape is checked again after stripping punctuation.
PHONE = re.compile(r"(?:\+\d{1,3}[\s.-]?)?(?:\(\d{1,4}\)[\s.-]?)?\d[\d\s.-]{7,14}\d")
URL = re.compile(r"https?://[^\s,;)>\]]+", re.I)
# Resumes write profile links without the scheme far more often than with it:
# "linkedin.com/in/ada", "www.github.com/ada". Matched separately rather than by
# loosening URL, because a pattern that accepts any bare host also accepts the
# sentence "experience in node.js development".
BARE_PROFILE = re.compile(
    r"(?<![\w@./-])((?:www\.)?(?:linkedin\.com|github\.com)/[^\s,;)>\]]+)", re.I
)

SECTIONS = {
    "experience": re.compile(
        r"^\s*(work\s+)?(experience|employment|career history|professional experience)\s*:?\s*$",
        re.I,
    ),
    "education": re.compile(r"^\s*(education|academic background|qualifications)\s*:?\s*$", re.I),
    "skills": re.compile(r"^\s*(skills|technical skills|technologies|competencies)\s*:?\s*$", re.I),
}

_SEPARATORS = re.compile(r"[,;•·|]|\s{2,}")
_YEAR = re.compile(r"(19|20)\d{2}")
# "2021 - present", "(Jan 2019 – 2022)": the span that marks a job's first line.
_MONTH = r"(?:(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?\s+)?"
_SPAN = re.compile(
    rf"\(?\s*{_MONTH}((?:19|20)\d{{2}})\s*(?:-|–|—|to)\s*"
    rf"(?:{_MONTH}((?:19|20)\d{{2}})|(present|current|now|today))\s*\)?",
    re.I,
)
# A role and its employer: "Title, Company", "Title at Company", "Title | Company".
_ROLE_SPLIT = re.compile(r"\s+at\s+|\s*[,|@]\s*|\s+[-–—]\s+", re.I)
_DEGREE = re.compile(
    r"\b(B\.?\s?(?:Sc|A|E|Eng|Tech|Com)|M\.?\s?(?:Sc|A|E|Eng|Tech|Com|BA|Phil)|Ph\.?\s?D|"
    r"Bachelor(?:'s)?|Master(?:'s)?|Doctorate|Diploma|MBA|BBA|BCA|MCA)\b",
    re.I,
)


def extract_text(data: bytes, mime_type: str, filename: str) -> str:
    lowered = filename.lower()
    if lowered.endswith(".docx"):
        from ats.core.parsing.documents import docx_text

        return docx_text(data)
    if mime_type == "application/pdf" or lowered.endswith(".pdf"):
        try:
            from pypdf import PdfReader

            reader = PdfReader(io.BytesIO(data))
            return "\n".join(page.extract_text() or "" for page in reader.pages)
        except Exception as exc:
            raise ValueError("Could not extract text from this PDF.") from exc
    return data.decode("utf-8", errors="replace")


def _link_kind(url: str) -> str:
    lowered = url.lower()
    if "linkedin." in lowered:
        return "linkedin"
    if "github." in lowered:
        return "github"
    return "website"


def _links(text: str) -> list[ParsedLink]:
    """Every link in the document, scheme-less profile URLs included.

    A bare one is stored with https:// in front, because the column holds a URL
    and "linkedin.com/in/ada" is not one a browser will follow. Written first
    wins, so a resume carrying both forms of the same profile yields one link.
    """
    found: dict[str, str] = {}
    for url in URL.findall(text):
        trimmed = url.rstrip(".,")
        found.setdefault(trimmed.lower(), trimmed)
    for bare in BARE_PROFILE.findall(text):
        trimmed = bare.rstrip(".,")
        whole = f"https://{trimmed}"
        # Skip one already found with its scheme, however it was capitalised.
        if any(seen.endswith(trimmed.lower()) for seen in found):
            continue
        found.setdefault(whole.lower(), whole)
    return [ParsedLink(kind=_link_kind(url), url=url) for url in found.values()][:6]


def _split_sections(lines: list[str]) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    current: str | None = None
    for line in lines:
        heading = next((name for name, rx in SECTIONS.items() if rx.match(line)), None)
        if heading:
            current = heading
            found.setdefault(current, [])
            continue
        if current:
            found[current].append(line)
    return found


_BULLET = re.compile(r"^[•▪●◦‣\-*–]\s*")


def _continue(described: str, line: str) -> str:
    """Add a line to a description. A bullet, or a capitalised line after one
    that did not run on, starts a new point; anything else is the same
    sentence wrapped by the PDF onto the next line."""
    bullet = _BULLET.match(line)
    if bullet:
        return f"{described}\n{line[bullet.end():]}"
    tail = described.rstrip()
    last_word = tail.rsplit(None, 1)[-1].lower() if tail else ""
    joiners = {"and", "or", "of", "to", "the", "with", "for", "in", "a"}
    runs_on = tail.endswith((",", "-", "–", "&")) or last_word in joiners
    if line[:1].isupper() and not runs_on:
        return f"{described}\n{line}"
    return f"{described} {line}"


def _header_above(lines: list[str], at: int) -> list[int]:
    """Where dates have a line to themselves, the lines above that name the job:
    "Title, Company", or the title and then the company on a line each."""

    def could_name(index: int) -> bool:
        if index < 0:
            return False
        line = lines[index]
        return (
            len(line) <= 100
            and not _BULLET.match(line)
            and not _SPAN.search(line)
            and not line.endswith((".", ";"))
        )

    if not could_name(at - 1):
        return []
    two_lines = (
        len([p for p in _ROLE_SPLIT.split(lines[at - 1]) if p.strip()]) < 2
        and could_name(at - 2)
        # A line above that is clearly not the last job's description running on.
        and (at == 2 or bool(_BULLET.match(lines[at - 3])) or bool(_SPAN.search(lines[at - 3])))
    )
    return [at - 2, at - 1] if two_lines else [at - 1]


def _bare_span(line: str) -> bool:
    span = _SPAN.search(line)
    return span is not None and not (line[: span.start()] + line[span.end() :]).strip(" ,|-–—()\t")


def _work(lines: list[str]) -> list[ParsedWorkExperience]:
    """Jobs from an experience section: a line with a span of years starts one,
    and the lines after it, up to the next, describe it. A first reading, which
    the profile marks for someone to check."""
    headers = {i: _header_above(lines, i) for i, line in enumerate(lines) if _bare_span(line)}
    named = {above for found in headers.values() for above in found}
    jobs: list[ParsedWorkExperience] = []
    for number, line in enumerate(lines):
        if number in named:
            continue
        if headers.get(number):
            line = f"{', '.join(lines[i] for i in headers[number])} {line}"
        span = _SPAN.search(line)
        if span is None:
            if jobs and len(line) < 400:
                described = jobs[-1].description
                jobs[-1].description = (
                    _continue(described, line) if described else _BULLET.sub("", line)
                )
            continue
        head = (line[: span.start()] + " " + line[span.end() :]).strip(" ,|-–—()\t")
        parts = [part.strip() for part in _ROLE_SPLIT.split(head, maxsplit=1) if part.strip()]
        if not parts:
            continue
        title, company = (parts[0], parts[1]) if len(parts) == 2 else (None, parts[0])
        current = span.group(3) is not None
        jobs.append(
            ParsedWorkExperience(
                company=company[:200],
                title=title[:200] if title else None,
                start_date=span.group(1),
                end_date=None if current else span.group(2),
                is_current=current,
            )
        )
    return jobs


def _education(lines: list[str]) -> list[ParsedEducation]:
    """Lines naming a degree or carrying a year. "BSc Computer Science, University
    of Leeds" reads as the degree, its subject and the institution."""
    found: list[ParsedEducation] = []
    for line in lines:
        text = line.strip(" -•\t")
        degree = _DEGREE.search(text)
        if len(text) >= 160 or not (degree or _YEAR.search(text)):
            continue
        years = [match.group(0) for match in re.finditer(r"(?:19|20)\d{2}", text)]
        head = re.sub(r"\(?\b(?:19|20)\d{2}\b\)?", "", text)
        head = re.sub(r"\s*[-–—]\s*$", "", head.strip(" ,|()\t"))
        parts = [part.strip() for part in re.split(r"\s*[,|]\s*|\s+at\s+", head) if part.strip()]
        if degree and len(parts) >= 2 and degree.start() == 0:
            subject = parts[0][degree.end() :].strip(" ,-–") or None
            named = degree.group(0)
            if subject and subject.lower().startswith("of "):
                # "Bachelor of Arts": the subject is the degree's own name.
                named, subject = f"{named} {subject}", None
            elif subject and subject.lower().startswith("in "):
                subject = subject[3:].strip() or None
            found.append(
                ParsedEducation(
                    institution=parts[-1][:200],
                    degree=named[:200],
                    field_of_study=subject[:200] if subject else None,
                    end_date=years[-1] if years else None,
                )
            )
        else:
            found.append(ParsedEducation(institution=(head or text)[:200]))
    return found


def _guess_name(lines: list[str]) -> tuple[str | None, str | None]:
    """The name is usually the first short line that is not contact details."""
    for line in lines[:6]:
        if EMAIL.search(line) or URL.search(line) or any(ch.isdigit() for ch in line):
            continue
        words = line.split()
        if 1 < len(words) <= 4 and all(w[:1].isupper() for w in words if w):
            return words[0], " ".join(words[1:])
    return None, None


class HeuristicResumeParser:
    """Regular expressions over extracted text. Contact details only, honestly."""

    name = PARSER_NAME
    version = PARSER_VERSION
    model_key: str | None = None
    model_version: str | None = None

    async def parse(self, data: bytes, mime_type: str, filename: str) -> ParseOutcome:
        started = time.monotonic()
        base: dict[str, Any] = {"parser_name": PARSER_NAME, "parser_version": PARSER_VERSION}

        try:
            text = await asyncio.to_thread(extract_text, data, mime_type, filename)
        except Exception as exc:  # noqa: BLE001
            return ParseOutcome(status="failed", error=f"{type(exc).__name__}: {exc}", **base)

        if not text.strip():
            return ParseOutcome(
                status="failed",
                error="No text could be extracted. The document may be a scan.",
                **base,
            )

        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        sections = _split_sections(lines)
        first, last = _guess_name(lines)

        phones: list[str] = []
        for candidate in PHONE.findall(text):
            digits = re.sub(r"\D", "", candidate)
            if 9 <= len(digits) <= 15:
                phones.append(candidate.strip())

        skills: list[str] = []
        for line in sections.get("skills", []):
            for part in _SEPARATORS.split(line):
                cleaned = part.strip(" -•\t")
                if 1 < len(cleaned) <= 40:
                    skills.append(cleaned)

        education = _education(sections.get("education", []))
        work = _work(sections.get("experience", []))

        resume = ParsedResume(
            first_name=first,
            last_name=last,
            emails=list(dict.fromkeys(EMAIL.findall(text))),
            phones=list(dict.fromkeys(phones))[:3],
            links=_links(text),
            education=education[:6],
            work_experience=work[:12],
            current_title=next((j.title for j in work if j.is_current), None),
            current_company=next((j.company for j in work if j.is_current), None),
            skills=list(dict.fromkeys(skills))[:60],
        )

        return ParseOutcome(
            resume=resume,
            # Never "succeeded": its work history and education are a first
            # reading of common layouts, for someone to check.
            status="partial",
            raw=resume.model_dump(mode="json"),
            latency_ms=int((time.monotonic() - started) * 1000),
            **base,
        )
