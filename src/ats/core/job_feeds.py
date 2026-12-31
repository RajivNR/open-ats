"""XML job feeds for Indeed and LinkedIn (0082).

Each board crawls one address per organization and reads every live job from
it; a job that leaves the feed comes down from the board. The rules that shape
this module:

Indeed (https://docs.indeed.com/job-sync-xml/xml-feed): every job needs a
title, date, reference number, requisition id, URL, company, city, state,
country, contact email and an HTML description. One <job> per place, so a
role in two cities is two entries sharing a requisition id. Since 31 March
2026 Indeed gives free listings to feeds only from systems without their own
Indeed integration, which is this one.

LinkedIn Limited Listings
(https://learn.microsoft.com/en-us/linkedin/talent/job-postings/xml-feeds-development-guide):
the employer's numeric LinkedIn Page id and a poster email on every job, an
https apply address, a description of at least 100 characters using only
<b> <strong> <u> <i> <em> <br> <p> <ul> <li>, and up to seven alternate
locations. LinkedIn reads a feed only from an ATS it has approved as a
partner, so this is ready for that approval rather than a way around it.

Both take text in CDATA with literal HTML, not entities. A job missing
something a board requires is left out with a reason the administrator sees,
rather than sent in a form the board rejects.
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field
from decimal import Decimal
from email.utils import format_datetime
from typing import Any, Literal
from urllib.parse import urlencode

from ats.core.job_posting import description_html

Board = Literal["indeed", "linkedin", "naukri"]
BOARDS: tuple[Board, ...] = ("indeed", "linkedin", "naukri")
NAUKRI_JOB_TYPES = {
    "full_time": "Full Time",
    "part_time": "Part Time",
    "contract": "Contractual",
    "temporary": "Temporary",
    "internship": "Internship",
    "apprenticeship": "Internship",
}

INDEED_JOB_TYPES = {
    "full_time": "fulltime",
    "part_time": "parttime",
    "contract": "contract",
    "temporary": "temporary",
    "internship": "internship",
}
LINKEDIN_JOB_TYPES = {
    "full_time": "FULL_TIME",
    "part_time": "PART_TIME",
    "contract": "CONTRACT",
    "temporary": "CONTRACT",
    "internship": "INTERNSHIP",
}
LINKEDIN_PERIODS = {
    "hour": "HOURLY",
    "day": "DAILY",
    "week": "WEEKLY",
    "month": "MONTHLY",
    "year": "YEARLY",
}
LINKEDIN_MIN_DESCRIPTION = 100
LINKEDIN_MAX_LOCATIONS = 7

_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f￾￿]")
_TAG = re.compile(r"<[^>]+>")


@dataclass(frozen=True)
class FeedPlace:
    city: str | None
    region: str | None
    country_code: str | None


@dataclass(frozen=True)
class FeedJob:
    job_id: str
    title: str
    reference: str
    employment_type: str
    is_remote: bool
    body_md: str
    published_at: dt.datetime | None
    places: list[FeedPlace]
    salary_min: float | Decimal | None = None
    salary_max: float | Decimal | None = None
    salary_currency: str | None = None
    salary_interval: str | None = None
    experience_min_years: int | None = None
    experience_max_years: int | None = None


@dataclass(frozen=True)
class Skipped:
    job_id: str
    title: str
    reason: str


@dataclass
class Feed:
    xml: str
    included: int
    skipped: list[Skipped] = field(default_factory=list)


def job_url(base: str, slug: str, job_id: str, board: Board) -> str:
    """The job's careers page, tagged so an applicant from the board is counted."""
    query = urlencode({"utm_source": board, "utm_medium": "job_board"})
    return f"{base.rstrip('/')}/careers/{slug}/jobs/{job_id}?{query}"


def _cdata(value: object) -> str:
    text = _CONTROL.sub("", str(value))
    # "]]>" would end the section early; split it across two.
    return "<![CDATA[" + text.replace("]]>", "]]]]><![CDATA[>") + "]]>"


def _element(name: str, value: object | None) -> str:
    return "" if value is None or value == "" else f"<{name}>{_cdata(value)}</{name}>"


def _amount(value: float | Decimal) -> str:
    number = float(value)
    return str(int(number)) if number.is_integer() else f"{number:.2f}"


