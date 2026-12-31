"""The voluntary equal opportunity survey, and the diversity report (migration 0125).

The survey is offered after an application is sent and never reaches the
people deciding. The report is for members given can_view_eeo; row security
on eeo_response (0008) already refuses everyone else. Groups under five are
shown as "fewer than 5", never as a number.
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Annotated, Any, Literal

import psycopg
from fastapi import APIRouter, Depends, HTTPException
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field, field_validator

from ats.api.deps import Caller, Session, Tx, require_role
from ats.core.auth import SessionContext, token_hash
from ats.db import unscoped_tx

router = APIRouter(tags=["diversity"])
Admin = Annotated[SessionContext, Depends(require_role("owner", "admin"))]
Dimension = Literal["gender", "ethnicity", "disability_status", "veteran_status"]
SMALLEST_GROUP = 5
NO_ANSWER = "Not answered"

DEFAULT_QUESTIONS: list[dict[str, Any]] = [
    {
        "key": "gender",
        "label": "How do you describe your gender?",
        "options": ["Woman", "Man", "Non-binary", "I describe it another way"],
    },
    {
        "key": "disability_status",
        "label": "Do you consider yourself to have a disability?",
        "options": ["Yes", "No"],
    },
]


class EeoQuestion(BaseModel):
    key: Dimension
    label: str = Field(min_length=3, max_length=200)
    options: list[str] = Field(min_length=2, max_length=20)

    @field_validator("options")
    @classmethod
    def _clean(cls, value: list[str]) -> list[str]:
        cleaned = [o.strip() for o in value if o.strip()]
        if len(cleaned) < 2 or len(set(cleaned)) != len(cleaned):
            raise ValueError("Give at least two different answers.")
        if any(len(o) > 100 for o in cleaned):
            raise ValueError("Keep each answer under 100 characters.")
        return cleaned


class EeoSurveySettings(BaseModel):
    enabled: bool
    intro: str | None = Field(default=None, max_length=1000)
    questions: list[EeoQuestion] = Field(max_length=4)

    @field_validator("questions")
    @classmethod
    def _distinct(cls, value: list[EeoQuestion]) -> list[EeoQuestion]:
        if len({q.key for q in value}) != len(value):
            raise ValueError("Ask each question once.")
        return value


class PublicEeoSurvey(BaseModel):
    intro: str | None
    questions: list[EeoQuestion]


class EeoSurveyAnswers(BaseModel):
    token: str = Field(min_length=20, max_length=200)
    declined: bool = False
    answers: dict[str, str] = Field(default_factory=dict)


@router.get("/settings/eeo-survey", response_model=EeoSurveySettings)
async def survey_settings(conn: Tx, caller: Caller, admin: Admin) -> EeoSurveySettings:
    row = await (await conn.execute("select * from eeo_setting")).fetchone()
    if row is None:
        return EeoSurveySettings(
            enabled=False, intro=None, questions=[EeoQuestion(**q) for q in DEFAULT_QUESTIONS]
        )
    return EeoSurveySettings(
        enabled=row["enabled"],
        intro=row["intro"],
        questions=[EeoQuestion(**q) for q in row["questions"]],
    )


@router.put("/settings/eeo-survey", response_model=EeoSurveySettings)
async def save_survey(
    body: EeoSurveySettings, conn: Tx, caller: Caller, admin: Admin
) -> EeoSurveySettings:
    if body.enabled and not body.questions:
        raise HTTPException(422, "Ask at least one question, or leave the survey off.")
    await conn.execute(
        "insert into eeo_setting (org_id, enabled, intro, questions, updated_by)"
        " values (%s,%s,%s,%s,%s) on conflict (org_id) do update set enabled = excluded.enabled,"
        " intro = excluded.intro, questions = excluded.questions, updated_by = excluded.updated_by",
        (
            caller.org_id,
            body.enabled,
            (body.intro or "").strip() or None,
            Jsonb([q.model_dump() for q in body.questions]),
            caller.user_id,
        ),
    )
    return await survey_settings(conn, caller, admin)


@router.get("/careers/{slug}/eeo-survey", response_model=PublicEeoSurvey | None)
async def public_survey(slug: str) -> PublicEeoSurvey | None:
    async with unscoped_tx() as conn:
        org = await (
            await conn.execute("select * from careers_organization(%s)", (slug,))
        ).fetchone()
        if org is None:
            raise HTTPException(404, "No such careers site.")
        row = await (
            await conn.execute("select * from careers_eeo_survey(%s)", (org["org_id"],))
        ).fetchone()
    if row is None:
        return None
    return PublicEeoSurvey(
        intro=row["intro"], questions=[EeoQuestion(**q) for q in row["questions"]]
    )


@router.post("/careers/eeo-survey", status_code=204)
async def answer_survey(body: EeoSurveyAnswers) -> None:
    async with unscoped_tx() as conn:
        try:
            await conn.execute(
                "select careers_eeo_submit(%s, %s, %s)",
                (token_hash(body.token), body.declined, Jsonb(body.answers)),
            )
        except psycopg.errors.RestrictViolation:
            raise HTTPException(410, "This survey link has been used or has run out.") from None
        except psycopg.errors.CheckViolation:
            raise HTTPException(422, "Choose one of the answers offered.") from None


# ---------------------------------------------------------------------------
# The report
# ---------------------------------------------------------------------------


class EeoGroupRow(BaseModel):
    group: str
    # None when the group is under five: shown as "fewer than 5".
    applied: int | None
    interviewed: int | None
    offered: int | None
    hired: int | None
    suppressed: bool


class EeoDimension(BaseModel):
    key: Dimension
    label: str
    groups: list[EeoGroupRow]


class DiversityReport(BaseModel):
    total_applications: int
    answered: int
    declined: int
    smallest_group: int = SMALLEST_GROUP
    dimensions: list[EeoDimension]


def _hide(count: int) -> int | None:
    return count if count >= SMALLEST_GROUP else None


@router.get("/diversity/report", response_model=DiversityReport)
async def diversity_report(
    conn: Tx,
    session: Session,
    caller: Caller,
    job_id: uuid.UUID | None = None,
    since: dt.date | None = None,
    until: dt.date | None = None,
) -> DiversityReport:
    if not session.can_view_eeo:
        raise HTTPException(
            403,
            "The diversity report is for people given access to equal"
            " opportunity data, under Settings → Team.",
        )
    rows = await (
        await conn.execute(
            """
            select a.id, a.status::text as status, e.declined,
                   e.gender, e.ethnicity, e.disability_status, e.veteran_status,
                   (e.application_id is not null) as answered,
                   exists (select 1 from interview i where i.application_id = a.id
                            and i.status not in ('cancelled')) as interviewed,
                   exists (select 1 from offer o where o.application_id = a.id
                            and o.status in ('extended', 'accepted', 'declined')) as offered
              from application a
              left join eeo_response e on e.application_id = a.id
             where not a.is_prospect
               and (%(job)s::uuid is null or a.job_id = %(job)s::uuid)
               and (%(since)s::date is null or a.applied_at >= %(since)s::date)
               and (%(until)s::date is null or a.applied_at < %(until)s::date + 1)
            """,
            {"job": job_id, "since": since, "until": until},
        )
    ).fetchall()
    setting = await (
        await conn.execute("select questions from eeo_setting where org_id = %s", (caller.org_id,))
    ).fetchone()
    questions = [EeoQuestion(**q) for q in (setting["questions"] if setting else DEFAULT_QUESTIONS)]
    dimensions = []
    for question in questions:
        key = question.key
        counts: dict[str, list[int]] = {}
        for row in rows:
            group = (row[key] if row["answered"] and not row["declined"] else None) or NO_ANSWER
            c = counts.setdefault(group, [0, 0, 0, 0])
            c[0] += 1
            c[1] += int(row["interviewed"])
            c[2] += int(row["offered"])
            c[3] += int(row["status"] == "hired")
        order = [*question.options, "Prefer not to say", NO_ANSWER]
        groups = []
        for group in sorted(counts, key=lambda g: order.index(g) if g in order else len(order)):
            applied, interviewed, offered, hired = counts[group]
            small = applied < SMALLEST_GROUP
            groups.append(
                EeoGroupRow(
                    group=group,
                    suppressed=small,
                    applied=None if small else applied,
                    interviewed=None if small else _hide(interviewed) if interviewed else 0,
                    offered=None if small else _hide(offered) if offered else 0,
                    hired=None if small else _hide(hired) if hired else 0,
                )
            )
        dimensions.append(EeoDimension(key=key, label=question.label, groups=groups))
    return DiversityReport(
        total_applications=len(rows),
        answered=sum(1 for r in rows if r["answered"] and not r["declined"]),
        declined=sum(1 for r in rows if r["declined"]),
        dimensions=dimensions,
    )
