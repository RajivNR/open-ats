"""People who are probably the same person under two records.

Applying twice with two email addresses, being imported once and referred once,
changing jobs between applications: each leaves two records that intake's
email check cannot join. Merging them already exists (0036); this finds the
pairs worth looking at, by what two different people rarely share:

- the same phone number, compared on its last nine digits so a country code
  typed one time and not the next still matches;
- the same LinkedIn profile, compared without the scheme, "www." or a
  trailing slash;
- the same full name with the same current employer.

An administrator merges a pair or marks it as two different people, and a
pair marked so is not offered again (0093). Both are administrators' work,
as merging always was.
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel

from ats.api.deps import Caller, Tx, require_role
from ats.core.auth import SessionContext

router = APIRouter(prefix="/candidates", tags=["candidates"])
Admin = Annotated[SessionContext, Depends(require_role("owner", "admin"))]

Reason = Literal["phone", "linkedin", "name_and_employer"]
REASON_WORDS = {
    "phone": "Same phone number",
    "linkedin": "Same LinkedIn profile",
    "name_and_employer": "Same name and current employer",
}


class DuplicateSide(BaseModel):
    candidate_id: uuid.UUID
    name: str | None
    emails: list[str]
    phones: list[str]
    current_title: str | None
    current_company: str | None
    city: str | None
    applications: int
    live_applications: int
    created_at: dt.datetime


class DuplicatePair(BaseModel):
    first: DuplicateSide
    second: DuplicateSide
    reasons: list[Reason]
    # Read out, in the order given.
    reason_labels: list[str]
    # Both have a live application to the same job: merging would be refused
    # until one of them is closed.
    blocked: bool


class NotTheSame(BaseModel):
    first_id: uuid.UUID
    second_id: uuid.UUID


PAIRS = """
with live as (
  select c.id from candidate c
   where c.redacted_at is null
     and not exists (select 1 from candidate_merge m where m.loser_id = c.id)
),
phones as (
  select canonical_candidate(p.candidate_id) as cid,
         right(regexp_replace(p.phone, '[^0-9]', '', 'g'), 9) as k
    from candidate_phone p
   where length(regexp_replace(p.phone, '[^0-9]', '', 'g')) >= 7
),
links as (
  select canonical_candidate(l.candidate_id) as cid,
         lower(regexp_replace(regexp_replace(btrim(l.url), '^https?://(www\\.)?', '', 'i'),
                              '[/?#]+$', '')) as k
    from candidate_link l
   where l.kind = 'linkedin'
),
names as (
  select c.id as cid,
         lower(regexp_replace(btrim(c.first_name || ' ' || c.last_name), '\\s+', ' ', 'g'))
           || '|' || lower(btrim(c.current_company)) as k
    from candidate c
   where c.id in (select id from live)
     and nullif(btrim(c.first_name), '') is not null and nullif(btrim(c.last_name), '') is not null
     and nullif(btrim(c.current_company), '') is not null
),
matches as (
  select a.cid as first_id, b.cid as second_id, 'phone' as reason
    from phones a join phones b on a.k = b.k and a.cid < b.cid
  union
  select a.cid, b.cid, 'linkedin' from links a join links b on a.k = b.k and a.cid < b.cid
  union
  select a.cid, b.cid, 'name_and_employer' from names a join names b on a.k = b.k and a.cid < b.cid
)
select m.first_id, m.second_id,
       array_agg(m.reason order by array_position(
         array['linkedin', 'phone', 'name_and_employer'], m.reason)) as reasons
  from matches m
 where m.first_id in (select id from live) and m.second_id in (select id from live)
   and (%(candidate)s::uuid is null
        or canonical_candidate(%(candidate)s::uuid) in (m.first_id, m.second_id))
   and not exists (
     select 1 from candidate_distinct_pair d
      where d.first_id = m.first_id and d.second_id = m.second_id)
 group by m.first_id, m.second_id
 order by count(*) desc, max(m.first_id::text) desc
 limit %(limit)s
