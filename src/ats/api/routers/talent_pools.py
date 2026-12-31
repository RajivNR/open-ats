"""Talent pools: named groups of people to come back to for future roles.

The database enforces the two rules that matter (0061): only people who agree
to be kept on file can be added, and withdrawing that consent takes them out of
every pool. This module reports those refusals plainly, per person, so adding
ten people where two have not agreed adds eight and says why two were not.

Owners, administrators and recruiters manage pools; anyone else gets a 403.
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Any

import psycopg
from fastapi import APIRouter, HTTPException, Query, Response
from pydantic import BaseModel, Field

from ats.api.deps import Caller, Tx

router = APIRouter(prefix="/talent-pools", tags=["talent pools"])
candidate_pools = APIRouter(prefix="/candidates", tags=["talent pools"])

NAME = (
    "case when c.redacted_at is not null then 'Removed candidate'"
    " else coalesce(nullif(trim(concat_ws(' ', coalesce(c.preferred_name, c.first_name),"
    " c.last_name)), ''), 'Unnamed candidate') end"
)


class PoolSummary(BaseModel):
    id: uuid.UUID
    name: str
    description: str | None
    members: int
    updated_at: dt.datetime


class PoolMember(BaseModel):
    candidate_id: uuid.UUID
    name: str
    headline: str | None
    city: str | None
    skills: list[str]
    active_applications: int
    note: str | None
    added_at: dt.datetime
    added_by: str | None


class PoolDetail(BaseModel):
    id: uuid.UUID
    name: str
    description: str | None
    members: list[PoolMember]


class PoolInput(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=1000)


class PoolAdd(BaseModel):
    candidate_ids: list[uuid.UUID] = Field(min_length=1, max_length=100)
    note: str | None = Field(default=None, max_length=500)


class PoolRefusal(BaseModel):
    candidate_id: uuid.UUID
    reason: str


class PoolAdded(BaseModel):
    added: int
    already: int
    refused: list[PoolRefusal]


class PoolCandidate(BaseModel):
    candidate_id: uuid.UUID
    name: str
    headline: str | None
    in_pool: bool


class CandidatePools(BaseModel):
    # Whether the person currently agrees to be kept on file.
    consented: bool
    pools: list[PoolSummary]


async def _manager(conn: Tx) -> None:
    row = await (await conn.execute("select can_manage_talent_pools() as ok")).fetchone()
    if not row or not row["ok"]:
        raise HTTPException(
            403, "Talent pools are managed by owners, administrators and recruiters."
        )


async def _pool(conn: Tx, pool_id: uuid.UUID) -> dict[str, Any]:
    row = await (
        await conn.execute("select id, name, description from talent_pool where id=%s", (pool_id,))
    ).fetchone()
    if row is None:
        raise HTTPException(404, "No such pool.")
    return dict(row)


_SUMMARY = """
    select p.id, p.name, p.description, p.updated_at,
           (select count(*) from talent_pool_member m where m.pool_id = p.id) as members
      from talent_pool p
