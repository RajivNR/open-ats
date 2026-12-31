"""Settings → Roles: custom roles and department/location scopes (0132).

A custom role bundles permissions openATS already has: a base account role, access
to equal opportunity data, and optionally a hiring-team role on every job in
some departments (with their sub-departments) or locations. The database keeps
the scoped hiring-team places in step as jobs, roles and members change.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Literal

import psycopg
from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field, model_validator

from ats.api.deps import Caller, Tx, require_role
from ats.core.auth import SessionContext

router = APIRouter(tags=["roles"])
Admin = Annotated[SessionContext, Depends(require_role("owner", "admin"))]

BaseRole = Literal["recruiter", "hiring_manager", "interviewer", "limited"]
ScopeTeamRole = Literal["recruiter", "coordinator", "hiring_manager", "observer"]


class AccessRoleFields(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=500)
    base_role: BaseRole
    can_view_eeo: bool = False
    # The hiring-team role the scope grants; None means the role has no scope.
    scope_team_role: ScopeTeamRole | None = None
    department_ids: list[uuid.UUID] = Field(default_factory=list, max_length=100)
    location_ids: list[uuid.UUID] = Field(default_factory=list, max_length=100)

    @model_validator(mode="after")
    def _tidy(self) -> AccessRoleFields:
        self.name = self.name.strip()
        if not self.name:
            raise ValueError("name must not be blank")
        self.description = (self.description or "").strip() or None
        if self.scope_team_role is None and (self.department_ids or self.location_ids):
            raise ValueError("choose what the scope grants on those jobs")
        return self


class ScopeName(BaseModel):
    id: uuid.UUID
    name: str


class AccessRole(BaseModel):
    id: uuid.UUID
    name: str
    description: str | None
    base_role: BaseRole
    can_view_eeo: bool
    scope_team_role: ScopeTeamRole | None
    departments: list[ScopeName]
    locations: list[ScopeName]
    members: int
    # How many jobs the scope covers today.
    jobs: int


class MemberRole(BaseModel):
    access_role_id: uuid.UUID | None


_SELECT = """
    select r.id, r.name, r.description, r.base_role::text as base_role, r.can_view_eeo,
           r.scope_team_role::text as scope_team_role,
           coalesce((select json_agg(json_build_object('id', d.id, 'name', d.name) order by d.name)
                       from department d where d.id = any(r.department_ids)), '[]') as departments,
           coalesce((select json_agg(json_build_object('id', l.id, 'name', l.name) order by l.name)
                       from location l where l.id = any(r.location_ids)), '[]') as locations,
           (select count(*) from membership m
             where m.access_role_id = r.id and m.is_active)::int as members,
           (select count(*) from access_role_jobs(r.id))::int as jobs
      from access_role r
"""


async def _one(conn: Tx, role_id: uuid.UUID) -> AccessRole:
    row = await (await conn.execute(_SELECT + " where r.id = %s", (role_id,))).fetchone()
    if row is None:
        raise HTTPException(404, "No such role.")
    return AccessRole(**row)


async def _check_scope(conn: Tx, body: AccessRoleFields) -> None:
    for table, ids, label in (
        ("department", body.department_ids, "department"),
        ("location", body.location_ids, "location"),
    ):
        if not ids:
            continue
        row = await (
            await conn.execute(
                f"select count(*)::int as n from {table} where id = any(%s)",  # noqa: S608
                (list(ids),),
            )
        ).fetchone()
        if row is None or row["n"] != len(set(ids)):
            raise HTTPException(422, f"A {label} in the scope does not exist.")


def _refusal(exc: psycopg.Error) -> HTTPException:
    if isinstance(exc, psycopg.errors.UniqueViolation):
        return HTTPException(409, "A role with that name already exists.")
    if isinstance(exc, psycopg.errors.InsufficientPrivilege):
        return HTTPException(403, "Only an owner or administrator can change roles.")
    return HTTPException(422, str(exc).splitlines()[0])


@router.get("/settings/roles", response_model=list[AccessRole])
async def list_roles(conn: Tx, caller: Caller, admin: Admin) -> list[AccessRole]:
    rows = await (await conn.execute(_SELECT + " order by r.name")).fetchall()
    return [AccessRole(**row) for row in rows]


@router.post("/settings/roles", response_model=AccessRole, status_code=201)
async def create_role(body: AccessRoleFields, conn: Tx, caller: Caller, admin: Admin) -> AccessRole:
    await _check_scope(conn, body)
    try:
        async with conn.transaction():
            row = await (
                await conn.execute(
                    """
                    insert into access_role (org_id, name, description, base_role, can_view_eeo,
                        scope_team_role, department_ids, location_ids, created_by)
                    values (%s, %s, %s, %s, %s, %s, %s, %s, %s) returning id
                    """,
                    (
                        caller.org_id,
                        body.name,
                        body.description,
                        body.base_role,
                        body.can_view_eeo,
                        body.scope_team_role,
                        list(body.department_ids),
                        list(body.location_ids),
                        caller.user_id,
                    ),
                )
            ).fetchone()
    except psycopg.Error as exc:
        raise _refusal(exc) from None
    assert row is not None
    return await _one(conn, row["id"])


@router.put("/settings/roles/{role_id}", response_model=AccessRole)
async def edit_role(
    role_id: uuid.UUID, body: AccessRoleFields, conn: Tx, caller: Caller, admin: Admin
) -> AccessRole:
    """Re-applied at once to everyone holding the role, scope included."""
    await _one(conn, role_id)
    await _check_scope(conn, body)
    try:
        async with conn.transaction():
            await conn.execute(
                """
                update access_role set name=%s, description=%s, base_role=%s, can_view_eeo=%s,
                       scope_team_role=%s, department_ids=%s, location_ids=%s
                 where id=%s
                """,
                (
                    body.name,
                    body.description,
                    body.base_role,
                    body.can_view_eeo,
                    body.scope_team_role,
                    list(body.department_ids),
                    list(body.location_ids),
                    role_id,
                ),
            )
    except psycopg.Error as exc:
        raise _refusal(exc) from None
    return await _one(conn, role_id)


@router.delete("/settings/roles/{role_id}", status_code=204)
async def delete_role(role_id: uuid.UUID, conn: Tx, caller: Caller, admin: Admin) -> Response:
    """Members keep the base role's account access and lose the scope."""
    await _one(conn, role_id)
    await conn.execute("delete from access_role where id = %s", (role_id,))
    return Response(status_code=204)


@router.put("/team/members/{user_id}/role", response_model=MemberRole)
async def set_member_role(
    user_id: uuid.UUID, body: MemberRole, conn: Tx, caller: Caller, admin: Admin
) -> MemberRole:
    """Give a member a custom role, or take it away (they keep its base role)."""
    current = await (
        await conn.execute(
            "select m.role::text as role from membership m join app_user u on u.id = m.user_id"
            " where m.org_id = %s and m.user_id = %s and not u.is_service",
            (caller.org_id, user_id),
        )
    ).fetchone()
    if current is None:
        raise HTTPException(404, "No such team member.")
    if body.access_role_id is not None and current["role"] in ("owner", "admin"):
        raise HTTPException(
            409,
            "Owners and administrators already see everything. Change their account role"
            " first if they should have less.",
        )
    if body.access_role_id is not None:
        await _one(conn, body.access_role_id)
    try:
        async with conn.transaction():
            await conn.execute(
                "update membership set access_role_id = %s where org_id = %s and user_id = %s",
                (body.access_role_id, caller.org_id, user_id),
            )
    except psycopg.Error as exc:
        raise _refusal(exc) from None
    return MemberRole(access_role_id=body.access_role_id)
