"""Interviewer pools: who interviews for what, how they train, and how full their week is.

A pool is a kind of interview the organization trains people for (migration
0077). Its members are qualified, or in training: shadowing a qualified
interviewer first, then reverse shadowing, leading while one watches. The pool
sets how many of each come before the next step, and someone who manages pools
signs each step off; moving someone on before the count is reached needs a
note saying why. Every step is kept.

Scheduling an interview against a pool asks it for suggestions: qualified
members with the lightest week first, each with their interviews that week and
the limit they set, then trainees with their progress.

Owners, administrators and recruiters manage pools. Everyone reads them, since
anyone scheduling interviews uses them.
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Annotated, Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import psycopg
from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import AwareDatetime, BaseModel, Field, field_validator

from ats.api.deps import Caller, Tx, require_role
from ats.core.auth import SessionContext

router = APIRouter(prefix="/interviewer-pools", tags=["interviewer pools"])
limits = APIRouter(tags=["interviewer pools"])

Manager = Annotated[SessionContext, Depends(require_role("owner", "admin", "recruiter"))]
Admin = Annotated[SessionContext, Depends(require_role("owner", "admin"))]

Stage = Literal["shadow", "reverse_shadow", "qualified"]
NEXT: dict[str, Stage] = {"shadow": "reverse_shadow", "reverse_shadow": "qualified"}
TAKEN = "Another pool already has that name."


class InterviewerPoolSummary(BaseModel):
    id: uuid.UUID
    name: str
    description: str | None
    shadows_required: int
    reverse_shadows_required: int
    is_active: bool
    qualified: int
    in_training: int


class InterviewerPoolStep(BaseModel):
    from_stage: Stage | None
    to_stage: Stage
    early: bool
    note: str | None
    decided_by_name: str | None
    decided_at: dt.datetime


class InterviewerPoolMember(BaseModel):
    user_id: uuid.UUID
    full_name: str | None
    email: str
    stage: Stage
    stage_since: dt.datetime
    # Interviews in this pool they joined since reaching the stage, ended and
    # not called off.
    shadows: int
    reverse_shadows: int
    # Has done what the pool asks of the stage, and can be signed off.
    ready: bool
    next_stage: Stage | None
    steps: list[InterviewerPoolStep]


class InterviewerPoolDetail(InterviewerPoolSummary):
    members: list[InterviewerPoolMember]


class InterviewerPoolInput(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    description: str | None = Field(default=None, max_length=1000)
    shadows_required: int = Field(default=2, ge=0, le=20)
    reverse_shadows_required: int = Field(default=2, ge=0, le=20)

    @field_validator("name")
    @classmethod
    def tidy(cls, value: str) -> str:
        value = " ".join(value.split())
        if not value:
            raise ValueError("A pool needs a name.")
        return value


class InterviewerPoolChange(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    description: str | None = Field(default=None, max_length=1000)
    shadows_required: int | None = Field(default=None, ge=0, le=20)
    reverse_shadows_required: int | None = Field(default=None, ge=0, le=20)
    is_active: bool | None = None

    @field_validator("name")
    @classmethod
    def tidy(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = " ".join(value.split())
        if not value:
            raise ValueError("A pool needs a name.")
        return value


class NewInterviewerPoolMember(BaseModel):
    user_id: uuid.UUID
    # Someone who already interviews well joins as qualified.
    stage: Stage = "shadow"


class InterviewerAdvance(BaseModel):
    note: str | None = Field(default=None, max_length=1000)


class InterviewerSuggestion(BaseModel):
    user_id: uuid.UUID
    full_name: str | None
    stage: Stage
    shadows: int
    reverse_shadows: int
    ready: bool
    interviews_that_week: int
    weekly_limit: int | None
    at_limit: bool


class InterviewerSuggestions(BaseModel):
    week_start: dt.datetime
    week_end: dt.datetime
    shadows_required: int
    reverse_shadows_required: int
    people: list[InterviewerSuggestion]


class InterviewLimit(BaseModel):
    # None: no limit.
    weekly_limit: int | None = Field(default=None, ge=1, le=50)


def _ready(stage: str, shadows: int, reverse_shadows: int, pool: dict[str, int]) -> bool:
    if stage == "shadow":
        return shadows >= pool["shadows_required"]
    if stage == "reverse_shadow":
        return reverse_shadows >= pool["reverse_shadows_required"]
    return False


SUMMARY = """
    select p.id, p.name::text as name, p.description, p.shadows_required,
           p.reverse_shadows_required, p.is_active,
           (select count(*) from interviewer_pool_member m
             where m.pool_id = p.id and m.stage = 'qualified')::int as qualified,
           (select count(*) from interviewer_pool_member m
             where m.pool_id = p.id and m.stage <> 'qualified')::int as in_training
      from interviewer_pool p
