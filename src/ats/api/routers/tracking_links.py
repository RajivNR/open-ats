"""Tracking links: one link per place a job is shared (0082).

A recruiter makes a link for "LinkedIn post, October" or "Campus fair" and
pastes it wherever that is. Everyone who applies after following it is
counted against it and filed under its source, so the sources report can say
which post brought the hires, not only which board.

A link points at one job, or at the careers site as a whole. Whoever manages
a job makes its links; owners, administrators and recruiters make site-wide
ones. Links are retired rather than deleted, because they are already out in
the world: a retired link still works and still counts, it only leaves the
list.
"""

from __future__ import annotations

import datetime as dt
import secrets
import uuid
from typing import Annotated, Literal

import psycopg
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, field_validator, model_validator

from ats.api.deps import Caller, Tx, require_role
from ats.core.auth import SessionContext
from ats.core.email_config import site_address

router = APIRouter(prefix="/tracking-links", tags=["tracking links"])

Maker = Annotated[
    SessionContext, Depends(require_role("owner", "admin", "recruiter", "hiring_manager"))
]

# No 0/o, 1/l or i, so a code read aloud or retyped survives.
_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"


def _code() -> str:
    return "".join(secrets.choice(_ALPHABET) for _ in range(10))


def _tidy(value: str | None) -> str | None:
    value = " ".join((value or "").split())
    return value or None


class TrackingLink(BaseModel):
    id: uuid.UUID
    job_id: uuid.UUID | None
    label: str
    source_id: uuid.UUID
    source: str
    campaign: str | None
    url: str
    # Browser sessions that arrived through the link.
    visits: int
    # Applications that arrived through it which the caller can see.
    applications: int
    hires: int
    created_at: dt.datetime
    created_by: str | None
    retired_at: dt.datetime | None


class SourceChoice(BaseModel):
    id: uuid.UUID
    name: str


class TrackingLinks(BaseModel):
    links: list[TrackingLink]
    # Whether the caller may make and change links here.
    can_manage: bool
    sources: list[SourceChoice]


class NewTrackingLink(BaseModel):
    job_id: uuid.UUID | None = None
    label: str = Field(min_length=1, max_length=100)
    # An existing source, or one of the boards, whose source is made on first use.
    source_id: uuid.UUID | None = None
    board: Literal["indeed", "linkedin", "glassdoor"] | None = None
    campaign: str | None = Field(default=None, max_length=100)

    @field_validator("label", "campaign")
    @classmethod
    def tidy(cls, value: str | None) -> str | None:
        return _tidy(value)

    @model_validator(mode="after")
    def one_source(self) -> NewTrackingLink:
        if not self.label:
            raise ValueError("A link needs a name.")
        if (self.source_id is None) == (self.board is None):
            raise ValueError("Choose where the link will be shared.")
        return self


class TrackingLinkChange(BaseModel):
    label: str | None = Field(default=None, min_length=1, max_length=100)
    campaign: str | None = Field(default=None, max_length=100)
    retired: bool | None = None

    @field_validator("label", "campaign")
    @classmethod
    def tidy(cls, value: str | None) -> str | None:
        return _tidy(value)


async def _origin(conn: Tx) -> tuple[str, str]:
    row = await (
        await conn.execute(
            """
            select o.slug::text as slug,
                   (select s.custom_domain::text from careers_site s
                     where s.org_id = o.id and s.domain_verified_at is not null) as domain
              from organization o where o.id = current_org_id()
            """,
            (),
        )
    ).fetchone()
    assert row is not None
    base = f"https://{row['domain']}" if row["domain"] else site_address()
    return base, row["slug"]


def _url(base: str, slug: str, job_id: uuid.UUID | None, code: str) -> str:
    path = f"/careers/{slug}/jobs/{job_id}" if job_id else f"/careers/{slug}"
    return f"{base}{path}?src={code}"


