"""Notes on a candidate, and the colleagues a note can mention.

Split from candidates.py.
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Literal

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field, field_validator, model_validator

from ats.api.deps import Caller, Tx
from ats.api.routers.candidates import _require_view

router = APIRouter(prefix="/candidates", tags=["intake"])

# ---------------------------------------------------------------------------
# Notes
# ---------------------------------------------------------------------------


class Mentioned(BaseModel):
    user_id: uuid.UUID
    full_name: str | None


class NoteRow(BaseModel):
    id: uuid.UUID
    body_md: str
    visibility: str
    author_id: uuid.UUID
    author_name: str | None
    edited_at: dt.datetime | None
    created_at: dt.datetime
    # People the author mentioned; the body names them as "@Full Name".
    mentions: list[Mentioned] = Field(default_factory=list)


class NewNote(BaseModel):
    body_md: str = Field(min_length=1, max_length=10_000)
    # 'restricted': only the author and the people the note mentions (0076).
    visibility: Literal["team", "private", "restricted"] = "team"
    mentions: list[uuid.UUID] = Field(default_factory=list, max_length=20)

    @field_validator("body_md")
    @classmethod
    def nonblank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("A note needs some text.")
        return value.strip()

    @model_validator(mode="after")
    def mentions_fit_visibility(self) -> NewNote:
        if self.visibility == "private" and self.mentions:
            raise ValueError(
                "A note only you can see cannot mention anyone. Choose who can see it instead."
            )
        if self.visibility == "restricted" and not self.mentions:
            raise ValueError("Mention someone, or choose who else can see this note.")
        return self


class Mentionable(BaseModel):
    user_id: uuid.UUID
    full_name: str | None
    email: str
    role: str


NOTE_ROWS = """
    select n.id, n.body_md, n.visibility::text as visibility, n.author_id,
           u.full_name as author_name, n.edited_at, n.created_at,
           coalesce((select jsonb_agg(jsonb_build_object('user_id', m.user_id,
                                                         'full_name', mu.full_name)
                                      order by m.created_at, mu.full_name)
                       from note_mention m left join app_user mu on mu.id = m.user_id
                      where m.note_id = n.id), '[]'::jsonb) as mentions
      from note n
      left join app_user u on u.id = n.author_id
"""


@router.get("/{candidate_id}/notes", response_model=list[NoteRow])
async def list_notes(candidate_id: uuid.UUID, conn: Tx, caller: Caller) -> list[NoteRow]:
    await _require_view(conn, candidate_id)
    rows = await (
        await conn.execute(
            NOTE_ROWS + " where n.candidate_id = %s order by n.created_at desc",
            (candidate_id,),
        )
    ).fetchall()
    # note_visibility RLS already hides another author's private notes, and a
    # restricted note from anyone it does not mention; this is just the ordering.
    return [NoteRow(**row) for row in rows]


@router.get("/{candidate_id}/mentionable", response_model=list[Mentionable])
async def mentionable(candidate_id: uuid.UUID, conn: Tx, caller: Caller) -> list[Mentionable]:
    """Who a note on this candidate can mention: colleagues who can see them too."""
    await _require_view(conn, candidate_id)
    rows = await (
        await conn.execute(
            """
            select u.id as user_id, u.full_name, u.email::text as email, m.role::text as role
              from membership m
              join app_user u on u.id = m.user_id
             where m.is_active and u.is_active and not u.is_service and u.id <> %s
               and member_can_access_candidate(u.id, %s)
             order by u.full_name, u.email
            """,
            (caller.user_id, candidate_id),
        )
    ).fetchall()
    return [Mentionable(**row) for row in rows]


@router.post("/{candidate_id}/notes", response_model=NoteRow, status_code=status.HTTP_201_CREATED)
async def add_note(candidate_id: uuid.UUID, body: NewNote, conn: Tx, caller: Caller) -> NoteRow:
    """Viewing a candidate is enough to leave a note on them: an interviewer
    who cannot edit the profile can still record an impression.
    """
    await _require_view(conn, candidate_id)
    mentioned = [person for person in dict.fromkeys(body.mentions) if person != caller.user_id]
    if mentioned:
        # Told by email, so only someone who can already see this person.
        checked = await (
            await conn.execute(
                """
                select ids.id, u.full_name, u.email::text as email,
                       exists (select 1 from membership m
                                where m.user_id = ids.id and m.is_active)
                       and coalesce(u.is_active and not u.is_service, false)
                       and member_can_access_candidate(ids.id, %s) as allowed
                  from unnest(%s::uuid[]) as ids(id)
                  left join app_user u on u.id = ids.id
                """,
                (candidate_id, mentioned),
            )
        ).fetchall()
        refused = [
            row["full_name"] or row["email"] or "Someone" for row in checked if not row["allowed"]
        ]
        if refused:
            raise HTTPException(
                422,
                f"{', '.join(refused)} cannot see this candidate, so the note cannot mention them.",
            )
    created = await (
        await conn.execute(
            "insert into note (org_id, candidate_id, body_md, visibility, author_id)"
            " values (%s,%s,%s,%s,%s) returning id",
            (caller.org_id, candidate_id, body.body_md, body.visibility, caller.user_id),
        )
    ).fetchone()
    assert created is not None
    if mentioned:
        await conn.execute(
            "insert into note_mention (org_id, note_id, user_id) select %s, %s, unnest(%s::uuid[])",
            (caller.org_id, created["id"], mentioned),
        )
    row = await (await conn.execute(NOTE_ROWS + " where n.id = %s", (created["id"],))).fetchone()
    assert row is not None
    return NoteRow(**row)
