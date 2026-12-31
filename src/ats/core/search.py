"""Searching for candidates.

A recruiter's search is rarely one thing. "kubernetes" is a skill, "stripe" is a
former employer, "ada@" is an email, and "2025550147" is a phone number typed
without punctuation. Asking which of those the user meant is worse than trying
all of them, so this looks in every place at once and ranks what comes back.

Kept out of the HTTP layer because the query-building is the interesting part
and deserves to be testable without a request.
"""

from __future__ import annotations

import datetime as dt
import re
import uuid
from dataclasses import dataclass, field
from typing import Any

from psycopg.rows import DictRow

from ats.db import Conn, candidate_read_scope

# Anything that is not a letter, digit, or the few characters that appear inside
# real terms. Stripping the rest is what makes it safe to build a tsquery from
# user input by string concatenation.
_UNSAFE = re.compile(r"[^\w@.+\- ]", re.UNICODE)
_DIGITS = re.compile(r"[^0-9]")

MAX_TERMS = 12


def to_tsquery(text: str) -> str | None:
    """Turn what someone typed into a prefix-matching tsquery.

    Prefix matching on the last term is what makes the results feel live: typing
    "engin" should already be showing engineers rather than waiting for the "eer".
    """
    cleaned = _UNSAFE.sub(" ", text or "").strip()
    # A term has to contain something searchable. Without this, input like
    # "--" survives sanitisation as a term and reaches to_tsquery, which
    # rejects it and turns a hostile search box into a 500.
    terms = [t for t in cleaned.split() if any(ch.isalnum() for ch in t)][:MAX_TERMS]
    if not terms:
        return None
    # Every term must match, and the last one may still be half-typed.
    quoted = [f"{t}:*" for t in terms]
    return " & ".join(quoted)


def looks_like_phone(text: str) -> str | None:
    digits = _DIGITS.sub("", text or "")
    return digits if len(digits) >= 6 else None


@dataclass(frozen=True, slots=True)
class Filters:
    query: str = ""
    status: str | None = None
    job_id: uuid.UUID | None = None
    stage_id: uuid.UUID | None = None
    source_id: uuid.UUID | None = None
    skill: str | None = None
    tag_id: uuid.UUID | None = None
    unreviewed_only: bool = False
    # Only people added, or who applied to anything, after this (0093).
    new_since: dt.datetime | None = None
    limit: int = 25
    offset: int = 0


@dataclass(frozen=True, slots=True)
class Result:
    rows: list[DictRow] = field(default_factory=list)
    total: int = 0
    # True when `total` is a floor: there are more than that many.
    capped: bool = False


# A blank search counts this far past the page and no further. Counting every
# visible profile meant reading all of them before showing the first 25.
COUNT_AHEAD = 1000

# Blank search with no filters: walk candidate_activity (0154) newest first and
# stop once enough visible people are found. The lateral probe is kept from
# being flattened (offset 0) so the planner follows the index rather than
# reading and sorting every candidate; the candidate policy still decides who
# appears, and is built once for the walk. Ties break on id, which the index
# holds, rather than on name.
_RECENT = """
    with walk as materialized (
        select v.id, v.name, 0::real as rank, ca.last_activity_at as sort_at
          from candidate_activity ca
          cross join lateral (
              select c.id, nullif(trim(concat_ws(' ', c.first_name, c.last_name)), '') as name
                from candidate c
               where c.id = ca.candidate_id and c.redacted_at is null
                 and not exists (select 1 from candidate_merge cm where cm.loser_id = c.id)
              offset 0
          ) v
         where ca.org_id = current_org_id()
         order by ca.last_activity_at desc nulls last, ca.candidate_id
         limit %(cap)s
    ), selected as materialized (
        select * from walk
         order by sort_at desc nulls last, id
         limit %(limit)s offset %(offset)s
    )
    select (select count(*) from walk) as total_n, s.id, s.name, s.rank
      from (select 1) one left join selected s on true
     order by s.sort_at desc nulls last, s.id
"""