"""


async def _pool(conn: Tx, pool_id: uuid.UUID) -> dict[str, Any]:
    row = await (await conn.execute(SUMMARY + " where p.id = %s", (pool_id,))).fetchone()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such interviewer pool.")
    return dict(row)


async def _detail(conn: Tx, pool_id: uuid.UUID) -> InterviewerPoolDetail:
    pool = await _pool(conn, pool_id)
    counts = {
        "shadows_required": int(pool["shadows_required"]),
        "reverse_shadows_required": int(pool["reverse_shadows_required"]),
    }
    members = await (
        await conn.execute(
            """
            select g.member_id, g.user_id, u.full_name, u.email::text as email,
                   g.stage::text as stage, g.stage_since, g.shadows, g.reverse_shadows
              from interviewer_pool_progress(%s) g
              join app_user u on u.id = g.user_id
             order by array_position(array['qualified', 'reverse_shadow', 'shadow'],
                                     g.stage::text), u.full_name, u.email
            """,
            (pool_id,),
        )
    ).fetchall()
    steps = await (
        await conn.execute(
            """
            select s.member_id, s.from_stage::text as from_stage, s.to_stage::text as to_stage,
                   s.early, s.note, u.full_name as decided_by_name, s.decided_at
              from interviewer_pool_step s
              join interviewer_pool_member m on m.id = s.member_id
              left join app_user u on u.id = s.decided_by
             where m.pool_id = %s
             order by s.decided_at, s.id
            """,
            (pool_id,),
        )
    ).fetchall()
    built = []
    for row in members:
        stage = str(row["stage"])
        built.append(
            InterviewerPoolMember(
                user_id=row["user_id"],
                full_name=row["full_name"],
                email=row["email"],
                stage=stage,  # type: ignore[arg-type]
                stage_since=row["stage_since"],
                shadows=row["shadows"],
                reverse_shadows=row["reverse_shadows"],
                ready=_ready(stage, row["shadows"], row["reverse_shadows"], counts),
                next_stage=NEXT.get(stage),
                steps=[
                    InterviewerPoolStep(**{k: v for k, v in step.items() if k != "member_id"})
                    for step in steps
                    if step["member_id"] == row["member_id"]
                ],
            )
        )
    return InterviewerPoolDetail(**pool, members=built)


@router.get("", response_model=list[InterviewerPoolSummary])
async def list_pools(conn: Tx, caller: Caller) -> list[InterviewerPoolSummary]:
    rows = await (await conn.execute(SUMMARY + " order by p.is_active desc, p.name")).fetchall()
    return [InterviewerPoolSummary(**row) for row in rows]


@router.post("", response_model=InterviewerPoolDetail, status_code=status.HTTP_201_CREATED)
async def create_pool(
    body: InterviewerPoolInput, conn: Tx, caller: Caller, manager: Manager
) -> InterviewerPoolDetail:
    try:
        created = await (
            await conn.execute(
                "insert into interviewer_pool (org_id, name, description, shadows_required,"
                " reverse_shadows_required, created_by) values (%s,%s,%s,%s,%s,%s) returning id",
                (
                    caller.org_id,
                    body.name,
                    (body.description or "").strip() or None,
                    body.shadows_required,
                    body.reverse_shadows_required,
                    caller.user_id,
                ),
            )
        ).fetchone()
    except psycopg.errors.UniqueViolation:
        raise HTTPException(status.HTTP_409_CONFLICT, TAKEN) from None
    assert created is not None
    return await _detail(conn, created["id"])


@router.get("/{pool_id}", response_model=InterviewerPoolDetail)
async def pool_detail(pool_id: uuid.UUID, conn: Tx, caller: Caller) -> InterviewerPoolDetail:
    return await _detail(conn, pool_id)


@router.patch("/{pool_id}", response_model=InterviewerPoolDetail)
async def change_pool(
    pool_id: uuid.UUID, body: InterviewerPoolChange, conn: Tx, caller: Caller, manager: Manager
) -> InterviewerPoolDetail:
    supplied = body.model_dump(exclude_unset=True)
    if "description" in supplied:
        supplied["description"] = (supplied["description"] or "").strip() or None
    if any(
        supplied.get(key) is None
        for key in ("name", "shadows_required", "reverse_shadows_required", "is_active")
        if key in supplied
    ):
        raise HTTPException(422, "Leave out what is not changing rather than sending null.")
    if supplied:
        assignments = ", ".join(f"{name} = %s" for name in supplied)
        try:
            changed = await conn.execute(
                f"update interviewer_pool set {assignments} where id = %s",  # noqa: S608
                [*supplied.values(), pool_id],
            )
        except psycopg.errors.UniqueViolation:
            raise HTTPException(status.HTTP_409_CONFLICT, TAKEN) from None
        if changed.rowcount == 0:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "No such interviewer pool.")
    return await _detail(conn, pool_id)


@router.delete("/{pool_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_pool(pool_id: uuid.UUID, conn: Tx, caller: Caller, manager: Manager) -> Response:
    """Delete a pool nobody has interviewed from yet. One that has been used is switched off."""
    await _pool(conn, pool_id)
    used = await (
        await conn.execute("select 1 from interview where pool_id = %s limit 1", (pool_id,))
    ).fetchone()
    if used is not None:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Interviews have been scheduled from this pool, so its training record is kept."
            " Switch it off instead.",
        )
    await conn.execute("delete from interviewer_pool where id = %s", (pool_id,))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/{pool_id}/members", response_model=InterviewerPoolDetail, status_code=status.HTTP_201_CREATED
)
async def add_member(
    pool_id: uuid.UUID, body: NewInterviewerPoolMember, conn: Tx, caller: Caller, manager: Manager
) -> InterviewerPoolDetail:
    await _pool(conn, pool_id)
    active = await (
        await conn.execute(
            "select 1 from membership m join app_user u on u.id = m.user_id"
            " where m.user_id = %s and m.is_active and u.is_active and not u.is_service",
            (body.user_id,),
        )
    ).fetchone()
    if active is None:
        raise HTTPException(422, "Only active members of the organization can join a pool.")
    try:
        member = await (
            await conn.execute(
                "insert into interviewer_pool_member (org_id, pool_id, user_id, stage, added_by)"
                " values (%s,%s,%s,%s,%s) returning id",
                (caller.org_id, pool_id, body.user_id, body.stage, caller.user_id),
            )
        ).fetchone()
    except psycopg.errors.UniqueViolation:
        raise HTTPException(status.HTTP_409_CONFLICT, "They are already in this pool.") from None
    assert member is not None
    await conn.execute(
        "insert into interviewer_pool_step (org_id, member_id, from_stage, to_stage, decided_by)"
        " values (%s,%s,null,%s,%s)",
        (caller.org_id, member["id"], body.stage, caller.user_id),
    )
    return await _detail(conn, pool_id)


@router.delete("/{pool_id}/members/{user_id}", response_model=InterviewerPoolDetail)
async def remove_member(
    pool_id: uuid.UUID, user_id: uuid.UUID, conn: Tx, caller: Caller, manager: Manager
) -> InterviewerPoolDetail:
    removed = await conn.execute(
        "delete from interviewer_pool_member where pool_id = %s and user_id = %s",
        (pool_id, user_id),
    )
    if removed.rowcount == 0:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "They are not in this pool.")
    return await _detail(conn, pool_id)


@router.post("/{pool_id}/members/{user_id}/advance", response_model=InterviewerPoolDetail)
async def advance_member(
    pool_id: uuid.UUID,
    user_id: uuid.UUID,
    body: InterviewerAdvance,
    conn: Tx,
    caller: Caller,
    manager: Manager,
) -> InterviewerPoolDetail:
    """Sign a trainee off to their next stage. Before the pool's count, a note says why."""
    detail = await _detail(conn, pool_id)
    member = next((m for m in detail.members if m.user_id == user_id), None)
    if member is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "They are not in this pool.")
    if member.next_stage is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "They are already qualified.")
    note = (body.note or "").strip() or None
    if not member.ready and note is None:
        raise HTTPException(
            422,
            "They have not done what the pool asks of this stage yet. Say why they are"
            " moving on now.",
        )
    if user_id == caller.user_id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Someone else signs off your training.")
    row = await (
        await conn.execute(
            "update interviewer_pool_member set stage = %s, stage_since = now()"
            " where pool_id = %s and user_id = %s returning id",
            (member.next_stage, pool_id, user_id),
        )
    ).fetchone()
    assert row is not None
    await conn.execute(
        "insert into interviewer_pool_step (org_id, member_id, from_stage, to_stage, early, note,"
        " decided_by) values (%s,%s,%s,%s,%s,%s,%s)",
        (
            caller.org_id,
            row["id"],
            member.stage,
            member.next_stage,
            not member.ready,
            note,
            caller.user_id,
        ),
    )
    return await _detail(conn, pool_id)


