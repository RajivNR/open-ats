"""People you already know who may fit a job (migration 0093 round).

Before advertising, a recruiter's best source is the people who already
applied for something else, came close, or agreed to be kept on file. This
lists them for one job, ranked by a rule anyone can read, with no model and
nothing leaving the server:

- a skill on their profile that the job's title, description or requirements
  name, 3 points each, up to 15;
- a word of the job's title (not "senior", "lead" and the like) in their
  current or an earlier job title, 4 points each, up to 12; a generic role
  word ("engineer", "manager", "analyst" and the like) only adds 1, and only
  alongside a skill or a more telling word, or every engineer would fit
  every engineering job;
- living in one of the job's cities, or for a remote job in one of its
  countries, 3 points;
- having reached an offer (5) or an interview (3) for another job before being
  turned down or withdrawing;
- being in a talent pool, 2, and having agreed to be kept on file, 1;
- no activity for two years, minus 3.

Someone needs a skill or a telling title word in common to be listed at all:
living nearby is not a reason to contact anyone. People already in this job are left out,
and only people the caller can see are considered.
"""

from __future__ import annotations

import datetime as dt
import uuid

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel

from ats.api.deps import Caller, Tx
from ats.api.routers.jobs import Manager, _require_manage

router = APIRouter(prefix="/jobs", tags=["jobs"])

STOP_WORDS = [
    "senior", "junior", "lead", "principal", "staff", "head", "chief", "associate", "intern",
    "the", "and", "for", "with", "mid", "level", "remote", "contract", "part", "time", "full",
]
# Words that say what kind of job, not which: alone they match half the database.
ROLE_WORDS = [
    "engineer", "engineering", "developer", "manager", "management", "analyst", "designer",
    "specialist", "consultant", "officer", "executive", "assistant", "coordinator", "director",
    "administrator", "associate", "representative", "advisor", "architect", "scientist",
]


class LookedFor(BaseModel):
    skills: list[str]
    title_words: list[str]
    places: list[str]


class Rediscovered(BaseModel):
    candidate_id: uuid.UUID
    name: str | None
    headline: str | None
    city: str | None
    score: int
    reasons: list[str]
    skills: list[str]
    kept_on_file: bool
    pools: list[str]
    # Somewhere else in hiring right now, or hired before: worth knowing first.
    in_process_for: str | None
    hired_as: str | None
    last_activity_at: dt.datetime | None


class Rediscovery(BaseModel):
    job_title: str
    looked_for: LookedFor
    people: list[Rediscovered]


# A raw string: the regular expressions carry backslashes.
WANTED = r"""
with j as (
  select id, title, is_remote,
         lower(coalesce(title, '') || ' ' || coalesce(description_md, '') || ' '
               || coalesce(requirements_md, '')) as text
    from job where id = %(job)s
),
places as (
  select lower(l.city) as city, l.country_code, l.city as city_name
    from job_location jl join location l on l.id = jl.location_id
   where jl.job_id = %(job)s
),
title_words as (
  select distinct w from j, regexp_split_to_table(lower(j.title), '[^a-z0-9+#]+') as w
   where length(w) >= 3 and w <> all(%(stop)s)
),
skills_wanted as (
  select distinct lower(s.name::text) as name
    from skill s, j
   where length(s.name) >= 2
     and j.text ~ ('(^|[^a-z0-9])'
                   || regexp_replace(lower(s.name::text), '([^a-z0-9 ])', '\\\1', 'g')
                   || '($|[^a-z0-9])')
)
"""