async def _list(conn: Tx, job_id: uuid.UUID | None, retired: bool) -> TrackingLinks:
    base, slug = await _origin(conn)
    rows = await (
        await conn.execute(
            """
            select l.id, l.job_id, l.label, l.source_id, cs.name as source, l.campaign, l.code,
                   l.visits, l.created_at, l.retired_at, u.full_name as created_by,
                   count(a.id) as applications,
                   count(a.id) filter (where a.status = 'hired') as hires
              from tracking_link l
              join candidate_source cs on cs.id = l.source_id
              left join app_user u on u.id = l.created_by
              left join application_attribution att on att.tracking_link_id = l.id
              left join application a on a.id = att.application_id
             where l.job_id is not distinct from %(job)s::uuid
               and (%(retired)s or l.retired_at is null)
             group by l.id, cs.name, u.full_name
             order by l.retired_at nulls first, l.created_at desc
            """,
            {"job": job_id, "retired": retired},
        )
    ).fetchall()
    allowed = await (
        await conn.execute(
            "select case when %(job)s::uuid is null then can_manage_careers_links()"
            " else can_manage_job(%(job)s::uuid) end as allowed",
            {"job": job_id},
        )
    ).fetchone()
    sources = await (
        await conn.execute(
            "select id, name from candidate_source where is_active order by name", ()
        )
    ).fetchall()
    return TrackingLinks(
        links=[
            TrackingLink(
                **{k: v for k, v in row.items() if k != "code"},
                url=_url(base, slug, row["job_id"], row["code"]),
            )
            for row in rows
        ],
        can_manage=bool(allowed and allowed["allowed"]),
        sources=[SourceChoice(**row) for row in sources],
    )


@router.get("", response_model=TrackingLinks)
async def tracking_links(
    conn: Tx,
    caller: Caller,
    job_id: Annotated[uuid.UUID | None, Query()] = None,
    retired: bool = False,
) -> TrackingLinks:
    """A job's links, or the careers site's when no job is named."""
    if job_id is not None:
        visible = await (
            await conn.execute("select can_view_job(%s) as visible", (job_id,))
        ).fetchone()
        if not visible or not visible["visible"]:
            raise HTTPException(404, "No such job.")
    return await _list(conn, job_id, retired)


@router.post("", response_model=TrackingLinks, status_code=201)
async def make_tracking_link(body: NewTrackingLink, conn: Tx, caller: Maker) -> TrackingLinks:
    source_id = body.source_id
    if body.board is not None:
        made = await (
            await conn.execute("select job_board_source(current_org_id(), %s) as id", (body.board,))
        ).fetchone()
        assert made is not None
        source_id = made["id"]
    try:
        await conn.execute(
            """
            insert into tracking_link (org_id, job_id, code, label, source_id, campaign, created_by)
            values (current_org_id(), %s, %s, %s, %s, %s, current_user_id())
            """,
            (body.job_id, _code(), body.label, source_id, body.campaign),
        )
    except psycopg.errors.InsufficientPrivilege:
        raise HTTPException(
            403,
            "Only someone who manages this job can make links to it."
            if body.job_id
            else "Only owners, administrators and recruiters make links to the careers site.",
        ) from None
    except psycopg.errors.ForeignKeyViolation:
        raise HTTPException(422, "That job or source does not exist.") from None
    return await _list(conn, body.job_id, False)


@router.patch("/{link_id}", response_model=TrackingLinks)
async def change_tracking_link(
    link_id: uuid.UUID, body: TrackingLinkChange, conn: Tx, caller: Maker
) -> TrackingLinks:
    row = await (
        await conn.execute("select job_id from tracking_link where id = %s", (link_id,))
    ).fetchone()
    if row is None:
        raise HTTPException(404, "No such link.")
    changes = body.model_dump(exclude_unset=True)
    updated = await (
        await conn.execute(
            """
            update tracking_link
               set label = coalesce(%(label)s, label),
                   campaign = case when %(campaign_set)s then %(campaign)s else campaign end,
                   retired_at = case when %(retired)s::boolean is null then retired_at
                                     when %(retired)s then coalesce(retired_at, now())
                                     else null end
             where id = %(id)s
            returning id
            """,
            {
                "id": link_id,
                "label": changes.get("label"),
                "campaign_set": "campaign" in changes,
                "campaign": changes.get("campaign"),
                "retired": changes.get("retired"),
            },
        )
    ).fetchone()
    if updated is None:
        raise HTTPException(403, "Only someone who manages this job can change its links.")
    return await _list(conn, row["job_id"], False)
