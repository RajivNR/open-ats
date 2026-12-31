"""The candidate experience survey: its setting, its page and its totals (migration 0079).

Owners and administrators switch the survey on and choose when it is sent. The
worker emails it (ats.core.experience_survey). Candidates answer on a page
reached from that email. Owners, administrators and recruiters read the
totals, from which groups of fewer than five responses are held back.
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Annotated, Any

import psycopg
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from ats.api.deps import Caller, Tx, require_role
from ats.api.routers.candidate_portal import _refusal
from ats.core.auth import SessionContext, token_hash
from ats.core.careers_site import PublicOrg, brand_for_page
from ats.db import unscoped_tx

router = APIRouter(tags=["experience survey"])
public = APIRouter(prefix="/surveys", tags=["experience survey"])

Admin = Annotated[SessionContext, Depends(require_role("owner", "admin"))]
Reader = Annotated[SessionContext, Depends(require_role("owner", "admin", "recruiter"))]


class SurveySetting(BaseModel):
    enabled: bool = False
    on_rejection: bool = True
    on_hire: bool = True
    rejected_after_interview_only: bool = True
    delay_days: int = Field(default=1, ge=0, le=14)
    # When it was switched on: only applications closed since are asked.
    enabled_at: dt.datetime | None = None


class SurveyGroup(BaseModel):
    # all, rejected, hired, interviewed or not_interviewed.
    group: str
    responses: int
    held_back: bool
    nps: int | None
    kept_informed: float | None
    treated_well: float | None
    reasonable_time: float | None


class SurveyReport(BaseModel):
    minimum: int
    # Invitations sent in the period, and how many of those have been answered.
    invited: int
    answered: int
    # Responses that arrived in the period.
    responses: int
    groups: list[SurveyGroup]
    comments: list[str]


class SurveyPage(BaseModel):
    # open, answered or expired.
    state: str
    organization: str
    brand: PublicOrg | None = None
    job_title: str


class SurveyAnswers(BaseModel):
    recommend: int = Field(ge=0, le=10)
    kept_informed: int | None = Field(default=None, ge=1, le=5)
    treated_well: int | None = Field(default=None, ge=1, le=5)
    reasonable_time: int | None = Field(default=None, ge=1, le=5)
    better: str | None = Field(default=None, max_length=2000)


@router.get("/settings/experience-survey", response_model=SurveySetting)
async def survey_setting(conn: Tx, caller: Caller) -> SurveySetting:
    row = await (
        await conn.execute(
            "select enabled, on_rejection, on_hire, rejected_after_interview_only, delay_days,"
            " enabled_at from experience_survey_setting"
        )
    ).fetchone()
    return SurveySetting(**row) if row else SurveySetting()


@router.put("/settings/experience-survey", response_model=SurveySetting)
async def change_survey_setting(
    body: SurveySetting, conn: Tx, caller: Caller, admin: Admin
) -> SurveySetting:
    """Switching it on starts the clock: applications closed before then are never asked."""
    await conn.execute(
        """
        insert into experience_survey_setting (org_id, enabled, on_rejection, on_hire,
               rejected_after_interview_only, delay_days, enabled_at, updated_by)
        values (%(org)s, %(enabled)s, %(rejection)s, %(hire)s, %(interviewed)s, %(delay)s,
                case when %(enabled)s then now() end, %(user)s)
        on conflict (org_id) do update set
          enabled = excluded.enabled, on_rejection = excluded.on_rejection,
          on_hire = excluded.on_hire,
          rejected_after_interview_only = excluded.rejected_after_interview_only,
          delay_days = excluded.delay_days, updated_by = excluded.updated_by, updated_at = now(),
          enabled_at = case when not excluded.enabled then experience_survey_setting.enabled_at
                            when experience_survey_setting.enabled
                            then experience_survey_setting.enabled_at
                            else now() end
        """,
        {
            "org": caller.org_id,
            "enabled": body.enabled,
            "rejection": body.on_rejection,
            "hire": body.on_hire,
            "interviewed": body.rejected_after_interview_only,
            "delay": body.delay_days,
            "user": caller.user_id,
        },
    )
    return await survey_setting(conn, caller)


@router.get("/experience-survey/report", response_model=SurveyReport)
async def survey_report(
    conn: Tx,
    caller: Caller,
    reader: Reader,
    since: dt.date | None = None,
    job_id: uuid.UUID | None = None,
) -> SurveyReport:
    """Totals since a date (default the last 90 days), for one job or all."""
    start = since or (dt.datetime.now(dt.UTC).date() - dt.timedelta(days=90))
    row = await (
        await conn.execute("select experience_survey_report(%s, %s) as report", (start, job_id))
    ).fetchone()
    assert row is not None
    report: dict[str, Any] = row["report"]
    return SurveyReport(**report)


def _token(token: str) -> str:
    if len(token) > 200:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such survey link.")
    return token_hash(token)


async def _page(hashed: str) -> SurveyPage:
    async with unscoped_tx() as conn:
        try:
            row = await (
                await conn.execute("select experience_survey_form(%s) as page", (hashed,))
            ).fetchone()
        except psycopg.errors.NoDataFound:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "No such survey link.") from None
    assert row is not None
    return SurveyPage(**row["page"], brand=await brand_for_page("survey", hashed))


@public.get("/{token}", response_model=SurveyPage)
async def survey_page(token: str) -> SurveyPage:
    return await _page(_token(token))


@public.post("/{token}", response_model=SurveyPage)
async def answer_survey(token: str, body: SurveyAnswers) -> SurveyPage:
    hashed = _token(token)
    async with unscoped_tx() as conn:
        try:
            await conn.execute(
                "select experience_survey_submit(%s, %s, %s, %s, %s, %s)",
                (
                    hashed,
                    body.recommend,
                    body.kept_informed,
                    body.treated_well,
                    body.reasonable_time,
                    body.better,
                ),
            )
        except psycopg.Error as exc:
            raise _refusal(exc) from None
    return await _page(hashed)
