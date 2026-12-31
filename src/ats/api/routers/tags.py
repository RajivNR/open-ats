"""Tags the team puts on candidates (migration 0075).

A tag is a word with a colour, such as "Silver medallist" or "Relocating", put
on a person rather than on one application, so it follows them from role to
role. A tag on a candidate is read and written with the same access as the
rest of their profile, and it is read across a merged candidate's family.

The list of tags is the organization's shared vocabulary. Anyone who can tag a
candidate can add a word to it by using it; owners and administrators rename,
recolour and delete tags, because that changes them for everyone.
"""

from __future__ import annotations

import re
import uuid
from typing import Annotated, Literal

import psycopg
from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field, field_validator

from ats.api.deps import Caller, Tx, require_role
from ats.core.auth import SessionContext

router = APIRouter(prefix="/tags", tags=["tags"])
candidate_tags = APIRouter(prefix="/candidates", tags=["tags"])

Admin = Annotated[SessionContext, Depends(require_role("owner", "admin"))]
# The roles the profile lets edit a candidate. Row-level security still decides
# per candidate: a hiring manager tags only people on jobs they manage.
Tagger = Annotated[
    SessionContext, Depends(require_role("owner", "admin", "recruiter", "hiring_manager"))
]

TagColour = Literal["grey", "blue", "green", "amber", "red", "purple", "teal", "pink"]
_SPACES = re.compile(r"\s+")


def _tidy(value: str) -> str:
    value = _SPACES.sub(" ", value).strip()
    if not value:
        raise ValueError("A tag needs a name.")
    return value


class TagChip(BaseModel):
    id: uuid.UUID
    name: str
    colour: str


class TagRow(TagChip):
    # Candidates carrying it that the caller can see.
    candidates: int


