"""Blind review: hide who candidates are from chosen roles while they review (0127)."""

from __future__ import annotations

import uuid
from typing import Annotated, Literal

import psycopg
from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field

from ats.api.deps import Caller, Tx, require_role
from ats.core.auth import SessionContext

router = APIRouter(tags=["blind review"])
Admin = Annotated[SessionContext, Depends(require_role("owner", "admin"))]
ReviewerRole = Literal["interviewer", "hiring_manager", "recruiter"]


class BlindReviewSettings(BaseModel):
    roles: list[ReviewerRole] = Field(default_factory=list, max_length=3)


class BlindReviewMine(BaseModel):
    """Whether the person signed in reviews blind, and whom they have revealed."""

    applies: bool
    revealed: list[uuid.UUID]


@router.get("/blind-review", response_model=BlindReviewMine)
async def mine(conn: Tx, caller: Caller) -> BlindReviewMine:
    applies = await (await conn.execute("select blind_review_applies() as on")).fetchone()
    if not applies or not applies["on"]:
        return BlindReviewMine(applies=False, revealed=[])
    rows = await (
        await conn.execute(
            "select candidate_id from candidate_reveal where user_id = %s", (caller.user_id,)
        )
    ).fetchall()
    return BlindReviewMine(applies=True, revealed=[r["candidate_id"] for r in rows])


@router.post("/candidates/{candidate_id}/reveal", status_code=204)
async def reveal(candidate_id: uuid.UUID, conn: Tx, caller: Caller) -> Response:
    """Show this candidate's identity to me from now on. Recorded in the audit log."""
    try:
        await conn.execute("select reveal_candidate(%s)", (candidate_id,))
    except psycopg.errors.InsufficientPrivilege:
        raise HTTPException(404, "No such candidate.") from None
    return Response(status_code=204)


@router.get("/settings/blind-review", response_model=BlindReviewSettings)
async def settings_view(conn: Tx, caller: Caller, admin: Admin) -> BlindReviewSettings:
    row = await (await conn.execute("select roles from blind_review_setting")).fetchone()
    return BlindReviewSettings(roles=list(row["roles"]) if row else [])


@router.put("/settings/blind-review", response_model=BlindReviewSettings)
async def save_settings(
    body: BlindReviewSettings, conn: Tx, caller: Caller, admin: Admin
) -> BlindReviewSettings:
    await conn.execute(
        "insert into blind_review_setting (org_id, roles, updated_by) values (%s, %s, %s)"
        " on conflict (org_id) do update set roles = excluded.roles,"
        " updated_by = excluded.updated_by",
        (caller.org_id, sorted(set(body.roles)), caller.user_id),
    )
    return await settings_view(conn, caller, admin)