def _countries(job: FeedJob) -> list[FeedPlace]:
    return [p for p in job.places if p.country_code and p.country_code.strip()]


def _indeed_salary(job: FeedJob) -> str | None:
    low, high = job.salary_min, job.salary_max
    if not job.salary_currency or not job.salary_interval or (low is None and high is None):
        return None
    if low is not None and high is not None and low != high:
        amount = f"{_amount(low)} - {_amount(high)}"
    else:
        single = low if low is not None else high
        assert single is not None
        amount = _amount(single)
    return f"{job.salary_currency.strip().upper()} {amount} per {job.salary_interval}"


def indeed_feed(
    jobs: list[FeedJob], *, base: str, slug: str, company: str, contact_email: str
) -> Feed:
    entries: list[str] = []
    skipped: list[Skipped] = []
    for job in jobs:
        places = _countries(job)
        if job.published_at is None:
            skipped.append(Skipped(job.job_id, job.title, "It has no publication date."))
            continue
        if not places:
            skipped.append(Skipped(job.job_id, job.title, "It has no place with a country."))
            continue
        if not job.is_remote:
            places = [p for p in places if p.city and p.city.strip()]
            if not places:
                skipped.append(
                    Skipped(
                        job.job_id, job.title, "It has no place with a city, which Indeed needs."
                    )
                )
                continue
        description = description_html(job.body_md)
        url = job_url(base, slug, job.job_id, "indeed")
        published = job.published_at.astimezone(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        for index, place in enumerate(places):
            entries.append(
                "<job>"
                + _element("title", job.title.strip())
                + _element("date", published)
                + _element(
                    "referencenumber",
                    job.job_id if len(places) == 1 else f"{job.job_id}-{index + 1}",
                )
                + _element("requisitionid", job.reference)
                + _element("url", url)
                + _element("company", company)
                + _element("sourcename", company)
                + f"<city>{_cdata('' if job.is_remote else (place.city or '').strip())}</city>"
                + f"<state>{_cdata((place.region or '').strip())}</state>"
                + _element("country", (place.country_code or "").strip().upper())
                + _element("email", contact_email)
                + _element("description", description)
                + _element("salary", _indeed_salary(job))
                + _element("jobtype", INDEED_JOB_TYPES.get(job.employment_type))
                + _element("remotetype", "Fully remote" if job.is_remote else None)
                + "</job>"
            )
    xml = (
        '<?xml version="1.0" encoding="utf-8"?>\n<source>'
        + _element("publisher", company)
        + _element("publisherurl", f"{base.rstrip('/')}/careers/{slug}")
        + "".join(entries)
        + "</source>\n"
    )
    return Feed(xml=xml, included=len(entries), skipped=skipped)


def linkedin_description(body_md: str) -> str:
    """The posting in the handful of tags LinkedIn keeps.

    Headings become bold paragraphs, numbered lists become bullets, and a link
    keeps its address in brackets, since LinkedIn would drop <a> and lose it.
    """
    out = description_html(body_md)
    out = re.sub(r"<h[2-4]>(.*?)</h[2-4]>", r"<p><strong>\1</strong></p>", out)
    out = out.replace("<ol>", "<ul>").replace("</ol>", "</ul>")
    return re.sub(r'<a href="([^"]*)">(.*?)</a>', r"\2 (\1)", out)


def _visible_length(html_text: str) -> int:
    return len(_TAG.sub("", html_text).strip())


def _linkedin_place(place: FeedPlace, remote: bool) -> str:
    country = (place.country_code or "").strip().upper()
    # A remote job's places are where its hires may live, so the country alone.
    if remote:
        return country
    parts = [p.strip() for p in (place.city, place.region) if p and p.strip()]
    return ", ".join([*parts, country])


def linkedin_feed(
    jobs: list[FeedJob],
    *,
    base: str,
    slug: str,
    company: str,
    company_id: str,
    poster_email: str,
    built_at: dt.datetime | None = None,
) -> Feed:
    entries: list[str] = []
    skipped: list[Skipped] = []
    for job in jobs:
        places = _countries(job)
        if job.published_at is None:
            skipped.append(Skipped(job.job_id, job.title, "It has no publication date."))
            continue
        if not places:
            skipped.append(Skipped(job.job_id, job.title, "It has no place with a country."))
            continue
        if not job.is_remote:
            places = [p for p in places if p.city and p.city.strip()]
            if not places:
                skipped.append(
                    Skipped(
                        job.job_id, job.title, "It has no place with a city, which LinkedIn needs."
                    )
                )
                continue
        description = linkedin_description(job.body_md)
        if _visible_length(description) < LINKEDIN_MIN_DESCRIPTION:
            skipped.append(
                Skipped(
                    job.job_id,
                    job.title,
                    f"Its posting is under {LINKEDIN_MIN_DESCRIPTION} characters, "
                    "which LinkedIn refuses.",
                )
            )
            continue
        first = places[0]
        salary = ""
        if (
            job.salary_currency
            and job.salary_interval in LINKEDIN_PERIODS
            and (job.salary_min is not None or job.salary_max is not None)
        ):
            low = job.salary_min if job.salary_min is not None else job.salary_max
            high = job.salary_max if job.salary_max is not None else job.salary_min
            assert low is not None and high is not None
            currency = job.salary_currency.strip().upper()
            salary = (
                "<salaries><salary>"
                + f"<highEnd>{_element('amount', _amount(high))}"
                + f"{_element('currencyCode', currency)}</highEnd>"
                + f"<lowEnd>{_element('amount', _amount(low))}"
                + f"{_element('currencyCode', currency)}</lowEnd>"
                + _element("period", LINKEDIN_PERIODS[job.salary_interval or ""])
                + _element("type", "BASE_SALARY")
                + "</salary></salaries>"
            )
        alternates = ""
        if len(places) > 1:
            alternates = (
                "<alternateLocations>"
                + "".join(
                    _element("alternateLocation", _linkedin_place(p, job.is_remote))
                    for p in places[:LINKEDIN_MAX_LOCATIONS]
                )
                + "</alternateLocations>"
            )
        assert job.published_at is not None
        entries.append(
            "<job>"
            + _element("partnerJobId", job.job_id)
            + _element("company", company)
            + _element("title", job.title.strip())
            + _element("description", description)
            + _element("applyUrl", job_url(base, slug, job.job_id, "linkedin"))
            + _element("companyId", company_id)
            + _element("location", _linkedin_place(first, job.is_remote))
            + alternates
            + _element("city", None if job.is_remote else (first.city or "").strip())
            + _element("state", None if job.is_remote else (first.region or "").strip() or None)
            + _element("country", (first.country_code or "").strip().upper())
            + _element("workplaceTypes", "Remote" if job.is_remote else "On-site")
            + _element("jobtype", LINKEDIN_JOB_TYPES.get(job.employment_type))
            + salary
            + _element("listDate", job.published_at.strftime("%m/%d/%Y"))
            + _element("posterEmail", poster_email)
            + "</job>"
        )
    built = built_at or dt.datetime.now(dt.UTC)
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n<source>'
        + f"<lastBuildDate>{format_datetime(built.astimezone(dt.UTC), usegmt=True)}</lastBuildDate>"
        + _element("publisherUrl", f"{base.rstrip('/')}/careers/{slug}")
        + _element("publisher", company)
        + _element("expectedJobCount", len(entries))
        + "".join(entries)
        + "</source>\n"
    )
    return Feed(xml=xml, included=len(entries), skipped=skipped)


