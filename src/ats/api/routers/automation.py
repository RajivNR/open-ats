"""Follow-up automation rules, their run log, and the follow-ups they create.

Migration 0042 holds the behaviour: which events a rule acts on, the checks
repeated at the moment it acts, and who may see what. This router lets an
administrator configure rules and lets each person work through the follow-ups
assigned to them.
"""

from __future__ import annotations

import datetime as dt
import re
import uuid
from typing import Annotated, Literal

import psycopg
from fastapi import APIRouter, Depends, HTTPException
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field, model_validator

from ats.api.deps import Caller, Tx, require_role
from ats.core.auth import SessionContext

router = APIRouter(prefix="/automation", tags=["automation"])
tasks = APIRouter(prefix="/tasks", tags=["automation"])
Admin = Annotated[SessionContext, Depends(require_role("owner", "admin"))]

Trigger = Literal[
    "application_received",
    "stage_entered",
    "stage_idle",
    "application_rejected",
    "feedback_overdue",
    "requirement_missed",
]
Action = Literal["email_candidate", "follow_up_task"]
Assignee = Literal["job_owner", "hiring_manager", "job_recruiter", "interviewer"]
StageKind = Literal[
    "lead", "applied", "review", "screen", "assessment", "interview", "offer", "hired", "archived"
]

# What automation can fill into a template. Anything else in {{ }} stops the send.
EMAIL_PLACEHOLDERS = ("candidate_first_name", "candidate_name", "job_title", "organization_name")
TASK_PLACEHOLDERS = ("candidate_name", "job_title")
_PLACEHOLDER = re.compile(r"\{\{([^}]*)\}\}")


ConditionField = Literal[
    "source", "department", "location", "tag", "prospect", "candidate_field", "job_field"
]


class Condition(BaseModel):
    """One thing that must hold when the rule acts (0131). Text compares ignore case."""

    field: ConditionField
    op: Literal["is", "is_not"] = "is"
    value: str = Field(min_length=1, max_length=200)
    # The custom field's key, for candidate_field and job_field.
    key: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9_]{0,39}$")

    @model_validator(mode="after")
    def _keyed(self) -> Condition:
        self.value = self.value.strip()
        if not self.value:
            raise ValueError("a condition needs a value")
        if (self.field in ("candidate_field", "job_field")) != (self.key is not None):
            raise ValueError("a custom field condition names the field, and only it does")
        if self.field == "prospect" and self.value not in ("true", "false"):
            raise ValueError("prospect is true or false")
        return self


def _check_step(
    trigger: str,
    action: str,
    template_id: uuid.UUID | None,
    assignee: str | None,
    task_title: str | None,
) -> str | None:
    """Validate one step (the main one or "otherwise"); returns the cleaned task title."""
    if action == "email_candidate":
        if template_id is None or assignee or task_title:
            raise ValueError("an email rule needs a template and no task fields")
        if trigger == "feedback_overdue":
            raise ValueError("overdue feedback reminds the interviewer, never the candidate")
        if trigger == "requirement_missed":
            # The careers site promises a person reviews every rejection. A
            # message about a missed requirement is that person's to write.
            raise ValueError(
                "a missed requirement is reviewed by a person; automation never writes "
                "to the candidate about it"
            )
        return None
    title = (task_title or "").strip()
    if assignee is None or not title or template_id is not None:
        raise ValueError("a follow-up rule needs an assignee and a task title")
    if (assignee == "interviewer") != (trigger == "feedback_overdue"):
        raise ValueError("the interviewer is the assignee exactly for overdue feedback")
    unknown = {m.strip() for m in _PLACEHOLDER.findall(title)} - set(TASK_PLACEHOLDERS)
    if unknown:
        raise ValueError(f"task titles cannot use {', '.join(sorted(unknown))}")
    return title