class NewTag(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    # Omitted: grey for a new tag, and an existing tag keeps its own.
    colour: TagColour | None = None

    @field_validator("name")
    @classmethod
    def tidy(cls, value: str) -> str:
        return _tidy(value)


class TagChange(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=40)
    colour: TagColour | None = None

    @field_validator("name")
    @classmethod
    def tidy(cls, value: str | None) -> str | None:
        return _tidy(value) if value is not None else None


class TagMany(BaseModel):
    candidate_ids: list[uuid.UUID] = Field(min_length=1, max_length=200)


class Tagged(BaseModel):
    added: int
    already: int
    # People the caller may see but not tag, or may not see at all.
    refused: list[uuid.UUID]


TAKEN = "Another tag already has that name."

CHIPS = """
    select t.id, t.name::text as name, t.colour
      from tag t
     where t.id in (select ct.tag_id from candidate_tag ct
                     where ct.candidate_id = any(candidate_family(%s)))
     order by t.name
"""


# ---------------------------------------------------------------------------
# The organization's tags
# ---------------------------------------------------------------------------


@router.get("", response_model=list[TagRow])
async def list_tags(conn: Tx, caller: Caller) -> list[TagRow]:
    rows = await (
        await conn.execute(
            """
            select t.id, t.name::text as name, t.colour,
                   (select count(distinct canonical_candidate(ct.candidate_id))
                      from candidate_tag ct where ct.tag_id = t.id)::int as candidates
              from tag t
             order by t.name
            """
        )
    ).fetchall()
    return [TagRow(**row) for row in rows]


@router.post("", response_model=TagRow, status_code=status.HTTP_201_CREATED)
async def create_tag(body: NewTag, conn: Tx, caller: Caller, tagger: Tagger) -> TagRow:
    try:
        row = await (
            await conn.execute(
                "insert into tag (org_id, name, colour) values (%s, %s, %s)"
                " returning id, name::text as name, colour, 0 as candidates",
                (caller.org_id, body.name, body.colour or "grey"),
            )
        ).fetchone()
    except psycopg.errors.UniqueViolation:
        raise HTTPException(status.HTTP_409_CONFLICT, TAKEN) from None
    assert row is not None
    return TagRow(**row)


@router.patch("/{tag_id}", response_model=TagRow)
async def change_tag(
    tag_id: uuid.UUID, body: TagChange, conn: Tx, caller: Caller, admin: Admin
) -> TagRow:
    """Rename or recolour a tag everywhere it is used."""
    try:
        changed = await conn.execute(
            "update tag set name = coalesce(%s, name), colour = coalesce(%s, colour)"
            " where id = %s",
            (body.name, body.colour, tag_id),
        )
    except psycopg.errors.UniqueViolation:
        raise HTTPException(status.HTTP_409_CONFLICT, TAKEN) from None
    if changed.rowcount == 0:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such tag.")
    return next(tag for tag in await list_tags(conn, caller) if tag.id == tag_id)


@router.delete("/{tag_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_tag(tag_id: uuid.UUID, conn: Tx, caller: Caller, admin: Admin) -> Response:
    """Delete a tag, taking it off everyone who carries it. The people stay."""
    deleted = await conn.execute("delete from tag where id = %s", (tag_id,))
    if deleted.rowcount == 0:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such tag.")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{tag_id}/candidates", response_model=Tagged)
async def tag_many(
    tag_id: uuid.UUID, body: TagMany, conn: Tx, caller: Caller, tagger: Tagger
) -> Tagged:
    """Tag several people at once, saying who could not be tagged rather than failing."""
    if await (await conn.execute("select 1 from tag where id = %s", (tag_id,))).fetchone() is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such tag.")
    rows = await (
        await conn.execute(
            """
            select ids.id as candidate_id,
                   can_access_candidate(ids.id, true) as allowed,
                   exists (select 1 from candidate_tag ct
                            where ct.tag_id = %s
                              and ct.candidate_id = any(candidate_family(ids.id))) as already
              from (select distinct unnest(%s::uuid[]) as id) ids
            """,
            (tag_id, body.candidate_ids),
        )
    ).fetchall()
    refused = [row["candidate_id"] for row in rows if not row["allowed"]]
    already = sum(1 for row in rows if row["allowed"] and row["already"])
    wanted = [row["candidate_id"] for row in rows if row["allowed"] and not row["already"]]
    added = 0
    if wanted:
        # Two ids of one merged person tag them once.
        inserted = await conn.execute(
            "insert into candidate_tag (org_id, candidate_id, tag_id, tagged_by)"
            " select distinct %s, canonical_candidate(id), %s, %s from unnest(%s::uuid[]) as id"
            " on conflict do nothing",
            (caller.org_id, tag_id, caller.user_id, wanted),
        )
        added = inserted.rowcount
    return Tagged(added=added, already=already, refused=refused)


# ---------------------------------------------------------------------------
# One candidate's tags
# ---------------------------------------------------------------------------


async def _may(conn: Tx, candidate_id: uuid.UUID, write: bool) -> None:
    row = await (
        await conn.execute(
            "select exists (select 1 from candidate where id = %s) as known,"
            " can_access_candidate(%s, %s) as allowed",
            (candidate_id, candidate_id, write),
        )
    ).fetchone()
    if not row or not row["known"]:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such candidate.")
    if not row["allowed"]:
        refusal = "You cannot change this candidate's tags." if write else "You cannot view them."
        raise HTTPException(status.HTTP_403_FORBIDDEN, refusal)


async def _tag_named(conn: Tx, org_id: uuid.UUID, body: NewTag) -> dict[str, uuid.UUID]:
    """The tag with this name, made if there is none.

    Found, then inserted, rather than one upsert: an upsert that finds the name
    taken becomes an update, and only administrators may update a tag.
    """
    for _ in range(2):
        found = await (
            await conn.execute("select id from tag where name = %s::citext", (body.name,))
        ).fetchone()
        if found is not None:
            return {"id": found["id"]}
        made = await (
            await conn.execute(
                "insert into tag (org_id, name, colour) values (%s, %s, %s)"
                " on conflict do nothing returning id",
                (org_id, body.name, body.colour or "grey"),
            )
        ).fetchone()
        if made is not None:
            return {"id": made["id"]}
        # Someone else made it in the moment between; it is there to find now.
    raise HTTPException(status.HTTP_409_CONFLICT, "That tag changed while it was being added.")


async def _chips(conn: Tx, candidate_id: uuid.UUID) -> list[TagChip]:
    rows = await (await conn.execute(CHIPS, (candidate_id,))).fetchall()
    return [TagChip(**row) for row in rows]


@candidate_tags.get("/{candidate_id}/tags", response_model=list[TagChip])
async def candidate_tag_list(candidate_id: uuid.UUID, conn: Tx, caller: Caller) -> list[TagChip]:
    await _may(conn, candidate_id, write=False)
    return await _chips(conn, candidate_id)


@candidate_tags.post(
    "/{candidate_id}/tags", response_model=list[TagChip], status_code=status.HTTP_201_CREATED
)
async def add_candidate_tag(
    candidate_id: uuid.UUID, body: NewTag, conn: Tx, caller: Caller, tagger: Tagger
) -> list[TagChip]:
    """Put a tag on a candidate by name, adding the name to the list if it is new."""
    await _may(conn, candidate_id, write=True)
    tag = await _tag_named(conn, caller.org_id, body)
    await conn.execute(
        "insert into candidate_tag (org_id, candidate_id, tag_id, tagged_by)"
        " select %s, canonical_candidate(%s), %s, %s"
        "  where not exists (select 1 from candidate_tag ct where ct.tag_id = %s"
        "                       and ct.candidate_id = any(candidate_family(%s)))",
        (caller.org_id, candidate_id, tag["id"], caller.user_id, tag["id"], candidate_id),
    )
    return await _chips(conn, candidate_id)


@candidate_tags.delete("/{candidate_id}/tags/{tag_id}", response_model=list[TagChip])
async def remove_candidate_tag(
    candidate_id: uuid.UUID, tag_id: uuid.UUID, conn: Tx, caller: Caller, tagger: Tagger
) -> list[TagChip]:
    await _may(conn, candidate_id, write=True)
    removed = await conn.execute(
        "delete from candidate_tag where tag_id = %s and candidate_id = any(candidate_family(%s))",
        (tag_id, candidate_id),
    )
    if removed.rowcount == 0:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "The candidate does not have that tag.")
    return await _chips(conn, candidate_id)
