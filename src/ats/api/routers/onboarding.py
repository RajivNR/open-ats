"""Getting a new hire ready to start (migration 0095).

An accepted offer, accepted by the team or signed by the candidate, starts
it: the start date from the offer, and the organization's checklist copied
for this person, the team's items to the job's recruiter. The new hire sees
their own items, the first-day details and the welcome in their portal. The
team is reminded a week and a day before the start, and the HR system hears
through the onboarding.started webhook or takes the list as a spreadsheet.
"""

from __future__ import annotations

import csv
import datetime as dt
import io
import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field

from ats.api.deps import Caller, Tx, require_role
from ats.core.auth import SessionContext
from ats.core.email_config import site_address

router = APIRouter(tags=["onboarding"])
Manager = Annotated[SessionContext, Depends(require_role("owner", "admin", "recruiter"))]


class StarterTask(BaseModel):
    id: uuid.UUID
    title: str
    for_candidate: bool
    assignee_id: uuid.UUID | None
    assignee_name: str | None
    due_date: dt.date | None
    done_at: dt.datetime | None
    done_by_name: str | None
    done_by_candidate: bool


class Starter(BaseModel):
    id: uuid.UUID
    application_id: uuid.UUID
    candidate_id: uuid.UUID
    name: str | None
    email: str | None
    job_title: str
    start_date: dt.date | None
    status: str
    first_day_notes: str | None
    welcome_note: str | None
    done: int
    total: int
    # Team items past their due date and not done.
    late: int
    tasks: list[StarterTask]
    can_manage: bool


class StarterPatch(BaseModel):
    start_date: dt.date | None = None
    first_day_notes: str | None = Field(default=None, max_length=4000)
    welcome_note: str | None = Field(default=None, max_length=4000)
    status: Literal["preparing", "started", "cancelled"] | None = None


class TaskPatch(BaseModel):
    done: bool | None = None
    assignee_id: uuid.UUID | None = None
    due_date: dt.date | None = None
    title: str | None = Field(default=None, min_length=1, max_length=200)


class NewTask(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    for_candidate: bool = False
    assignee_id: uuid.UUID | None = None
    due_date: dt.date | None = None


STARTERS = """
select b.id, b.application_id, canonical_candidate(a.candidate_id) as candidate_id,
       nullif(btrim(concat_ws(' ', coalesce(c.preferred_name, c.first_name), c.last_name)), '')
         as name,
       (select e.email::text from candidate_email e
         where e.candidate_id = any(candidate_family(a.candidate_id))
         order by e.is_primary desc, e.created_at limit 1) as email,
       j.title as job_title, b.start_date, b.status, b.first_day_notes, b.welcome_note,
       can_manage_job(a.job_id) as can_manage
  from onboarding b
  join application a on a.id = b.application_id
  join job j on j.id = a.job_id
  join candidate c on c.id = canonical_candidate(a.candidate_id)
"""


async def _starters(conn: Tx, where: str, params: tuple[object, ...]) -> list[Starter]:
    rows = await (
        await conn.execute(STARTERS + where + " order by b.start_date nulls last, b.created_at",
                           params)  # noqa: S608 - constants
    ).fetchall()
    found: list[Starter] = []
    today = dt.date.today()
    for row in rows:
        tasks = [
            StarterTask(**t)
            for t in await (
                await conn.execute(
                    """
                    select t.id, t.title, t.for_candidate, t.assignee_id,
                           u.full_name as assignee_name, t.due_date, t.done_at,
                           d.full_name as done_by_name, t.done_by_candidate
                      from onboarding_task t
                      left join app_user u on u.id = t.assignee_id
                      left join app_user d on d.id = t.done_by
                     where t.onboarding_id = %s order by t.position, t.id
                    """,
                    (row["id"],),
                )
            ).fetchall()
        ]
        found.append(Starter(
            **row,
            done=sum(1 for t in tasks if t.done_at),
            total=len(tasks),
            late=sum(1 for t in tasks if not t.done_at and not t.for_candidate
                     and t.due_date and t.due_date < today),
            tasks=tasks,
        ))
    return found


async def _one(conn: Tx, onboarding_id: uuid.UUID) -> Starter:
    found = await _starters(conn, " where b.id = %s", (onboarding_id,))
    if not found:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such new starter.")
    return found[0]


async def _managed(conn: Tx, onboarding_id: uuid.UUID) -> Starter:
    starter = await _one(conn, onboarding_id)
    if not starter.can_manage:
        raise HTTPException(403, "Getting this person ready is for whoever manages the job.")
    return starter


@router.get("/onboarding", response_model=list[Starter])
async def starters(conn: Tx, caller: Caller, include_past: bool = False) -> list[Starter]:
    """New starters being prepared, soonest first; with include_past, those who started too."""
    if include_past:
        return await _starters(conn, "", ())
    return await _starters(conn, " where b.status = 'preparing'", ())


@router.get("/applications/{application_id}/onboarding", response_model=Starter | None)
async def starter_for(application_id: uuid.UUID, conn: Tx, caller: Caller) -> Starter | None:
    found = await _starters(conn, " where b.application_id = %s", (application_id,))
    return found[0] if found else None


@router.patch("/onboarding/{onboarding_id}", response_model=Starter)
async def change_starter(
    onboarding_id: uuid.UUID, body: StarterPatch, conn: Tx, caller: Caller
) -> Starter:
    await _managed(conn, onboarding_id)
    supplied = body.model_dump(exclude_unset=True)
    for key in ("first_day_notes", "welcome_note"):
        if key in supplied:
            supplied[key] = (supplied[key] or "").strip() or None
    if supplied:
        assignments = ", ".join(f"{name} = %s" for name in supplied)
        await conn.execute(
            f"update onboarding set {assignments}, updated_at = now() where id = %s",  # noqa: S608
            [*supplied.values(), onboarding_id],
        )
        if "start_date" in supplied and supplied["start_date"]:
            # A new date moves the reminders with it.
            await conn.execute(
                "update onboarding set reminded_week_at = null, reminded_day_at = null"
                " where id = %s",
                (onboarding_id,),
            )
    return await _one(conn, onboarding_id)


@router.patch("/onboarding/{onboarding_id}/tasks/{task_id}", response_model=Starter)
async def change_task(
    onboarding_id: uuid.UUID, task_id: uuid.UUID, body: TaskPatch, conn: Tx, caller: Caller
) -> Starter:
    await _managed(conn, onboarding_id)
    supplied = body.model_dump(exclude_unset=True)
    sets: list[str] = []
    params: list[object] = []
    if "done" in supplied:
        sets.append("done_at = case when %s then coalesce(done_at, now()) end")
        sets.append("done_by = case when %s then coalesce(done_by, %s) end")
        sets.append("done_by_candidate = case when %s then done_by_candidate else false end")
        params += [body.done, body.done, caller.user_id, body.done]
    for key in ("assignee_id", "due_date", "title"):
        if key in supplied:
            sets.append(f"{key} = %s")
            params.append(supplied[key].strip() if key == "title" else supplied[key])
    if sets:
        updated = await (
            await conn.execute(
                f"update onboarding_task set {', '.join(sets)}"  # noqa: S608
                " where id = %s and onboarding_id = %s returning id",
                [*params, task_id, onboarding_id],
            )
        ).fetchone()
        if updated is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "No such item.")
    return await _one(conn, onboarding_id)