class RuleFields(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    trigger: Trigger
    job_id: uuid.UUID | None = None
    stage_kind: StageKind | None = None
    idle_days: int | None = Field(default=None, ge=1, le=365)
    overdue_hours: int | None = Field(default=None, ge=1, le=720)
    action: Action
    delay_minutes: int = Field(default=0, ge=0, le=43200)
    template_id: uuid.UUID | None = None
    assignee: Assignee | None = None
    task_title: str | None = Field(default=None, max_length=200)
    # Only when all of these hold; otherwise take the "otherwise" step, or skip.
    conditions: list[Condition] = Field(default_factory=list, max_length=10)
    else_action: Action | None = None
    else_template_id: uuid.UUID | None = None
    else_assignee: Assignee | None = None
    else_task_title: str | None = Field(default=None, max_length=200)

    @model_validator(mode="after")
    def _coherent(self) -> RuleFields:
        self.name = self.name.strip()
        if not self.name:
            raise ValueError("name must not be blank")
        if (self.trigger == "stage_idle") != (self.idle_days is not None):
            raise ValueError("idle_days is required for stage_idle, and only for it")
        if (self.trigger == "feedback_overdue") != (self.overdue_hours is not None):
            raise ValueError("overdue_hours is required for feedback_overdue, and only for it")
        if self.stage_kind and self.trigger not in ("stage_entered", "stage_idle"):
            raise ValueError("stage_kind applies only to stage triggers")
        self.task_title = _check_step(
            self.trigger, self.action, self.template_id, self.assignee, self.task_title
        )
        if self.else_action is None:
            if self.else_template_id or self.else_assignee or self.else_task_title:
                raise ValueError("choose what the otherwise step does")
        else:
            if not self.conditions:
                raise ValueError("an otherwise step needs conditions to be otherwise to")
            self.else_task_title = _check_step(
                self.trigger,
                self.else_action,
                self.else_template_id,
                self.else_assignee,
                self.else_task_title,
            )
        return self


class Rule(BaseModel):
    id: uuid.UUID
    name: str
    trigger: Trigger
    job_id: uuid.UUID | None
    job_title: str | None
    stage_kind: StageKind | None
    idle_days: int | None
    overdue_hours: int | None
    action: Action
    delay_minutes: int
    template_id: uuid.UUID | None
    template_name: str | None
    assignee: Assignee | None
    task_title: str | None
    conditions: list[Condition]
    else_action: Action | None
    else_template_id: uuid.UUID | None
    else_template_name: str | None
    else_assignee: Assignee | None
    else_task_title: str | None
    is_active: bool
    activated_at: dt.datetime | None
    activated_by_name: str | None
    scheduled: int
    done: int
    skipped: int
    cancelled: int


class RuleAction(BaseModel):
    action: Literal["activate", "deactivate"]


class RunRow(BaseModel):
    id: uuid.UUID
    rule_id: uuid.UUID
    rule_name: str
    branch: Literal["main", "otherwise", "none"] | None
    candidate_id: uuid.UUID
    candidate_name: str | None
    job_title: str
    status: Literal["scheduled", "done", "skipped", "cancelled"]
    outcome: str | None
    event_at: dt.datetime
    due_at: dt.datetime
    finished_at: dt.datetime | None
    message_id: uuid.UUID | None
    task_id: uuid.UUID | None


class TestRequest(BaseModel):
    """An application, or a candidate whose application to use (the rule's job first)."""

    application_id: uuid.UUID | None = None
    candidate_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def _one(self) -> TestRequest:
        if (self.application_id is None) == (self.candidate_id is None):
            raise ValueError("give an application or a candidate")
        return self


class TestResult(BaseModel):
    """What running the rule on this application would do now. Nothing was done."""

    status: Literal["done", "skipped", "cancelled", "scheduled"]
    branch: Literal["main", "otherwise", "none"] | None
    outcome: str | None
    recipient: str | None
    subject: str | None
    body: str | None
    task_title: str | None
    assignee_name: str | None
    application_id: uuid.UUID
    job_title: str
    notes: list[str]


class ProcessResult(BaseModel):
    done: int
    skipped: int
    cancelled: int


_RULE_SELECT = """
    select r.id, r.name, r.trigger::text as trigger, r.job_id, j.title as job_title,
           r.stage_kind::text as stage_kind, r.idle_days, r.overdue_hours,
           r.action::text as action, r.delay_minutes, r.template_id, t.name as template_name,
           r.assignee::text as assignee, r.task_title, r.conditions,
           r.else_action::text as else_action, r.else_template_id,
           et.name as else_template_name, r.else_assignee::text as else_assignee,
           r.else_task_title, r.is_active, r.activated_at,
           u.full_name as activated_by_name,
           count(x.id) filter (where x.status = 'scheduled') as scheduled,
           count(x.id) filter (where x.status = 'done') as done,
           count(x.id) filter (where x.status = 'skipped') as skipped,
           count(x.id) filter (where x.status = 'cancelled') as cancelled
      from automation_rule r
      left join job j on j.id = r.job_id
      left join email_template t on t.id = r.template_id
      left join email_template et on et.id = r.else_template_id
      left join app_user u on u.id = r.activated_by
      left join automation_run x on x.rule_id = r.id
"""
_RULE_GROUP = " group by r.id, j.title, t.name, et.name, u.full_name"


async def _rule(conn: Tx, rule_id: uuid.UUID) -> Rule:
    row = await (
        await conn.execute(_RULE_SELECT + " where r.id = %s" + _RULE_GROUP, (rule_id,))
    ).fetchone()
    if row is None:
        raise HTTPException(404, "No such automation rule.")
    return Rule(**row)


def _refusal(exc: psycopg.Error) -> HTTPException:
    text = str(exc).split("\n")[0]
    if "Switch the rule off" in text:
        return HTTPException(409, "Switch the rule off before changing what it does.")
    if isinstance(exc, psycopg.errors.UniqueViolation):
        return HTTPException(409, "A rule with that name already exists.")
    if isinstance(exc, psycopg.errors.ForeignKeyViolation):
        return HTTPException(422, "The job or template does not exist in this organization.")
    if isinstance(exc, psycopg.errors.InsufficientPrivilege):
        return HTTPException(403, "Only an owner or administrator can configure automation.")
    return HTTPException(422, text)


async def _check_references(conn: Tx, body: RuleFields) -> None:
    if body.job_id is not None:
        job = await (
            await conn.execute("select 1 from job where id = %s", (body.job_id,))
        ).fetchone()
        if job is None:
            raise HTTPException(422, "No such job.")
    for template_id in (body.template_id, body.else_template_id):
        if template_id is None:
            continue
        tpl = await (
            await conn.execute("select 1 from email_template where id = %s", (template_id,))
        ).fetchone()
        if tpl is None:
            raise HTTPException(422, "No such email template.")


def _conditions(body: RuleFields) -> Jsonb:
    return Jsonb([c.model_dump(exclude_none=True) for c in body.conditions])


@router.get("/rules", response_model=list[Rule])
async def list_rules(conn: Tx, caller: Caller, admin: Admin) -> list[Rule]:
    rows = await (
        await conn.execute(_RULE_SELECT + _RULE_GROUP + " order by r.is_active desc, r.name")
    ).fetchall()
    return [Rule(**row) for row in rows]


@router.post("/rules", response_model=Rule, status_code=201)
async def create_rule(body: RuleFields, conn: Tx, caller: Caller, admin: Admin) -> Rule:
    """Created switched off. Nothing happens until an administrator activates it."""
    await _check_references(conn, body)
    try:
        async with conn.transaction():
            row = await (
                await conn.execute(
                    """
                    insert into automation_rule (org_id, name, trigger, job_id, stage_kind,
                        idle_days, overdue_hours, action, delay_minutes, template_id, assignee,
                        task_title, conditions, else_action, else_template_id, else_assignee,
                        else_task_title, created_by)
                    values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                    returning id
                    """,
                    (
                        caller.org_id,
                        body.name,
                        body.trigger,
                        body.job_id,
                        body.stage_kind,
                        body.idle_days,
                        body.overdue_hours,
                        body.action,
                        body.delay_minutes,
                        body.template_id,
                        body.assignee,
                        body.task_title,
                        _conditions(body),
                        body.else_action,
                        body.else_template_id,
                        body.else_assignee,
                        body.else_task_title,
                        caller.user_id,
                    ),
                )
            ).fetchone()
    except psycopg.Error as exc:
        raise _refusal(exc) from None
    assert row is not None
    return await _rule(conn, row["id"])


@router.put("/rules/{rule_id}", response_model=Rule)
async def edit_rule(
    rule_id: uuid.UUID, body: RuleFields, conn: Tx, caller: Caller, admin: Admin
) -> Rule:
    await _rule(conn, rule_id)
    await _check_references(conn, body)
    try:
        async with conn.transaction():
            await conn.execute(
                """
                update automation_rule
                   set name=%s, trigger=%s, job_id=%s, stage_kind=%s, idle_days=%s,
                       overdue_hours=%s, action=%s, delay_minutes=%s, template_id=%s,
                       assignee=%s, task_title=%s, conditions=%s, else_action=%s,
                       else_template_id=%s, else_assignee=%s, else_task_title=%s
                 where id=%s
                """,
                (
                    body.name,
                    body.trigger,
                    body.job_id,
                    body.stage_kind,
                    body.idle_days,
                    body.overdue_hours,
                    body.action,
                    body.delay_minutes,
                    body.template_id,
                    body.assignee,
                    body.task_title,
                    _conditions(body),
                    body.else_action,
                    body.else_template_id,
                    body.else_assignee,
                    body.else_task_title,
                    rule_id,
                ),
            )
    except psycopg.Error as exc:
        raise _refusal(exc) from None
    return await _rule(conn, rule_id)


@router.post("/rules/{rule_id}/actions", response_model=Rule)
async def rule_action(
    rule_id: uuid.UUID, body: RuleAction, conn: Tx, caller: Caller, admin: Admin
) -> Rule:
    """Activation is signed by the caller, and acts only on events from now on."""
    current = await _rule(conn, rule_id)
    if body.action == "activate" and not current.is_active:
        for template_id in (current.template_id, current.else_template_id):
            if template_id is None:
                continue
            tpl = await (
                await conn.execute(
                    "select subject, body_md, is_active from email_template where id = %s",
                    (template_id,),
                )
            ).fetchone()
            if tpl is None or not tpl["is_active"]:
                raise HTTPException(409, "The email template is missing or inactive.")
            used = {m.strip() for m in _PLACEHOLDER.findall(f"{tpl['subject']} {tpl['body_md']}")}
            unknown = used - set(EMAIL_PLACEHOLDERS)
            if unknown:
                raise HTTPException(
                    409,
                    f"The template uses {', '.join('{{' + u + '}}' for u in sorted(unknown))},"
                    " which automation cannot fill in.",
                )
    try:
        async with conn.transaction():
            await conn.execute(
                "update automation_rule set is_active = %s where id = %s",
                (body.action == "activate", rule_id),
            )
    except psycopg.Error as exc:
        raise _refusal(exc) from None
    return await _rule(conn, rule_id)


_RUN_SELECT = """
    select x.id, x.rule_id, r.name as rule_name, x.branch, a.candidate_id,
           nullif(trim(concat_ws(' ', c.first_name, c.last_name)), '') as candidate_name,
           j.title as job_title, x.status::text as status, x.outcome, x.event_at,
           x.due_at, x.finished_at, x.message_id, x.task_id
      from automation_run x
      join automation_rule r on r.id = x.rule_id
      join application a on a.id = x.application_id
      join candidate c on c.id = canonical_candidate(a.candidate_id)
      join job j on j.id = a.job_id
"""


@router.get("/rules/{rule_id}/runs", response_model=list[RunRow])
async def rule_runs(rule_id: uuid.UUID, conn: Tx, caller: Caller, admin: Admin) -> list[RunRow]:
    """What the rule did, and for everything it did not do, why."""
    await _rule(conn, rule_id)
    rows = await (
        await conn.execute(
            _RUN_SELECT + " where x.rule_id = %s order by x.created_at desc limit 200",
            (rule_id,),
        )
    ).fetchall()
    return [RunRow(**row) for row in rows]


@router.get("/runs", response_model=list[RunRow])
async def all_runs(
    conn: Tx,
    caller: Caller,
    admin: Admin,
    status: Literal["scheduled", "done", "skipped", "cancelled"] | None = None,
    limit: int = 100,
) -> list[RunRow]:
    """Run history across every rule, newest first: what waits, what ran, what was skipped."""
    limit = max(1, min(limit, 500))
    where, params = "", []
    if status:
        where = " where x.status = %s::automation_run_status"
        params.append(status)
    rows = await (
        await conn.execute(
            _RUN_SELECT + where + " order by x.created_at desc limit %s", (*params, limit)
        )
    ).fetchall()
    return [RunRow(**row) for row in rows]


@router.post("/rules/{rule_id}/test", response_model=TestResult)
async def test_rule(
    rule_id: uuid.UUID, body: TestRequest, conn: Tx, caller: Caller, admin: Admin
) -> TestResult:
    """Run the rule on one application through the real path, then undo it.

    Says which branch it would take and what it would send or create, or why it
    would skip. No email is queued, no follow-up made and no run recorded.
    """
    rule = await _rule(conn, rule_id)
    application_id = body.application_id
    if application_id is None:
        picked = await (
            await conn.execute(
                """
                select a.id from application a
                 where a.candidate_id = any(candidate_family(%s))
                 order by (a.job_id = %s) desc nulls last, (a.status = 'active') desc,
                          a.applied_at desc
                 limit 1
                """,
                (body.candidate_id, rule.job_id),
            )
        ).fetchone()
        if picked is None:
            raise HTTPException(404, "That candidate has no applications to test on.")
        application_id = picked["id"]
    app = await (
        await conn.execute(
            """
            select a.job_id, j.title, s.kind::text as stage_kind
              from application a join job j on j.id = a.job_id
              left join job_stage s on s.id = a.current_stage_id
             where a.id = %s
            """,
            (application_id,),
        )
    ).fetchone()
    if app is None:
        raise HTTPException(404, "No such application.")
    notes = []
    if rule.job_id is not None and rule.job_id != app["job_id"]:
        notes.append(f"This rule only watches {rule.job_title}; tested here anyway.")
    if rule.stage_kind and rule.stage_kind != app["stage_kind"]:
        notes.append(f"This rule watches {rule.stage_kind} stages; the application is not in one.")
    if rule.delay_minutes:
        notes.append(f"For real, it waits {rule.delay_minutes} minutes after the event.")
    if not rule.is_active:
        notes.append("The rule is off; tested as if you had switched it on.")
    try:
        async with conn.transaction():
            row = await (
                await conn.execute(
                    "select * from automation_test(%s, %s)", (rule_id, application_id)
                )
            ).fetchone()
    except psycopg.Error as exc:
        raise _refusal(exc) from None
    assert row is not None
    return TestResult(**row, application_id=application_id, job_title=app["title"], notes=notes)


@router.post("/run", response_model=ProcessResult)
async def run_now(conn: Tx, caller: Caller, admin: Admin) -> ProcessResult:
    """Schedule and run whatever is due in this organization, without waiting for the worker.

    Emails are queued here and delivered by the worker, as every message is.
    """
    row = await (await conn.execute("select * from automation_process_mine()")).fetchone()
    assert row is not None
    return ProcessResult(**row)


# ---------------------------------------------------------------------------
# Follow-ups
# ---------------------------------------------------------------------------


class Task(BaseModel):
    id: uuid.UUID
    title: str
    due_at: dt.datetime
    completed_at: dt.datetime | None
    application_id: uuid.UUID
    candidate_id: uuid.UUID
    candidate_name: str | None
    job_id: uuid.UUID
    job_title: str
    rule_name: str | None


@tasks.get("", response_model=list[Task])
async def my_tasks(conn: Tx, caller: Caller, state: Literal["open", "done"] = "open") -> list[Task]:
    """Follow-ups assigned to the caller, the most overdue first."""
    rows = await (
        await conn.execute(
            f"""
            select t.id, t.title, t.due_at, t.completed_at, t.application_id,
                   canonical_candidate(a.candidate_id) as candidate_id,
                   nullif(trim(concat_ws(' ', c.first_name, c.last_name)), '') as candidate_name,
                   a.job_id, j.title as job_title, r.name as rule_name
              from follow_up_task t
              join application a on a.id = t.application_id
              join candidate c on c.id = canonical_candidate(a.candidate_id)
              join job j on j.id = a.job_id
              left join automation_rule r on r.id = t.rule_id
             where t.assignee_id = %s
               and t.completed_at is {"null" if state == "open" else "not null"}
             order by {"t.due_at, t.id" if state == "open" else "t.completed_at desc, t.id"}
             limit 200
            """,
            (caller.user_id,),
        )
    ).fetchall()
    return [Task(**row) for row in rows]


@tasks.post("/{task_id}/complete", response_model=Task)
async def complete_task(task_id: uuid.UUID, conn: Tx, caller: Caller) -> Task:
    row = await (
        await conn.execute(
            "update follow_up_task set completed_at = now(), completed_by = %s"
            " where id = %s and assignee_id = %s and completed_at is null returning id",
            (caller.user_id, task_id, caller.user_id),
        )
    ).fetchone()
    if row is None:
        raise HTTPException(404, "No open follow-up of yours with that id.")
    done = [t for t in await my_tasks(conn, caller, state="done") if t.id == task_id]
    return done[0]