async def _week(conn: Tx, starts_at: dt.datetime | None) -> tuple[dt.datetime, dt.datetime]:
    """Monday to Monday around a time, in the organization's own time zone."""
    org = await (
        await conn.execute("select primary_timezone from organization where id = current_org_id()")
    ).fetchone()
    try:
        zone = ZoneInfo((org or {}).get("primary_timezone") or "UTC")
    except (ZoneInfoNotFoundError, ValueError):
        zone = ZoneInfo("UTC")
    local = (starts_at or dt.datetime.now(dt.UTC)).astimezone(zone)
    monday = local.date() - dt.timedelta(days=local.weekday())
    start = dt.datetime.combine(monday, dt.time(0), tzinfo=zone)
    return start, start + dt.timedelta(days=7)


async def week_loads(
    conn: Tx, user_ids: list[uuid.UUID], starts_at: dt.datetime | None
) -> tuple[dt.datetime, dt.datetime, dict[uuid.UUID, tuple[int, int | None]]]:
    """Each person's interviews in the week around a time, and their weekly limit."""
    start, end = await _week(conn, starts_at)
    loads = await (
        await conn.execute(
            "select l.user_id, l.interviews, x.weekly_limit"
            "  from interviewer_load(%s::uuid[], %s, %s) l"
            "  left join interviewer_load_limit x on x.user_id = l.user_id",
            (user_ids, start, end),
        )
    ).fetchall()
    return start, end, {row["user_id"]: (row["interviews"], row["weekly_limit"]) for row in loads}