@router.post("/onboarding/{onboarding_id}/tasks", response_model=Starter, status_code=201)
async def add_task(
    onboarding_id: uuid.UUID, body: NewTask, conn: Tx, caller: Caller
) -> Starter:
    await _managed(conn, onboarding_id)
    await conn.execute(
        """
        insert into onboarding_task (org_id, onboarding_id, position, title, for_candidate,
                                     assignee_id, due_date)
        select current_org_id(), %s, coalesce(max(position), 0) + 1, %s, %s, %s, %s
          from onboarding_task where onboarding_id = %s
        """,
        (onboarding_id, body.title.strip(), body.for_candidate,
         None if body.for_candidate else body.assignee_id, body.due_date, onboarding_id),
    )
    return await _one(conn, onboarding_id)


@router.delete("/onboarding/{onboarding_id}/tasks/{task_id}", response_model=Starter)
async def remove_task(
    onboarding_id: uuid.UUID, task_id: uuid.UUID, conn: Tx, caller: Caller
) -> Starter:
    await _managed(conn, onboarding_id)
    await conn.execute(
        "delete from onboarding_task where id = %s and onboarding_id = %s", (task_id, onboarding_id)
    )
    return await _one(conn, onboarding_id)


@router.get("/onboarding/export.csv")
async def export_starters(conn: Tx, caller: Caller, manager: Manager) -> Response:
    """Everyone being prepared, for the HR system: who, what role, when, on
    what terms. Recorded in the audit log."""
    found = await _starters(conn, " where b.status = 'preparing'", ())
    terms = {
        row["id"]: row
        for row in await (
            await conn.execute(
                "select b.id, o.base_salary, o.currency::text as currency,"
                " o.pay_interval::text as pay_interval, o.bonus, o.equity"
                " from onboarding b left join offer o on o.id = b.offer_id"
                " where b.id = any(%s)",
                ([s.id for s in found],),
            )
        ).fetchall()
    }
    await conn.execute("select record_onboarding_export(%s)", ([s.id for s in found],))
    base = site_address()
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["Name", "Email", "Job", "Start date", "Base pay", "Currency", "Per",
                     "Bonus", "Equity", "Checklist done", "Profile"])
    for starter in found:
        pay = terms.get(starter.id, {})
        writer.writerow([
            _cell(starter.name), _cell(starter.email), _cell(starter.job_title),
            starter.start_date.isoformat() if starter.start_date else "",
            pay.get("base_salary") or "", pay.get("currency") or "", pay.get("pay_interval") or "",
            pay.get("bonus") or "", _cell(pay.get("equity")),
            f"{starter.done}/{starter.total}",
            f"{base}/candidates/{starter.candidate_id}" if base else str(starter.candidate_id),
        ])
    return Response(
        content="﻿" + out.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="new-starters.csv"'},
    )


def _cell(value: object) -> str:
    """A value a spreadsheet will not run as a formula."""
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text
