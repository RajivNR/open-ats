"""Candidate creation shared by HTTP, CSV intake and background imports.

The caller owns the transaction and tenant principal; PostgreSQL enforces access.
This service returns an identifier and domain errors, never an HTTP response.
"""

from __future__ import annotations

import re
import uuid

from pydantic import BaseModel, Field, field_validator

from ats.db import Conn, Principal

EMAIL_PATTERN = re.compile(r"[^\s@]+@[^\s@]+\.[^\s@]+")


class InactiveCandidateSource(ValueError):
    """The selected source is unavailable to the caller."""


class DuplicateCandidateEmail(ValueError):
    """An email is already used; expose its person only if RLS allowed the lookup."""

    def __init__(self, candidate_id: uuid.UUID | None = None) -> None:
        self.candidate_id = candidate_id
        super().__init__(
            "A candidate with this email already exists."
            if candidate_id is not None
            else "This email address is already in use."
        )


class NewCandidate(BaseModel):
    first_name: str = Field(min_length=1, max_length=100)
    last_name: str = Field(min_length=1, max_length=100)
    email: str = Field(min_length=3, max_length=320)
    phone: str | None = Field(default=None, max_length=50)
    source_id: uuid.UUID | None = None
    # The rest of the person record, so a recruiter with the details in front of
    # them can enter them once. Constraints match PersonPatch: what can be
    # created here is exactly what can be edited afterwards.
    preferred_name: str | None = Field(default=None, max_length=100)
    headline: str | None = Field(default=None, max_length=300)
    current_title: str | None = Field(default=None, max_length=200)
    current_company: str | None = Field(default=None, max_length=200)
    city: str | None = Field(default=None, max_length=200)
    region: str | None = Field(default=None, max_length=200)
    country_code: str | None = Field(default=None, pattern=r"^[A-Z]{2}$")
    # The two links worth asking for by name. The rest of candidate_link is
    # managed from the profile, and the parser adds whatever the resume carries.
    linkedin_url: str | None = Field(default=None, max_length=500)
    github_url: str | None = Field(default=None, max_length=500)

    @field_validator("linkedin_url", "github_url")
    @classmethod
    def absolute_url(cls, value: str | None) -> str | None:
        """A link a browser will follow, or nothing.

        Resumes and recruiters both write "linkedin.com/in/ada", so the scheme
        is added rather than the value refused. What is refused is anything
        that is not http, because the column is rendered as a link and
        javascript: in an href is how that becomes an attack.
        """
        text = (value or "").strip()
        if not text:
            return None
        # Match the scheme rather than looking for "://": javascript:alert(1)
        # has no slashes, so a test for those prepends https:// and waves it
        # through as https://javascript:alert(1).
        scheme = re.match(r"([A-Za-z][A-Za-z0-9+.-]*):", text)
        if scheme is None:
            return f"https://{text}"
        if scheme.group(1).lower() not in {"http", "https"}:
            raise ValueError("Links must be http or https.")
        return text

    @field_validator("first_name", "last_name")
    @classmethod
    def nonblank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Required.")
        return value.strip()

    @field_validator("email")
    @classmethod
    def valid_email(cls, value: str) -> str:
        value = value.strip().lower()
        if not EMAIL_PATTERN.fullmatch(value):
            raise ValueError("A valid email address is required.")
        return value


async def require_active_source(conn: Conn, source_id: uuid.UUID | None) -> None:
    """A saved source selection may have been retired since the form opened."""
    if source_id is None:
        return
    source = await (
        await conn.execute(
            "select id from candidate_source where id=%s and org_id=current_org_id() and is_active",
            (source_id,),
        )
    ).fetchone()
    if source is None:
        raise InactiveCandidateSource("Choose an active candidate source from this organization.")


async def create_candidate(body: NewCandidate, conn: Conn, caller: Principal) -> uuid.UUID:
    """Create one person using the shared validation and duplicate rules."""
    await require_active_source(conn, body.source_id)
    # Match the lock used by imports, referrals and contact edits. The email
    # lookup alone permits concurrent submissions to each create a new person.
    await conn.execute(
        "select pg_advisory_xact_lock(hashtextextended(%s,0))",
        (str(caller.org_id) + body.email,),
    )
    existing = await (
        await conn.execute(
            "select candidate_id from candidate_email where org_id = %s and email = %s",
            (caller.org_id, body.email),
        )
    ).fetchone()
    if existing is not None:
        raise DuplicateCandidateEmail(uuid.UUID(str(existing["candidate_id"])))

    # RLS may hide the existing person's profile. Refuse the duplicate without
    # disclosing its identifier, as imports and contact edits already do.
    used = await (
        await conn.execute("select candidate_email_in_use(%s,null) as used", (body.email,))
    ).fetchone()
    if used and used["used"]:
        raise DuplicateCandidateEmail()

    # Blank is not a value a recruiter meant to enter, so it is stored as null
    # rather than as an empty string that reads as "known to be empty".
    detail = {
        field: (getattr(body, field) or "").strip() or None
        for field in (
            "preferred_name",
            "headline",
            "current_title",
            "current_company",
            "city",
            "region",
            "country_code",
        )
    }
    created = await (
        await conn.execute(
            f"""
            insert into candidate (org_id, first_name, last_name, source_id, created_by,
                                   {",".join(detail)})
            values (%s,%s,%s,%s,%s,{",".join(["%s"] * len(detail))})
            returning id
            """,
            (
                caller.org_id,
                body.first_name,
                body.last_name,
                body.source_id,
                caller.user_id,
                *detail.values(),
            ),
        )
    ).fetchone()
    assert created is not None
    candidate_id = created["id"]

    await conn.execute(
        "insert into candidate_email (org_id, candidate_id, email, is_primary)"
        " values (%s,%s,%s,true)",
        (caller.org_id, candidate_id, body.email),
    )
    if body.phone and body.phone.strip():
        await conn.execute(
            "insert into candidate_phone (org_id, candidate_id, phone, is_primary)"
            " values (%s,%s,%s,true)",
            (caller.org_id, candidate_id, body.phone.strip()),
        )
    # The resume parse that may follow inserts on conflict do nothing, so a link
    # typed here is the one that survives if the resume carries the same URL.
    for kind, url in (("linkedin", body.linkedin_url), ("github", body.github_url)):
        if url:
            await conn.execute(
                "insert into candidate_link (org_id, candidate_id, kind, url)"
                " values (%s,%s,%s,%s) on conflict (candidate_id, url) do nothing",
                (caller.org_id, candidate_id, kind, url),
            )

    return uuid.UUID(str(candidate_id))