@router.get("/{pool_id}/suggestions", response_model=InterviewerSuggestions)
async def suggestions(
    pool_id: uuid.UUID, conn: Tx, caller: Caller, starts_at: AwareDatetime | None = None
) -> InterviewerSuggestions:
    """Who to put on a panel from this pool, for an interview at `starts_at`."""
    detail = await _detail(conn, pool_id)
    start, end, loads = await week_loads(conn, [m.user_id for m in detail.members], starts_at)
    people = []
    for member in detail.members:
        interviews, limit = loads.get(member.user_id, (0, None))
        people.append(
            InterviewerSuggestion(
                user_id=member.user_id,
                full_name=member.full_name,
                stage=member.stage,
                shadows=member.shadows,
                reverse_shadows=member.reverse_shadows,
                ready=member.ready,
                interviews_that_week=interviews,
                weekly_limit=limit,
                at_limit=limit is not None and interviews >= limit,
            )
        )
    order = {"qualified": 0, "reverse_shadow": 1, "shadow": 2}
    people.sort(
        key=lambda p: (
            order[p.stage],
            p.at_limit,
            p.interviews_that_week,
            (p.full_name or "").lower(),
        )
    )
    return InterviewerSuggestions(
        week_start=start,
        week_end=end,
        shadows_required=detail.shadows_required,
        reverse_shadows_required=detail.reverse_shadows_required,
        people=people,
    )


# ---------------------------------------------------------------------------
# Weekly limits
# ---------------------------------------------------------------------------


async def _set_limit(
    conn: Tx, org_id: uuid.UUID, user_id: uuid.UUID, by: uuid.UUID, body: InterviewLimit
) -> InterviewLimit:
    if body.weekly_limit is None:
        await conn.execute("delete from interviewer_load_limit where user_id = %s", (user_id,))
    else:
        await conn.execute(
            "insert into interviewer_load_limit (org_id, user_id, weekly_limit, updated_by)"
            " values (%s,%s,%s,%s) on conflict (org_id, user_id) do update"
            " set weekly_limit = excluded.weekly_limit, updated_by = excluded.updated_by,"
            " updated_at = now()",
            (org_id, user_id, body.weekly_limit, by),
        )
    return body


@limits.get("/account/interview-limit", response_model=InterviewLimit)
async def my_limit(conn: Tx, caller: Caller) -> InterviewLimit:
    row = await (
        await conn.execute(
            "select weekly_limit from interviewer_load_limit where user_id = %s", (caller.user_id,)
        )
    ).fetchone()
    return InterviewLimit(weekly_limit=row["weekly_limit"] if row else None)


@limits.put("/account/interview-limit", response_model=InterviewLimit)
async def set_my_limit(body: InterviewLimit, conn: Tx, caller: Caller) -> InterviewLimit:
    return await _set_limit(conn, caller.org_id, caller.user_id, caller.user_id, body)


@limits.put("/interviewer-limits/{user_id}", response_model=InterviewLimit)
async def set_member_limit(
    user_id: uuid.UUID, body: InterviewLimit, conn: Tx, caller: Caller, admin: Admin
) -> InterviewLimit:
    """An administrator sets someone's limit, as when they are part-time."""
    member = await (
        await conn.execute("select 1 from membership where user_id = %s and is_active", (user_id,))
    ).fetchone()
    if member is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such member.")
    return await _set_limit(conn, caller.org_id, user_id, caller.user_id, body)