# Ranks are hand-weighted rather than left to ts_rank alone, because ts_rank
# knows about term frequency and nothing about what a recruiter means. An email
# match is almost always the person you were looking for; a skill match is a
# candidate worth reading.
# Child tables are searched once, rather than six correlated family probes per
# candidate. Matching applies the same permission set once; result enrichment
# still uses RLS. Only child matches are
# canonicalised: full-text matching retains the canonical profile's document.
_SCORES = """
    select candidate_id as id, rank
      from candidate_search_matches(%(tsq)s, %(like)s, %(digits)s)
"""

_FILTERED = """
    -- Every merge in the organization, read once. A profile left in search is
    -- never merged away, so its family is itself and whatever was merged into
    -- it: what candidate_family() gives, without a function call per person.
    merged as materialized (
        select winner_id, array_agg(loser_id) as losers
          from candidate_merge
         where org_id = current_org_id()
         group by winner_id
    ), application_matches as materialized (
        -- Job, stage and status must match the same application. Resolve each
        -- permitted application's canonical profile once, rather than probing
        -- applications separately for every candidate family.
        select distinct coalesce(cm.winner_id, a.candidate_id) as id
          from application a
          left join candidate_merge cm on cm.loser_id = a.candidate_id
           and cm.org_id = current_org_id()
         where (%(status)s::text is null or a.status::text = %(status)s::text)
           and (%(job)s::uuid is null or a.job_id = %(job)s::uuid)
           and (%(stage)s::uuid is null or a.current_stage_id = %(stage)s::uuid)
    ), scoped as materialized (
        select c.id, c.first_name, c.last_name, c.source_id, c.created_at,
               array[c.id] || coalesce(merged.losers, '{}'::uuid[]) as family,
               coalesce(m.rank, 0) as rank
          from candidate c
          left join merged on merged.winner_id = c.id
          left join matches m on m.id = c.id
         where c.redacted_at is null
           and not exists(select 1 from candidate_merge cm where cm.loser_id=c.id)
           and (%(has_query)s::boolean is false or m.rank > 0)
    ), filtered as materialized (
        select c.id, c.rank,
               nullif(trim(concat_ws(' ', c.first_name, c.last_name)), '') as name
          from scoped c
         where true
       -- Status, job and stage describe one application together: "rejected"
       -- with "Backend Engineer" means rejected for that job, not rejected
       -- somewhere and applied to it.
       and ((%(status)s::text is null and %(job)s::uuid is null and %(stage)s::uuid is null)
            or c.id in (select id from application_matches))
       and (%(source)s::uuid is null or c.source_id = %(source)s::uuid)
       and (%(skill)s::text is null or exists (
             select 1 from candidate_skill cs join skill s on s.id = cs.skill_id
              where cs.candidate_id = any(c.family) and s.name ilike %(skill)s))
       and (%(tag)s::uuid is null or exists (
             select 1 from candidate_tag ct
              where ct.candidate_id = any(c.family) and ct.tag_id = %(tag)s::uuid))
       and (%(unreviewed)s::boolean is false or exists (
             select 1 from candidate_work_experience w
              where w.candidate_id = any(c.family)
                and w.source = 'parsed' and w.confirmed_at is null))
       and (%(since)s::timestamptz is null or c.created_at > %(since)s::timestamptz or exists (
             select 1 from application a
              where a.candidate_id = any(c.family)
                and a.applied_at > %(since)s::timestamptz))
    )
"""

_DISPLAY = """
    select c.id as candidate_id,
           c.name,
           profile.headline, profile.current_title, profile.current_company, profile.city,
           c.rank,
           (select e.email from candidate_email e
             where e.candidate_id = any(c.family)
             order by e.is_primary desc limit 1) as email,
           (select count(*) from application a
             where a.candidate_id = any(c.family)
               and a.status = 'active')::int as active_applications,
           c.last_activity_at,
           -- Cast to text: skill.name is citext, and psycopg has no loader for
           -- a citext array, so the aggregate would arrive as an opaque string.
           (select coalesce(array_agg(s.name::text order by s.name), '{}'::text[])
              from candidate_skill cs join skill s on s.id = cs.skill_id
             where cs.candidate_id = any(c.family)) as skills,
           (select count(*) from candidate_work_experience w
             where w.candidate_id = any(c.family)
               and w.source = 'parsed' and w.confirmed_at is null)::int as unreviewed,
           (select coalesce(jsonb_agg(jsonb_build_object(
                     'id', t.id, 'name', t.name::text, 'colour', t.colour) order by t.name),
                   '[]'::jsonb)
              from tag t
             where t.id in (select ct.tag_id from candidate_tag ct
                             where ct.candidate_id = any(c.family))) as tags
      from page c join candidate profile on profile.id = c.id
"""