"""


@router.get("", response_model=list[PoolSummary])
async def list_pools(conn: Tx, caller: Caller) -> list[PoolSummary]:
    await _manager(conn)
    rows = await (await conn.execute(_SUMMARY + " order by lower(p.name)")).fetchall()
    return [PoolSummary(**row) for row in rows]


@router.post("", response_model=PoolSummary, status_code=201)
async def create_pool(body: PoolInput, conn: Tx, caller: Caller) -> PoolSummary:
    await _manager(conn)
    try:
        row = await (
            await conn.execute(
                "insert into talent_pool (org_id, name, description, created_by)"
                " values (%s,%s,%s,%s) returning id",
                (caller.org_id, body.name.strip(), (body.description or "").strip() or None,
                 caller.user_id),
            )
        ).fetchone()
    except psycopg.errors.UniqueViolation:
        raise HTTPException(409, "A pool with that name already exists.") from None
    assert row is not None
    summary = await (await conn.execute(_SUMMARY + " where p.id=%s", (row["id"],))).fetchone()
    return PoolSummary(**summary)  # type: ignore[arg-type]


@router.put("/{pool_id}", response_model=PoolSummary)
async def rename_pool(
    pool_id: uuid.UUID, body: PoolInput, conn: Tx, caller: Caller
) -> PoolSummary:
    await _manager(conn)
    await _pool(conn, pool_id)
    try:
        await conn.execute(
            "update talent_pool set name=%s, description=%s where id=%s",
            (body.name.strip(), (body.description or "").strip() or None, pool_id),
        )
    except psycopg.errors.UniqueViolation:
        raise HTTPException(409, "A pool with that name already exists.") from None
    summary = await (await conn.execute(_SUMMARY + " where p.id=%s", (pool_id,))).fetchone()
    return PoolSummary(**summary)  # type: ignore[arg-type]


@router.delete("/{pool_id}", status_code=204)
async def delete_pool(pool_id: uuid.UUID, conn: Tx, caller: Caller) -> Response:
    """Deleting a pool removes the grouping, never the people in it."""
    await _manager(conn)
    await _pool(conn, pool_id)
    await conn.execute("delete from talent_pool where id=%s", (pool_id,))
    return Response(status_code=204)


@router.get("/{pool_id}", response_model=PoolDetail)
async def read_pool(pool_id: uuid.UUID, conn: Tx, caller: Caller) -> PoolDetail:
    await _manager(conn)
    pool = await _pool(conn, pool_id)
    members = await (
        await conn.execute(
            f"""
            select c.id as candidate_id, {NAME} as name,
                   coalesce(nullif(concat_ws(' at ', c.current_title, c.current_company), ''),
                            c.headline) as headline,
                   c.city,
                   coalesce((select array_agg(s.name::text order by s.name)
                               from candidate_skill cs join skill s on s.id = cs.skill_id
                              where cs.candidate_id = c.id), '{{}}') as skills,
                   (select count(*) from application a
                     where a.candidate_id = c.id and a.status = 'active') as active_applications,
                   m.note, m.added_at, u.full_name as added_by
              from talent_pool_member m
              join candidate c on c.id = m.candidate_id
              left join app_user u on u.id = m.added_by
             where m.pool_id = %s
             order by m.added_at desc
            """,
            (pool_id,),
        )
    ).fetchall()
    return PoolDetail(**pool, members=[PoolMember(**row) for row in members])


@router.post("/{pool_id}/members", response_model=PoolAdded)
async def add_members(
    pool_id: uuid.UUID, body: PoolAdd, conn: Tx, caller: Caller
) -> PoolAdded:
    """Add people one by one, so those who have not agreed are named, not fatal."""
    await _manager(conn)
    await _pool(conn, pool_id)
    added = already = 0
    refused: list[PoolRefusal] = []
    for candidate_id in dict.fromkeys(body.candidate_ids):
        visible = await (
            await conn.execute("select id from candidate where id=%s", (candidate_id,))
        ).fetchone()
        if visible is None:
            refused.append(PoolRefusal(candidate_id=candidate_id, reason="Not found."))
            continue
        try:
            async with conn.transaction():
                row = await (
                    await conn.execute(
                        "insert into talent_pool_member"
                        " (org_id, pool_id, candidate_id, note, added_by)"
                        " values (%s,%s,%s,%s,%s)"
                        " on conflict (pool_id, candidate_id) do nothing returning id",
                        (caller.org_id, pool_id, candidate_id,
                         (body.note or "").strip() or None, caller.user_id),
                    )
                ).fetchone()
        except psycopg.errors.CheckViolation:
            refused.append(
                PoolRefusal(
                    candidate_id=candidate_id,
                    reason="Has not agreed to be kept on file for other roles.",
                )
            )
            continue
        if row is None:
            already += 1
        else:
            added += 1
    await conn.execute("update talent_pool set updated_at=now() where id=%s", (pool_id,))
    return PoolAdded(added=added, already=already, refused=refused)


@router.delete("/{pool_id}/members/{candidate_id}", status_code=204)
async def remove_member(
    pool_id: uuid.UUID, candidate_id: uuid.UUID, conn: Tx, caller: Caller
) -> Response:
    await _manager(conn)
    removed = await conn.execute(
        "delete from talent_pool_member where pool_id=%s and candidate_id=%s",
        (pool_id, candidate_id),
    )
    if not removed.rowcount:
        raise HTTPException(404, "That person is not in this pool.")
    return Response(status_code=204)


@router.get("/{pool_id}/candidates", response_model=list[PoolCandidate])
async def pool_candidates(
    pool_id: uuid.UUID,
    conn: Tx,
    caller: Caller,
    q: str = Query(default="", max_length=100),
) -> list[PoolCandidate]:
    """People who can be added: those who agree to be kept on file, by name or role."""
    await _manager(conn)
    await _pool(conn, pool_id)
    rows = await (
        await conn.execute(
            f"""
            select c.id as candidate_id, {NAME} as name,
                   coalesce(nullif(concat_ws(' at ', c.current_title, c.current_company), ''),
                            c.headline) as headline,
                   exists (select 1 from talent_pool_member m
                            where m.pool_id = %(pool)s and m.candidate_id = c.id) as in_pool
              from candidate c
             where c.redacted_at is null
               and not exists (select 1 from candidate_merge cm where cm.loser_id = c.id)
               and has_consent(c.id, 'talent_pool')
               and (%(q)s = '' or concat_ws(' ', c.first_name, c.last_name, c.preferred_name,
                                            c.current_title, c.current_company, c.headline)
                                  ilike '%%' || %(q)s || '%%')
             order by lower(concat_ws(' ', c.first_name, c.last_name))
             limit 25
            """,
            {"pool": pool_id, "q": q.strip()},
        )
    ).fetchall()
    return [PoolCandidate(**row) for row in rows]


@candidate_pools.get("/{candidate_id}/talent-pools", response_model=CandidatePools)
async def pools_for_candidate(
    candidate_id: uuid.UUID, conn: Tx, caller: Caller
) -> CandidatePools:
    await _manager(conn)
    found = await (
        await conn.execute(
            "select has_consent(id, 'talent_pool') as consented from candidate where id=%s",
            (candidate_id,),
        )
    ).fetchone()
    if found is None:
        raise HTTPException(404, "No such candidate.")
    rows = await (
        await conn.execute(
            _SUMMARY
            + " where exists (select 1 from talent_pool_member m"
            " where m.pool_id = p.id and m.candidate_id = %s) order by lower(p.name)",
            (candidate_id,),
        )
    ).fetchall()
    return CandidatePools(
        consented=found["consented"], pools=[PoolSummary(**row) for row in rows]
    )
