"""Google for Jobs markup for a careers posting.

Search engines read a job from schema.org JobPosting data in JSON-LD. Google's
rules are at
https://developers.google.com/search/docs/appearance/structured-data/job-posting
and the ones that shape this module are:

- A posting must say where the work is: an address with a country, or, for a
  fully remote role, the countries a hire may live in. Hybrid is not remote.
- The description is HTML and must match what the page shows.
- The title is the job title alone, with no reference, pay or place in it.

When a required fact is missing this returns nothing rather than a posting
Google will reject, or one that guesses a country nobody entered.
"""

from __future__ import annotations

import datetime as dt
import html
import re
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

EMPLOYMENT_TYPES = {
    "full_time": "FULL_TIME",
    "part_time": "PART_TIME",
    "contract": "CONTRACTOR",
    "temporary": "TEMPORARY",
    "internship": "INTERN",
    # Google has no apprenticeship type.
    "apprenticeship": "OTHER",
}

PAY_UNITS = {"hour": "HOUR", "day": "DAY", "week": "WEEK", "month": "MONTH", "year": "YEAR"}


@dataclass(frozen=True)
class Place:
    city: str | None
    region: str | None
    country_code: str | None


_HEADING = re.compile(r"^(#{1,3})\s+(.*)$")
_BULLET = re.compile(r"^[-*•]\s+(.*)$")
_NUMBER = re.compile(r"^\d{1,3}[.)]\s+(.*)$")
# Underscores are left alone, as on the page: see web/src/formatting.tsx.
_INLINE = re.compile(r"\*\*(.+?)\*\*|\*(.+?)\*|\[([^\]]+)\]\(([^)\s]+)\)")
_SAFE_LINK = re.compile(r"^(https?://|mailto:)\S+$", re.IGNORECASE)


def _inline(text: str) -> str:
    """Bold, italic and links within a line, with everything else escaped."""
    out: list[str] = []
    last = 0
    for match in _INLINE.finditer(text):
        out.append(html.escape(text[last : match.start()]))
        bold, italic, label, url = match.groups()
        if bold is not None:
            out.append(f"<strong>{_inline(bold)}</strong>")
        elif italic is not None:
            out.append(f"<em>{_inline(italic)}</em>")
        elif _SAFE_LINK.match(url):
            out.append(f'<a href="{html.escape(url, quote=True)}">{html.escape(label)}</a>')
        else:
            out.append(html.escape(match.group(0)))
        last = match.end()
    out.append(html.escape(text[last:]))
    return "".join(out)


def description_html(body_md: str) -> str:
    """The posting body as the careers page lays it out (web/src/formatting.tsx).

    Headings (#, ##, ###), paragraphs split by blank lines, bullet and numbered
    lists, bold, italic and web links. Everything else is escaped, because the
    body is recruiter-written text and this ends up in a page served to the
    public. The two must agree: Google requires the description to match the
    page.
    """
    blocks: list[str] = []
    paragraph: list[str] = []
    list_kind: str | None = None
    items: list[str] = []

    def flush() -> None:
        nonlocal paragraph, list_kind, items
        if paragraph:
            blocks.append("<p>" + "<br>".join(_inline(line) for line in paragraph) + "</p>")
        if list_kind:
            tag = "ul" if list_kind == "bullets" else "ol"
            listed = "".join(f"<li>{_inline(item)}</li>" for item in items)
            blocks.append(f"<{tag}>{listed}</{tag}>")
        paragraph, list_kind, items = [], None, []

    for raw in body_md.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = raw.strip()
        if not line:
            flush()
            continue
        heading = _HEADING.match(line)
        bullet = _BULLET.match(line)
        number = _NUMBER.match(line)
        if heading:
            flush()
            # The page's title is the h1, so posting headings start at h2.
            level = len(heading.group(1)) + 1
            blocks.append(f"<h{level}>{_inline(heading.group(2))}</h{level}>")
        elif bullet or number:
            kind = "bullets" if bullet else "numbers"
            if paragraph or (list_kind and list_kind != kind):
                flush()
            list_kind = kind
            items.append((bullet or number).group(1))  # type: ignore[union-attr]
        else:
            if list_kind:
                flush()
            paragraph.append(line)
    flush()
    return "".join(blocks)


def _number(value: float | Decimal) -> int | float:
    number = float(value)
    return int(number) if number.is_integer() else number


def _base_salary(
    minimum: float | Decimal | None,
    maximum: float | Decimal | None,
    currency: str | None,
    interval: str | None,
) -> dict[str, Any] | None:
    if not currency or interval not in PAY_UNITS or (minimum is None and maximum is None):
        return None
    amount: dict[str, Any] = {"@type": "QuantitativeValue", "unitText": PAY_UNITS[interval]}
    if minimum is not None and maximum is not None and minimum != maximum:
        amount["minValue"] = _number(minimum)
        amount["maxValue"] = _number(maximum)
    else:
        single = minimum if minimum is not None else maximum
        assert single is not None
        amount["value"] = _number(single)
    return {"@type": "MonetaryAmount", "currency": currency.strip().upper(), "value": amount}


def job_posting(
    *,
    title: str,
    body_md: str,
    published_at: dt.datetime | None,
    organization: str,
    reference: str,
    employment_type: str,
    is_remote: bool,
    places: list[Place],
    salary_min: float | Decimal | None = None,
    salary_max: float | Decimal | None = None,
    salary_currency: str | None = None,
    salary_interval: str | None = None,
) -> dict[str, Any] | None:
    """A JobPosting for one published job, or None if Google would refuse it."""
    if published_at is None or not body_md.strip():
        return None

    countries = sorted({p.country_code.strip().upper() for p in places if p.country_code})
    if not countries:
        return None

    posting: dict[str, Any] = {
        "@context": "https://schema.org/",
        "@type": "JobPosting",
        "title": title.strip(),
        "description": description_html(body_md),
        "datePosted": published_at.isoformat(),
        "hiringOrganization": {"@type": "Organization", "name": organization},
        "identifier": {"@type": "PropertyValue", "name": organization, "value": reference},
        # The application form is on the posting's own page, with no account.
        "directApply": True,
    }

    if employment_type in EMPLOYMENT_TYPES:
        posting["employmentType"] = EMPLOYMENT_TYPES[employment_type]

    if is_remote:
        # A remote job's places are where its hires may live, not an office.
        posting["jobLocationType"] = "TELECOMMUTE"
        posting["applicantLocationRequirements"] = [
            {"@type": "Country", "name": code} for code in countries
        ]
    else:
        posting["jobLocation"] = [
            {
                "@type": "Place",
                "address": {
                    "@type": "PostalAddress",
                    **({"addressLocality": p.city} if p.city else {}),
                    **({"addressRegion": p.region} if p.region else {}),
                    "addressCountry": p.country_code.strip().upper(),
                },
            }
            for p in places
            if p.country_code
        ]

    salary = _base_salary(salary_min, salary_max, salary_currency, salary_interval)
    if salary:
        posting["baseSalary"] = salary

    return posting