async def search(conn: Conn, filters: Filters) -> Result:
    text = (filters.query or "").strip()
    params: dict[str, Any] = {
        "tsq": to_tsquery(text),
        "like": f"%{text}%" if text else None,
        "digits": looks_like_phone(text),
        "has_query": bool(text),
        "status": filters.status,
        "job": filters.job_id,
        "stage": filters.stage_id,
        "source": filters.source_id,
        "skill": f"%{filters.skill}%" if filters.skill else None,
        "tag": filters.tag_id,
        "unreviewed": filters.unreviewed_only,
        "since": filters.new_since,
    }

    # Matching, exact count and page selection share one snapshot. Enrichment
    # then narrows permission-set construction to just the selected families.
    unfiltered = not text and not any(
        (
            filters.status,
            filters.job_id,
            filters.stage_id,
            filters.source_id,
            filters.skill,
            filters.tag_id,
            filters.unreviewed_only,
            filters.new_since,
        )
    )
    filtered_sql = _FILTERED
    if not any(
        (
            filters.skill,
            filters.tag_id,
            filters.unreviewed_only,
            filters.new_since,
        )
    ):
        # Correlated child-family filters need the materialized scope; the
        # application filter above is already set based.
        filtered_sql = filtered_sql.replace("scoped as materialized", "scoped as not materialized")
    sql = _RECENT if unfiltered else (
        "with matches as materialized ("
        + (_SCORES if text else "select null::uuid as id, 0::real as rank where false")
        + "), "
        + filtered_sql
        + """, selected as materialized (
            -- Ordered by each family's latest activity on any application
            -- (candidate_activity, 0154), which may include jobs the caller
            -- cannot see; that was decided on 22 November 2026. The activity
            -- shown is worked out below from applications they can see.
            select f.id, f.name, f.rank
              from filtered f
              left join candidate_activity ca on ca.candidate_id = f.id
             order by f.rank desc, ca.last_activity_at desc nulls last, f.name, f.id
             limit %(limit)s offset %(offset)s
        )
        select totals.n as total_n, s.*
          from (select count(*) as n from filtered) totals
          left join selected s on true
        """
    )
    ahead = filters.offset + max(filters.limit, COUNT_AHEAD)
    found = await (
        await conn.execute(
            sql,
            {**params, "limit": filters.limit, "offset": filters.offset, "cap": ahead + 1},
        )
    ).fetchall()
    total = int(found[0]["total_n"]) if found else 0
    capped = unfiltered and total > ahead
    if capped:
        total = ahead
    # Both queries return the page already in order.
    selected = [row for row in found if row["id"] is not None]
    if not selected:
        return Result(total=total, capped=capped)
    ids = [row["id"] for row in selected]
    async with candidate_read_scope(conn, ids):
        rows = await (
            await conn.execute(
                """with family as materialized (
                    select p.*, candidate_family(p.id) as family
                      from unnest(%(ids)s::uuid[], %(names)s::text[], %(ranks)s::real[])
                           with ordinality p(id, name, rank, position)
                ), page as materialized (
                    -- Latest activity on applications this caller can see.
                    select f.*, (select max(a.last_activity_at) from application a
                                  where a.candidate_id = any(f.family)) as last_activity_at
                      from family f
                ) """
                + _DISPLAY
                + " order by c.position",
                {
                    "ids": ids,
                    "names": [row["name"] for row in selected],
                    "ranks": [row["rank"] for row in selected],
                },
            )
        ).fetchall()
    return Result(rows=rows, total=total, capped=capped)
