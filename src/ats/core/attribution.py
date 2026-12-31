"""Where an applicant came from, as the careers page saw them arrive (0082).

The page notes what it was given on arrival: a tracking link's code, the
campaign tags in the address (utm_source and friends) and the host of the page
that linked to it. This module decides whether those point at a job board the
system knows. The database does the rest: a tracking link outranks everything,
and nothing a visitor sends can add a source to the organization's list.

Board recognition is deliberately narrow. A tag or host either names a board
plainly or the application keeps the careers site as its source, with the raw
tags kept beside it for the campaign report. A guess that files LinkedIn
traffic under Indeed would be worse than no answer.
"""

from __future__ import annotations

from pydantic import BaseModel, Field

# utm_source values boards and feeds use, lower-cased. Google adds
# google_jobs_apply itself to the apply links in Google for Jobs.
_BOARD_TAGS = {
    "indeed": "indeed",
    "indeed.com": "indeed",
    "linkedin": "linkedin",
    "linkedin.com": "linkedin",
    "glassdoor": "glassdoor",
    "glassdoor.com": "glassdoor",
    "google_jobs_apply": "google_jobs",
    "google_jobs": "google_jobs",
    "naukri": "naukri",
    "naukri.com": "naukri",
    "foundit": "foundit",
    "foundit.in": "foundit",
}


class Arrival(BaseModel):
    """What the careers page saw when the visitor arrived."""

    link: str | None = Field(default=None, pattern=r"^[A-Za-z0-9]{8,16}$")
    utm_source: str | None = Field(default=None, max_length=100)
    utm_medium: str | None = Field(default=None, max_length=100)
    utm_campaign: str | None = Field(default=None, max_length=100)
    utm_content: str | None = Field(default=None, max_length=100)
    utm_term: str | None = Field(default=None, max_length=100)
    # A host name only; the page never sends the full referring address.
    referrer_host: str | None = Field(
        default=None, max_length=253, pattern=r"^[A-Za-z0-9.-]{1,253}$"
    )


def _brand_domain(labels: list[str], brand: str) -> bool:
    """Whether the host is <brand> under a country or generic suffix.

    indeed.com, uk.indeed.com and www.indeed.co.in are Indeed;
    indeed.example.test is not.
    """
    if brand not in labels:
        return False
    suffix = labels[len(labels) - labels[::-1].index(brand) :]
    return 1 <= len(suffix) <= 2 and all(1 <= len(part) <= 4 for part in suffix)


def _host_board(host: str) -> str | None:
    labels = host.lower().rstrip(".").split(".")
    if _brand_domain(labels, "indeed"):
        return "indeed"
    if labels[-2:] == ["linkedin", "com"] or labels == ["lnkd", "in"]:
        return "linkedin"
    if _brand_domain(labels, "glassdoor"):
        return "glassdoor"
    if _brand_domain(labels, "naukri"):
        return "naukri"
    # foundit was Monster India; both addresses still send people.
    if _brand_domain(labels, "foundit") or labels[-2:] == ["monsterindia", "com"]:
        return "foundit"
    return None


def board_for(arrival: Arrival) -> str | None:
    """The known board an arrival points to, or None.

    The campaign tag wins over the referring host: a LinkedIn post linking to
    a job is tagged by whoever wrote it, while the host only says which site
    the click left from.
    """
    tag = (arrival.utm_source or "").strip().lower()
    if tag in _BOARD_TAGS:
        return _BOARD_TAGS[tag]
    if tag:
        return None
    return _host_board(arrival.referrer_host) if arrival.referrer_host else None


def tidy(value: str | None) -> str | None:
    value = (value or "").strip()
    return value or None


def source_of(arrival: Arrival | None) -> str:
    """Where a visitor came from, as careers site analytics counts it (0096).

    A tracking link, else a known board, else the campaign source tag, else the
    site that linked here, else "direct". Lower-cased so one source is one row.
    """
    if arrival is None:
        return "direct"
    if arrival.link:
        return f"link:{arrival.link.lower()}"
    board = board_for(arrival)
    if board:
        return board
    tag = tidy(arrival.utm_source)
    if tag:
        return tag.lower()[:100]
    host = tidy(arrival.referrer_host)
    if host:
        host = host.lower()
        return host[4:] if host.startswith("www.") else host
    return "direct"