"""

SIDES = """
select c.id as candidate_id,
       nullif(btrim(concat_ws(' ', coalesce(c.preferred_name, c.first_name), c.last_name)), '')
         as name,
       coalesce((select array_agg(e.email::text order by e.is_primary desc, e.created_at)
                   from candidate_email e where e.candidate_id = any(candidate_family(c.id))),
                '{}') as emails,
       coalesce((select array_agg(p.phone order by p.is_primary desc, p.created_at)
                   from candidate_phone p where p.candidate_id = any(candidate_family(c.id))),
                '{}') as phones,
       c.current_title, c.current_company, c.city, c.created_at,
       (select count(*) from application a
         where a.candidate_id = any(candidate_family(c.id)))::int as applications,
       (select count(*) from application a
         where a.candidate_id = any(candidate_family(c.id))
           and a.status in ('active', 'on_hold'))::int as live_applications
  from candidate c where c.id = any(%s)
"""


async def _pairs(conn: Tx, candidate: uuid.UUID | None, limit: int) -> list[DuplicatePair]:
    found = await (
        await conn.execute(PAIRS, {"candidate": candidate, "limit": limit})
    ).fetchall()
    if not found:
        return []
    ids = list({row["first_id"] for row in found} | {row["second_id"] for row in found})
    sides = {row["candidate_id"]: DuplicateSide(**row)
             for row in await (await conn.execute(SIDES, (ids,))).fetchall()}
    blocked = {
        (row["first_id"], row["second_id"])
        for row in await (
            await conn.execute(
                """
                select p.first_id, p.second_id
                  from unnest(%s::uuid[], %s::uuid[]) as p(first_id, second_id)
                 where exists (
                   select 1 from application a join application b on b.job_id = a.job_id
                    where a.candidate_id = any(candidate_family(p.first_id))
                      and b.candidate_id = any(candidate_family(p.second_id))
                      and a.status in ('active', 'on_hold') and b.status in ('active', 'on_hold'))
                """,
                ([row["first_id"] for row in found], [row["second_id"] for row in found]),
            )
        ).fetchall()
    }
    return [
        DuplicatePair(
            first=sides[row["first_id"]],
            second=sides[row["second_id"]],
            reasons=row["reasons"],
            reason_labels=[REASON_WORDS[reason] for reason in row["reasons"]],
            blocked=(row["first_id"], row["second_id"]) in blocked,
        )
        for row in found
        if row["first_id"] in sides and row["second_id"] in sides
    ]


@router.get("/duplicates", response_model=list[DuplicatePair])
async def possible_duplicates(
    conn: Tx, caller: Caller, admin: Admin, limit: int = 100
) -> list[DuplicatePair]:
    """Pairs of records that are probably one person, the strongest first."""
    return await _pairs(conn, None, max(1, min(limit, 200)))


@router.get("/{candidate_id}/duplicates", response_model=list[DuplicatePair])
async def duplicates_of(
    candidate_id: uuid.UUID, conn: Tx, caller: Caller, admin: Admin
) -> list[DuplicatePair]:
    """The records that may be this person too, for a note on their profile."""
    return await _pairs(conn, candidate_id, 20)


@router.post("/duplicates/not-the-same", status_code=status.HTTP_204_NO_CONTENT)
async def not_the_same(body: NotTheSame, conn: Tx, caller: Caller, admin: Admin) -> Response:
    """Two records checked and found to be different people: stop offering them."""
    first, second = sorted((body.first_id, body.second_id), key=str)
    if first == second:
        raise HTTPException(422, "Choose two different records.")
    found = await (
        await conn.execute(
            "select count(*)::int as n from candidate where id in (%s, %s)", (first, second)
        )
    ).fetchone()
    if not found or found["n"] != 2:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such candidate.")
    await conn.execute(
        "insert into candidate_distinct_pair (org_id, first_id, second_id, decided_by)"
        " values (%s, %s, %s, %s) on conflict do nothing",
        (caller.org_id, first, second, caller.user_id),
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