def feed_jobs(rows: list[Any]) -> list[FeedJob]:
    """Jobs as the careers site lists them (careers._published), for a feed."""
    return [
        FeedJob(
            job_id=str(row["job_id"]),
            title=row["title"],
            reference=row["reference"],
            employment_type=row["employment_type"],
            is_remote=row["is_remote"],
            body_md=row["body_md"] or "",
            published_at=row["published_at"],
            places=[
                FeedPlace(
                    city=p.get("city"), region=p.get("region"), country_code=p.get("country_code")
                )
                for p in row["locations"]
            ],
            salary_min=row["salary_min"],
            salary_max=row["salary_max"],
            salary_currency=row["salary_currency"],
            salary_interval=row["salary_interval"],
            experience_min_years=row.get("experience_min_years"),
            experience_max_years=row.get("experience_max_years"),
        )
        for row in rows
    ]


def _attr(value: object) -> str:
    return (
        str(value)
        .replace("&", "&amp;")
        .replace('"', "&quot;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def _yearly(job: FeedJob) -> tuple[str, str] | None:
    """Annual pay, as Naukri shows it, when the job states it per year or per month."""
    if not job.salary_currency or job.salary_interval not in ("year", "month"):
        return None
    factor = 12 if job.salary_interval == "month" else 1
    low = job.salary_min if job.salary_min is not None else job.salary_max
    high = job.salary_max if job.salary_max is not None else job.salary_min
    if low is None or high is None:
        return None
    return _amount(float(low) * factor), _amount(float(high) * factor)


def naukri_feed(
    jobs: list[FeedJob], *, base: str, slug: str, company: str, contact_email: str
) -> Feed:
    """Naukri's XML posting, in HR-XML PositionOpening terms.

    Naukri publishes no open schema: its team checks a feed in its "Test an
    XML" tool when switching on XML posting, and maps these standard elements.
    Every job needs an experience range and a place in a city, as on its form.
    """
    entries: list[str] = []
    skipped: list[Skipped] = []
    for job in jobs:
        low, high = job.experience_min_years, job.experience_max_years
        if low is None or high is None:
            skipped.append(
                Skipped(
                    job.job_id, job.title, "It has no experience range (years), which Naukri needs."
                )
            )
            continue
        places = [p for p in _countries(job) if p.city and p.city.strip()]
        if not places and not job.is_remote:
            skipped.append(
                Skipped(job.job_id, job.title, "It has no place with a city, which Naukri needs.")
            )
            continue
        url = job_url(base, slug, job.job_id, "naukri")
        location = (
            "".join(
                "<PhysicalLocation><PostalAddress>"
                + _element("CountryCode", (p.country_code or "").strip().upper())
                + _element("Region", (p.region or "").strip() or None)
                + _element("Municipality", (p.city or "").strip())
                + "</PostalAddress></PhysicalLocation>"
                for p in places
            )
            or "<PhysicalLocation><Name>Remote</Name></PhysicalLocation>"
        )
        pay = _yearly(job)
        remuneration = ""
        if pay and job.salary_currency:
            remuneration = (
                '<RemunerationPackage><BasePay'
                f' currencyCode="{_attr(job.salary_currency.upper())}">'
                f"<BasePayAmountMin>{pay[0]}</BasePayAmountMin>"
                f"<BasePayAmountMax>{pay[1]}</BasePayAmountMax>"
                "</BasePay></RemunerationPackage>"
            )
        published = (job.published_at or dt.datetime.now(dt.UTC)).astimezone(dt.UTC)
        entries.append(
            "<PositionOpening>"
            + "<PositionRecordInfo><Id><IdValue>"
            + _cdata(job.reference or job.job_id)
            + "</IdValue></Id></PositionRecordInfo>"
            + "<PositionPostings><PositionPosting><Id><IdValue>"
            + _cdata(job.job_id)
            + "</IdValue></Id>"
            + _element("Link", url)
            + _element("PostDate", published.strftime("%Y-%m-%d"))
            + "</PositionPosting></PositionPostings>"
            + "<PositionProfile>"
            + _element("PositionTitle", job.title.strip())
            + _element("OrganizationName", company)
            + "<PositionDetail>"
            + location
            + _element("PositionClassification", NAUKRI_JOB_TYPES.get(job.employment_type))
            + ("<PositionSchedule>Work from home</PositionSchedule>" if job.is_remote else "")
            + remuneration
            + '<Competency name="Experience"><CompetencyEvidence>'
            + f'<NumericValue minValue="{int(low)}" maxValue="{int(high)}">years</NumericValue>'
            + "</CompetencyEvidence></Competency>"
            + "</PositionDetail>"
            + "<FormattedPositionDescription><Name>Description</Name>"
            + _element("Value", description_html(job.body_md))
            + "</FormattedPositionDescription>"
            + "<HowToApply><ApplicationMethod>"
            + _element("InternetWebAddress", url)
            + _element("InternetEmailAddress", contact_email)
            + "</ApplicationMethod></HowToApply>"
            + "</PositionProfile>"
            + "</PositionOpening>"
        )
    xml = (
        '<?xml version="1.0" encoding="utf-8"?>\n<PositionOpenings>'
        + "".join(entries)
        + "</PositionOpenings>\n"
    )
    return Feed(xml=xml, included=len(entries), skipped=skipped)