PEOPLE = WANTED + r""",
pool as (
  select c.* from candidate c
   where c.redacted_at is null
     and not exists (select 1 from candidate_merge m where m.loser_id = c.id)
     and not exists (select 1 from application a
                      where a.candidate_id = any(candidate_family(c.id)) and a.job_id = %(job)s)
),
facts as (
  select p.id, p.first_name, p.last_name, p.preferred_name, p.current_title, p.current_company,
         p.city, p.created_at,
         coalesce((select array_agg(distinct sw.name order by sw.name)
                     from candidate_skill cs join skill sk on sk.id = cs.skill_id
                     join skills_wanted sw on sw.name = lower(sk.name::text)
                    where cs.candidate_id = any(candidate_family(p.id))), '{}') as skills,
         coalesce((select array_agg(tw.w order by tw.w) from title_words tw
                    where lower(coalesce(p.current_title, '')) ~ ('(^|[^a-z0-9])'
                            || regexp_replace(tw.w, '([+#])', '\\\1', 'g') || '($|[^a-z0-9])')
                       or exists (
                         select 1 from candidate_work_experience w
                          where w.candidate_id = any(candidate_family(p.id))
                            and lower(coalesce(w.title, '')) ~ ('(^|[^a-z0-9])'
                              || regexp_replace(tw.w, '([+#])', '\\\1', 'g')
                              || '($|[^a-z0-9])'))), '{}') as title_words,
         (select pl.city_name from places pl
           where pl.city is not null and pl.city = lower(p.city) limit 1) as near_city,
         (select pl.country_code from places pl, j
           where j.is_remote and pl.country_code = p.country_code limit 1) as near_country,
         (select js.kind::text || '|' || jj.title
            from application a
            join application_stage_entry e on e.application_id = a.id
            join job_stage js on js.id = e.job_stage_id
            join job jj on jj.id = a.job_id
           where a.candidate_id = any(candidate_family(p.id)) and a.job_id <> %(job)s
             and a.status in ('rejected', 'withdrawn') and js.kind in ('interview', 'offer')
           order by js.kind = 'offer' desc, e.entered_at desc limit 1) as reached,
         (select jj.title from application a join job jj on jj.id = a.job_id
           where a.candidate_id = any(candidate_family(p.id)) and a.status = 'hired'
           order by a.closed_at desc nulls last limit 1) as hired_as,
         (select jj.title from application a join job jj on jj.id = a.job_id
           where a.candidate_id = any(candidate_family(p.id)) and a.status in ('active', 'on_hold')
           order by a.applied_at desc limit 1) as in_process_for,
         coalesce((select array_agg(distinct tp.name order by tp.name)
                     from talent_pool_member m join talent_pool tp on tp.id = m.pool_id
                    where m.candidate_id = any(candidate_family(p.id))), '{}') as pools,
         has_consent(p.id, 'talent_pool') as kept_on_file,
         (select max(a.last_activity_at) from application a
           where a.candidate_id = any(candidate_family(p.id))) as last_activity_at
    from pool p
)
select f.*,
       least(cardinality(f.skills) * 3, 15)
       + least((select count(*) from unnest(f.title_words) w where w <> all(%(role)s)) * 4, 12)
       + case when exists (select 1 from unnest(f.title_words) w where w = any(%(role)s))
              then 1 else 0 end
       + case when f.near_city is not null or f.near_country is not null then 3 else 0 end
       + case split_part(f.reached, '|', 1) when 'offer' then 5 when 'interview' then 3 else 0 end
       + case when cardinality(f.pools) > 0 then 2 else 0 end
       + case when f.kept_on_file then 1 else 0 end
       - case when coalesce(f.last_activity_at, f.created_at) < now() - interval '2 years'
              then 3 else 0 end as score
  from facts f
 where cardinality(f.skills) > 0
    or exists (select 1 from unnest(f.title_words) w where w <> all(%(role)s))
 order by score desc, coalesce(f.last_activity_at, f.created_at) desc
 limit %(limit)s
"""


def _reasons(row: dict[str, object]) -> list[str]:
    reasons: list[str] = []
    skills = list(row["skills"])  # type: ignore[call-overload]
    if skills:
        reasons.append(f"Skills the job asks for: {', '.join(skills)}")
    if row["title_words"]:
        title = " at ".join(str(part) for part in (row["current_title"], row["current_company"])
                            if part)
        reasons.append(f"A similar title{f': {title}' if title else ''}")
    if row["near_city"]:
        reasons.append(f"Lives in {row['near_city']}")
    elif row["near_country"]:
        reasons.append(f"Lives in a country this remote job hires in ({row['near_country']})")
    if row["reached"]:
        kind, _, job = str(row["reached"]).partition("|")
        reasons.append(f"Reached {'an offer' if kind == 'offer' else 'interviews'} for {job}")
    pools = list(row["pools"])  # type: ignore[call-overload]
    if pools:
        reasons.append(f"In the talent pool {', '.join(pools)}")
    return reasons


@router.get("/{job_id}/rediscover", response_model=Rediscovery)
async def rediscover(
    job_id: uuid.UUID, conn: Tx, caller: Caller, manager: Manager, limit: int = 50
) -> Rediscovery:
    await _require_manage(conn, job_id)
    params = {"job": job_id, "stop": STOP_WORDS, "role": ROLE_WORDS,
              "limit": max(1, min(limit, 100))}
    wanted = await (
        await conn.execute(
            WANTED
            + """
            select j.title,
                   coalesce((select array_agg(name order by name) from skills_wanted), '{}')
                     as skills,
                   coalesce((select array_agg(w order by w) from title_words), '{}')
                     as title_words,
                   coalesce((select array_agg(distinct coalesce(city_name, country_code))
                               from places), '{}') as places
              from j
            """,
            params,
        )
    ).fetchone()
    if wanted is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such requisition.")
    rows = await (await conn.execute(PEOPLE, params)).fetchall()
    people = [
        Rediscovered(
            candidate_id=row["id"],
            name=" ".join(part for part in (row["preferred_name"] or row["first_name"],
                                            row["last_name"]) if part) or None,
            headline=" at ".join(part for part in (row["current_title"], row["current_company"])
                                 if part) or None,
            city=row["city"],
            score=max(int(row["score"]), 0),
            reasons=_reasons(row),
            skills=list(row["skills"]),
            kept_on_file=bool(row["kept_on_file"]),
            pools=list(row["pools"]),
            in_process_for=row["in_process_for"],
            hired_as=row["hired_as"],
            last_activity_at=row["last_activity_at"],
        )
        for row in rows
    ]
    return Rediscovery(
        job_title=wanted["title"],
        looked_for=LookedFor(
            skills=list(wanted["skills"]),
            title_words=list(wanted["title_words"]),
            places=[str(place) for place in wanted["places"] if place],
        ),
        people=people,
    )
