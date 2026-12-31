"""Reading candidates out of Greenhouse, Lever, Ashby and Workable.

Each source is read a page at a time through its own API, with an API key an
administrator pastes in (sealed while the import runs, deleted when it ends).
A page comes back as `Person` records in one shape, and a cursor to the next
page, so the worker (ats.core.candidate_imports) can stop and resume anywhere.

What each API returns was taken from its public documentation; the tests stand
in for the services with the documented shapes. Only each service's own API
host is called. A CV is fetched from wherever the service says it is, which is
usually a signed storage address, and only when that address is public.

    Greenhouse  Harvest API v1, GET /v1/candidates, Basic auth with the key
    Lever       GET /v1/opportunities, Basic auth with the key; one person can
                have several opportunities, so people are keyed by contact id
    Ashby       POST /candidate.list, Basic auth with the key; CVs through
                POST /file.info
    Workable    GET https://<account>.workable.com/spi/v3/candidates, Bearer
                token; CVs from each candidate's own record
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Literal
from urllib.parse import urlsplit

import httpx

Source = Literal["greenhouse", "lever", "ashby", "workable"]
SOURCES: tuple[Source, ...] = ("greenhouse", "lever", "ashby", "workable")
SOURCE_NAMES: dict[Source, str] = {
    "greenhouse": "Greenhouse",
    "lever": "Lever",
    "ashby": "Ashby",
    "workable": "Workable",
}
PAGE_SIZE = 100
TIMEOUT_SECONDS = 30
_WORKABLE_ACCOUNT = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")


class SourceRefused(Exception):
    """The service refused the key or the account: nothing will work until it is fixed."""


class SourceUnavailable(Exception):
    """The service could not be read just now. Worth trying again later."""


@dataclass(frozen=True, slots=True)
class Person:
    external_id: str
    first_name: str | None
    last_name: str | None
    email: str | None
    phone: str | None = None
    headline: str | None = None
    current_title: str | None = None
    current_company: str | None = None
    linkedin_url: str | None = None
    tags: tuple[str, ...] = ()
    # How to get the CV, when the source has one: a ready address, or a call.
    resume_name: str | None = None
    resume_url: str | None = None
    resume_ref: str | None = None


@dataclass(frozen=True, slots=True)
class Page:
    people: list[Person]
    next_cursor: str | None


@dataclass(frozen=True, slots=True)
class Credentials:
    source: Source
    api_key: str
    account: str = ""
    extra: dict[str, str] = field(default_factory=dict)


def check_account(source: Source, account: str) -> str:
    """The Workable account name (the part before .workable.com), checked."""
    account = account.strip().lower().removesuffix(".workable.com")
    if source == "workable" and not _WORKABLE_ACCOUNT.fullmatch(account):
        raise ValueError("Give your Workable account name, the part before .workable.com.")
    return account if source == "workable" else ""


def http_client() -> httpx.AsyncClient:
    # Redirects are not followed: the API hosts are fixed, and a redirect is
    # how an allowed host could send the request somewhere else.
    return httpx.AsyncClient(timeout=TIMEOUT_SECONDS, follow_redirects=False)


def _split_name(name: str | None) -> tuple[str | None, str | None]:
    parts = (name or "").strip().split()
    if not parts:
        return None, None
    if len(parts) == 1:
        return parts[0], None
    return " ".join(parts[:-1]), parts[-1]


def _first(values: Any, key: str = "value") -> str | None:
    for item in values or []:
        value = item.get(key) if isinstance(item, dict) else item
        if value:
            return str(value).strip()
    return None


def _linkedin(urls: list[str]) -> str | None:
    for url in urls:
        if "linkedin.com/" in url.lower():
            return url.strip()
    return None


def _check(response: httpx.Response, name: str) -> Any:
    if response.status_code in (401, 403):
        raise SourceRefused(
            f"{name} refused the API key. Check it and that it can read candidates."
        )
    if response.status_code == 404:
        raise SourceRefused(f"{name} did not recognize the account. Check its name.")
    if response.status_code == 429 or response.status_code >= 500:
        raise SourceUnavailable(f"{name} asked to wait ({response.status_code}).")
    if response.status_code >= 400:
        raise SourceRefused(f"{name} refused the request ({response.status_code}).")
    try:
        return response.json()
    except ValueError as exc:
        raise SourceUnavailable(f"{name} sent something that is not JSON.") from exc


# ---------------------------------------------------------------------------
# Greenhouse
# ---------------------------------------------------------------------------

GREENHOUSE = "https://harvest.greenhouse.io/v1"


def _greenhouse_person(row: dict[str, Any]) -> Person:
    resume = next(
        (a for a in row.get("attachments") or [] if a.get("type") == "resume" and a.get("url")),
        None,
    )
    links = [str(a.get("value")) for a in (row.get("social_media_addresses") or [])]
    links += [str(a.get("value")) for a in (row.get("website_addresses") or [])]
    return Person(
        external_id=str(row["id"]),
        first_name=row.get("first_name"),
        last_name=row.get("last_name"),
        email=_first(row.get("email_addresses")),
        phone=_first(row.get("phone_numbers")),
        current_title=row.get("title"),
        current_company=row.get("company"),
        linkedin_url=_linkedin(links),
        tags=tuple(str(t) for t in row.get("tags") or [] if t),
        resume_name=resume.get("filename") if resume else None,
        resume_url=resume.get("url") if resume else None,
    )


async def _greenhouse_page(
    client: httpx.AsyncClient, creds: Credentials, cursor: str | None, size: int
) -> Page:
    page = int(cursor or "1")
    response = await client.get(
        f"{GREENHOUSE}/candidates",
        params={"per_page": size, "page": page},
        auth=(creds.api_key, ""),
    )
    rows = _check(response, "Greenhouse")
    # Greenhouse pages with a Link header; its rel="next" is the next page.
    more = 'rel="next"' in response.headers.get("link", "")
    return Page([_greenhouse_person(r) for r in rows], str(page + 1) if more else None)


# ---------------------------------------------------------------------------
# Lever
# ---------------------------------------------------------------------------

LEVER = "https://api.lever.co/v1"


def _lever_person(row: dict[str, Any]) -> Person:
    first, last = _split_name(row.get("name"))
    links = [str(link) for link in row.get("links") or []]
    return Person(
        # The contact is the person; an opportunity is one of their candidacies.
        external_id=str(row.get("contact") or row["id"]),
        first_name=first,
        last_name=last,
        email=_first(row.get("emails"), key=""),
        phone=_first(row.get("phones")),
        headline=row.get("headline"),
        linkedin_url=_linkedin(links),
        tags=tuple(str(t) for t in row.get("tags") or [] if t),
        resume_ref=str(row["id"]),
    )


async def _lever_page(
    client: httpx.AsyncClient, creds: Credentials, cursor: str | None, size: int
) -> Page:
    params: dict[str, Any] = {"limit": size}
    if cursor:
        params["offset"] = cursor
    body = _check(
        await client.get(f"{LEVER}/opportunities", params=params, auth=(creds.api_key, "")), "Lever"
    )
    people = [_lever_person(r) for r in body.get("data") or []]
    return Page(people, body.get("next") if body.get("hasNext") else None)


async def _lever_resume(
    client: httpx.AsyncClient, creds: Credentials, person: Person
) -> tuple[str, bytes] | None:
    opportunity = person.resume_ref
    listed = _check(
        await client.get(f"{LEVER}/opportunities/{opportunity}/resumes", auth=(creds.api_key, "")),
        "Lever",
    )
    resumes = listed.get("data") or []
    if not resumes:
        return None
    resume = resumes[0]
    file = resume.get("file") or {}
    name = file.get("name") or f"resume.{file.get('ext') or 'pdf'}"
    response = await client.get(
        f"{LEVER}/opportunities/{opportunity}/resumes/{resume['id']}/download",
        auth=(creds.api_key, ""),
    )
    if response.status_code != 200:
        return None
    return str(name), response.content


# ---------------------------------------------------------------------------
# Ashby
# ---------------------------------------------------------------------------

ASHBY = "https://api.ashbyhq.com"


def _ashby_person(row: dict[str, Any]) -> Person:
    first, last = _split_name(row.get("name"))
    email = (row.get("primaryEmailAddress") or {}).get("value") or _first(row.get("emailAddresses"))
    phone = (row.get("primaryPhoneNumber") or {}).get("value") or _first(row.get("phoneNumbers"))
    links = [str(link.get("url")) for link in row.get("socialLinks") or [] if link.get("url")]
    handle = row.get("resumeFileHandle") or {}
    return Person(
        external_id=str(row["id"]),
        first_name=first,
        last_name=last,
        email=email,
        phone=phone,
        current_title=row.get("position"),
        current_company=row.get("company"),
        linkedin_url=_linkedin(links),
        tags=tuple(str(t.get("title")) for t in row.get("tags") or [] if t.get("title")),
        resume_name=handle.get("name"),
        resume_ref=handle.get("handle"),
    )


async def _ashby_page(
    client: httpx.AsyncClient, creds: Credentials, cursor: str | None, size: int
) -> Page:
    payload: dict[str, Any] = {"limit": size}
    if cursor:
        payload["cursor"] = cursor
    body = _check(
        await client.post(f"{ASHBY}/candidate.list", json=payload, auth=(creds.api_key, "")),
        "Ashby",
    )
    if body.get("success") is False:
        raise SourceRefused("Ashby refused the request: " + "; ".join(body.get("errors") or []))
    people = [_ashby_person(r) for r in body.get("results") or []]
    return Page(people, body.get("nextCursor") if body.get("moreDataAvailable") else None)


async def _ashby_resume(
    client: httpx.AsyncClient, creds: Credentials, person: Person
) -> tuple[str, bytes] | None:
    info = _check(
        await client.post(
            f"{ASHBY}/file.info", json={"fileHandle": person.resume_ref}, auth=(creds.api_key, "")
        ),
        "Ashby",
    )
    url = (info.get("results") or {}).get("url")
    return await _download(client, url, person.resume_name or "resume.pdf") if url else None


# ---------------------------------------------------------------------------
# Workable
# ---------------------------------------------------------------------------


def _workable_base(creds: Credentials) -> str:
    return f"https://{creds.account}.workable.com/spi/v3"


def _workable_person(row: dict[str, Any]) -> Person:
    first = row.get("firstname")
    last = row.get("lastname")
    if not first and not last:
        first, last = _split_name(row.get("name"))
    links = [str(p.get("url")) for p in row.get("social_profiles") or [] if p.get("url")]
    return Person(
        external_id=str(row["id"]),
        first_name=first,
        last_name=last,
        email=row.get("email"),
        phone=row.get("phone"),
        headline=row.get("headline"),
        linkedin_url=_linkedin(links),
        tags=tuple(str(t) for t in row.get("tags") or [] if t),
        resume_ref=str(row["id"]),
    )


async def _workable_page(
    client: httpx.AsyncClient, creds: Credentials, cursor: str | None, size: int
) -> Page:
    # The next page is a full address Workable gives; only its own host is followed.
    url = cursor or f"{_workable_base(creds)}/candidates?limit={size}"
    if urlsplit(url).hostname != f"{creds.account}.workable.com":
        raise SourceRefused("Workable pointed to another host; the import stopped.")
    body = _check(
        await client.get(url, headers={"Authorization": f"Bearer {creds.api_key}"}), "Workable"
    )
    people = [_workable_person(r) for r in body.get("candidates") or []]
    return Page(people, (body.get("paging") or {}).get("next"))


async def _workable_resume(
    client: httpx.AsyncClient, creds: Credentials, person: Person
) -> tuple[str, bytes] | None:
    # Workable allows about ten requests in ten seconds.
    await asyncio.sleep(1)
    body = _check(
        await client.get(
            f"{_workable_base(creds)}/candidates/{person.resume_ref}",
            headers={"Authorization": f"Bearer {creds.api_key}"},
        ),
        "Workable",
    )
    url = (body.get("candidate") or body).get("resume_url")
    return await _download(client, url, "resume.pdf") if url else None


# ---------------------------------------------------------------------------


async def _download(client: httpx.AsyncClient, url: str, name: str) -> tuple[str, bytes] | None:
    """A CV from a public address the service gave, or None."""
    from ats.core.webhooks import UnsafeWebhookUrl, check_destination

    try:
        await check_destination(url)
    except UnsafeWebhookUrl:
        return None
    response = await client.get(url)
    if response.status_code != 200 or not response.content:
        return None
    path_name = urlsplit(url).path.rsplit("/", 1)[-1]
    if "." not in name and "." in path_name:
        name = path_name
    return name, response.content


PageReader = Callable[[httpx.AsyncClient, Credentials, str | None, int], Awaitable[Page]]
ResumeReader = Callable[
    [httpx.AsyncClient, Credentials, Person], Awaitable[tuple[str, bytes] | None]
]

_PAGES: dict[Source, PageReader] = {
    "greenhouse": _greenhouse_page,
    "lever": _lever_page,
    "ashby": _ashby_page,
    "workable": _workable_page,
}


async def read_page(
    client: httpx.AsyncClient, creds: Credentials, cursor: str | None, size: int = PAGE_SIZE
) -> Page:
    try:
        return await _PAGES[creds.source](client, creds, cursor, size)
    except httpx.HTTPError as exc:
        raise SourceUnavailable(
            f"{SOURCE_NAMES[creds.source]} could not be reached ({type(exc).__name__})."
        ) from exc


async def read_resume(
    client: httpx.AsyncClient, creds: Credentials, person: Person
) -> tuple[str, bytes] | None:
    """The person's CV as (file name, bytes), or None when there is none to get."""
    try:
        if creds.source == "greenhouse":
            return (
                await _download(client, person.resume_url, person.resume_name or "resume.pdf")
                if person.resume_url
                else None
            )
        if creds.source == "lever" and person.resume_ref:
            return await _lever_resume(client, creds, person)
        if creds.source == "ashby" and person.resume_ref:
            return await _ashby_resume(client, creds, person)
        if creds.source == "workable" and person.resume_ref:
            return await _workable_resume(client, creds, person)
    except (httpx.HTTPError, SourceUnavailable):
        return None
    return None
