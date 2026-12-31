"""How each kind of stage is put to candidates, and updates for those who wait (0096).

The portal shows candidates where their application stands in words the
organization chose: a name for each kind of stage, what happens there and how
long it usually takes, with the steps still ahead. Administrators can also
switch on a short email to anyone who sits in a stage past its usual wait,
once per stage, so nobody is left wondering whether they were forgotten.
"""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from ats.api.deps import Tx, require_role
from ats.core.auth import SessionContext
from ats.core.email_config import site_address

router = APIRouter(tags=["candidate status"])
Admin = Annotated[SessionContext, Depends(require_role("owner", "admin"))]

StageKind = Literal["applied", "review", "screen", "assessment", "interview", "offer", "hired"]
# In the order a candidate meets them; leads and closed applications are not shown.
KINDS: list[StageKind] = [
    "applied",
    "review",
    "screen",
    "assessment",
    "interview",
    "offer",
    "hired",
]


class StageWording(BaseModel):
    stage_kind: StageKind
    label: str = Field(min_length=1, max_length=60)
    explanation: str | None = Field(default=None, max_length=1000)
    typical_days: int | None = Field(default=None, ge=1, le=90)


class StageWordingRow(StageWording):
    # False while the default wording is in use.
    customised: bool


class CandidateStatusSettings(BaseModel):
    stages: list[StageWordingRow]
    updates_enabled: bool
    # Updates link to the portal, so they wait for the site's address.
    site_address_set: bool
    updates_sent_30_days: int


class CandidateStatusChange(BaseModel):
    stages: list[StageWording] = Field(max_length=len(KINDS))
    updates_enabled: bool


async def _settings(conn: Tx) -> CandidateStatusSettings:
    rows = await (
        await conn.execute(
            """
            select k.kind as stage_kind, w.label, w.explanation, w.typical_days,
                   m.org_id is not null as customised
              from unnest(%s::stage_kind[]) with ordinality k(kind, n)
              cross join lateral candidate_stage_wording(current_org_id(), k.kind) w
              left join candidate_stage_message m
                on m.org_id = current_org_id() and m.stage_kind = k.kind
             order by k.n
            """,
            (KINDS,),
        )
    ).fetchall()
    setting = await (
        await conn.execute("select enabled from candidate_update_setting", ())
    ).fetchone()
    sent = await (
        await conn.execute(
            "select count(*)::int as n from candidate_status_update"
            " where sent_at > now() - interval '30 days'",
            (),
        )
    ).fetchone()
    return CandidateStatusSettings(
        stages=[StageWordingRow(**row) for row in rows],
        updates_enabled=bool(setting and setting["enabled"]),
        site_address_set=bool(site_address()),
        updates_sent_30_days=sent["n"] if sent else 0,
    )


@router.get("/settings/candidate-status", response_model=CandidateStatusSettings)
async def candidate_status_settings(conn: Tx, _: Admin) -> CandidateStatusSettings:
    return await _settings(conn)


@router.put("/settings/candidate-status", response_model=CandidateStatusSettings)
async def change_candidate_status_settings(
    body: CandidateStatusChange, conn: Tx, _: Admin
) -> CandidateStatusSettings:
    for stage in body.stages:
        await conn.execute(
            """
            insert into candidate_stage_message (org_id, stage_kind, label, explanation,
                                                 typical_days, updated_by)
            values (current_org_id(), %s, %s, %s, %s, current_user_id())
            on conflict (org_id, stage_kind) do update
              set label = excluded.label, explanation = excluded.explanation,
                  typical_days = excluded.typical_days, updated_by = excluded.updated_by,
                  updated_at = now()
            """,
            (
                stage.stage_kind,
                stage.label.strip(),
                (stage.explanation or "").strip() or None,
                stage.typical_days,
            ),
        )
    await conn.execute(
        """
        insert into candidate_update_setting (org_id, enabled, updated_by)
        values (current_org_id(), %s, current_user_id())
        on conflict (org_id) do update
          set enabled = excluded.enabled, updated_by = excluded.updated_by, updated_at = now()
        """,
        (body.updates_enabled,),
    )
    return await _settings(conn)
