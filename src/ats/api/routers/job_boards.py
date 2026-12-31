"""Job board feeds: Indeed and LinkedIn read the careers site's jobs (0082).

An administrator switches each board's feed on under Integrations → Job boards
and gives the address the board asks for, plus LinkedIn's company page id. The
feed is then an address the board's crawler reads every few hours, listing
every job live on the careers site. A job missing something the board requires
is left out, and the setup page says which and why.

Every job address in a feed carries utm_source=<board>, so an applicant who
came from the board is counted against it (see ats.core.attribution).
"""

from __future__ import annotations

from typing import Annotated, Any

import psycopg
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field, field_validator

from ats.api.deps import Tx, require_role
from ats.api.routers.careers import _organization, _published, page_head
from ats.core.auth import SessionContext
from ats.core.email_config import site_address
from ats.core.job_feeds import (
    BOARDS,
    Board,
    Feed,
    feed_jobs,
    indeed_feed,
    linkedin_feed,
    naukri_feed,
)
from ats.db import Conn, public_tx

Admin = Annotated[SessionContext, Depends(require_role("owner", "admin"))]
router = APIRouter(prefix="/integrations/job-boards", tags=["integrations"])
feeds = APIRouter(prefix="/careers", tags=["careers"])

_EMAIL = r"^[^\s@]+@[^\s@]+\.[^\s@]+$"


class SkippedJob(BaseModel):
    job_id: str
    title: str
    reason: str


class BoardFeed(BaseModel):
    board: Board
    enabled: bool
    contact_email: str | None
    linkedin_company_id: str | None
    # Where the board reads the feed. Shown whether or not it is on, so it
    # can be handed over before switching on.
    feed_url: str
    included: int
    skipped: list[SkippedJob]
    # What stops the board accepting the feed as it stands, or None.
    problem: str | None


class JobBoards(BaseModel):
    boards: list[BoardFeed]


class FeedChange(BaseModel):
    enabled: bool
    contact_email: str | None = Field(default=None, max_length=320, pattern=_EMAIL)
    linkedin_company_id: str | None = Field(default=None, max_length=20)

    @field_validator("linkedin_company_id")
    @classmethod
    def digits(cls, value: str | None) -> str | None:
        value = (value or "").strip() or None
        if value is not None and not value.isdigit():
            raise ValueError(
                "A LinkedIn company id is the number in your LinkedIn Page's admin address."
            )
        return value


def _base(domain: str | None, fallback: str = "") -> str:
    """Where job pages are reached: the proven custom domain, else the site address."""
    if domain:
        return f"https://{domain}"
    return site_address() or fallback.rstrip("/")


async def _domain(conn: Conn, org_id: Any) -> str | None:
    row = await (
        await conn.execute(
            "select custom_domain::text as domain from careers_site"
            " where org_id = %s and custom_domain is not null and domain_verified_at is not null",
            (org_id,),
        )
    ).fetchone()
    return row["domain"] if row else None


def _build(
    board: Board, rows: list[Any], *, base: str, slug: str, company: str, settings: dict[str, Any]
) -> Feed:
    jobs = feed_jobs(rows)
    email = settings.get("contact_email") or ""
    if board == "indeed":
        return indeed_feed(jobs, base=base, slug=slug, company=company, contact_email=email)
    if board == "naukri":
        return naukri_feed(jobs, base=base, slug=slug, company=company, contact_email=email)
    return linkedin_feed(
        jobs,
        base=base,
        slug=slug,
        company=company,
        company_id=settings.get("linkedin_company_id") or "",
        poster_email=email,
    )


async def _boards(conn: Conn) -> JobBoards:
    org = await (
        await conn.execute(
            "select id, name, slug::text as slug from organization where id = current_org_id()", ()
        )
    ).fetchone()
    assert org is not None
    saved = {
        row["board"]: dict(row)
        for row in await (
            await conn.execute(
                "select board, is_enabled, contact_email::text as contact_email,"
                " linkedin_company_id from job_board_feed",
                (),
            )
        ).fetchall()
    }
    rows = list(await _published(conn, org["id"]))
    base = _base(await _domain(conn, org["id"]))
    boards: list[BoardFeed] = []
    for board in BOARDS:
        setting = saved.get(board, {})
        problem = None
        if not base:
            problem = (
                "openATS does not know its own address yet, so the feed cannot link to each job. "
                "Set the site address under Integrations → Email."
            )
        elif board == "linkedin" and not base.startswith("https://"):
            problem = "LinkedIn accepts only https job addresses."
        feed = _build(
            board, rows, base=base or "", slug=org["slug"], company=org["name"], settings=setting
        )
        boards.append(
            BoardFeed(
                board=board,
                enabled=bool(setting.get("is_enabled")),
                contact_email=setting.get("contact_email"),
                linkedin_company_id=setting.get("linkedin_company_id"),
                feed_url=f"{base or ''}/api/careers/{org['slug']}/feeds/{board}.xml",
                included=feed.included,
                skipped=[SkippedJob(**vars(s)) for s in feed.skipped],
                problem=problem,
            )
        )
    return JobBoards(boards=boards)


@router.get("", response_model=JobBoards)
async def job_boards(conn: Tx, caller: Admin) -> JobBoards:
    return await _boards(conn)


@router.put("/{board}", response_model=JobBoards)
async def change_feed(board: Board, body: FeedChange, conn: Tx, caller: Admin) -> JobBoards:
    if body.enabled and not body.contact_email:
        raise HTTPException(
            422,
            "Give the email address the board should contact about these jobs."
            if board in ("indeed", "naukri")
            else "Give the email address of whoever posts these jobs; LinkedIn checks it.",
        )
    if board == "linkedin" and body.enabled and not body.linkedin_company_id:
        raise HTTPException(422, "Give your LinkedIn Page's company id.")
    try:
        await conn.execute(
            """
            insert into job_board_feed (org_id, board, is_enabled, contact_email,
                                        linkedin_company_id, updated_by)
            values (current_org_id(), %(board)s, %(enabled)s, %(email)s, %(company)s,
                    current_user_id())
            on conflict (org_id, board) do update
               set is_enabled = excluded.is_enabled,
                   contact_email = excluded.contact_email,
                   linkedin_company_id = excluded.linkedin_company_id,
                   updated_by = excluded.updated_by
            """,
            {
                "board": board,
                "enabled": body.enabled,
                "email": body.contact_email,
                "company": body.linkedin_company_id if board == "linkedin" else None,
            },
        )
    except psycopg.errors.CheckViolation:
        raise HTTPException(422, "Those settings are incomplete for this board.") from None
    return await _boards(conn)


@feeds.get("/{slug}/feeds/{board}.xml", response_class=Response, include_in_schema=False)
async def feed(slug: str, board: Board, request: Request) -> Response:
    """The feed a board's crawler reads. Not found while the feed is switched off."""
    org = await _organization(slug)
    async with public_tx(org["org_id"]) as conn:
        setting = await (
            await conn.execute(
                "select contact_email::text as contact_email, linkedin_company_id"
                " from careers_job_board_feed(%s, %s)",
                (org["org_id"], board),
            )
        ).fetchone()
        if setting is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "No such feed.")
        rows = list(await _published(conn, org["org_id"]))
    head = await page_head(slug)
    built = _build(
        board,
        rows,
        base=_base(head.domain if head else None, str(request.base_url)),
        slug=str(org["slug"]),
        company=org["name"],
        settings=dict(setting),
    )
    return Response(
        built.xml,
        media_type="application/xml",
        headers={"Cache-Control": "public, max-age=900", "X-Content-Type-Options": "nosniff"},
    )
