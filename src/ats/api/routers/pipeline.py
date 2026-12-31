"""The pipeline board and the dispositions that move it.

These four endpoints are the spine's whole surface. Everything the product
claims about reporting and about AI oversight follows from decisions being
recorded here rather than from a status column being set somewhere.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import APIRouter, HTTPException, Query, status
from psycopg.rows import DictRow
from pydantic import BaseModel, Field

from ats.api.deps import Caller, Tx
from ats.api.routers.analytics import STALLED_DAYS
from ats.api.routers.tags import TagChip
from ats.core import decisions
from ats.core.decisions import DecisionRefused, DecisionType

router = APIRouter(prefix="/jobs", tags=["pipeline"])


class StageColumn(BaseModel):
    job_stage_id: uuid.UUID
    stage_name: str
    stage_position: int
    is_terminal: bool
    applications: int
    avg_days_in_stage: float | None
    oldest_days_in_stage: float | None


class BoardCard(BaseModel):
    application_id: uuid.UUID
    candidate_id: uuid.UUID
    candidate_name: str | None
    job_stage_id: uuid.UUID | None
    days_in_stage: float | None
    applied_at: datetime
    # Someone in the organization referred this person for this role.
    referred: bool = False
    # Application answers that missed a requirement, for a person to review.
    unmet_requirements: int = 0
    # The person's tags, which follow them from job to job.
    tags: list[TagChip] = Field(default_factory=list)


class Board(BaseModel):
    job_id: uuid.UUID
    columns: list[StageColumn]
    cards: list[BoardCard]
    # False for someone who can see this pipeline but not move anyone on it.
    can_manage: bool = False
    # Remaining matching cards in each stage after this page.
    remaining: dict[uuid.UUID, int] = Field(default_factory=dict)
    # Where the next page of each stage with more cards starts: pass it back as
    # `after`, with that stage's id, for the next page.
    next_after: dict[uuid.UUID, uuid.UUID] = Field(default_factory=dict)
    available_tags: list[TagChip] = Field(default_factory=list)


class JobApplicant(BaseModel):
    application_id: uuid.UUID
    candidate_id: uuid.UUID
    name: str | None
    college: str | None
    current_company: str | None
    email: str | None
    phone: str | None
    status: str
    stage_name: str | None
    applied_at: datetime
    unmet_requirements: int = 0


class DispositionRequest(BaseModel):
    """A move. The from-stage is never supplied; the server knows it."""

    to_stage_id: uuid.UUID | None = None
    reason_code_id: uuid.UUID | None = None
    note: str | None = Field(default=None, max_length=4000)


class DecisionResult(BaseModel):
    application_id: uuid.UUID
    decision_id: uuid.UUID
    status: str
    current_stage_id: uuid.UUID | None
    current_stage_name: str | None


@router.get("/{job_id}/board", response_model=Board)
async def board(
    job_id: uuid.UUID,
    conn: Tx,
    caller: Caller,
    limit: int = Query(default=50, ge=1, le=1000),
    after: uuid.UUID | None = None,
    stage_id: uuid.UUID | None = None,
    query: str = Query(default="", max_length=200),
    tag_id: uuid.UUID | None = None,
    waiting_only: bool = False,
    pin: uuid.UUID | None = None,
) -> Board:
    """Bounded pages per stage; column statistics still describe the whole job.

    Pages follow a cursor rather than a count: `after` is the `next_after` an
    earlier page gave for `stage_id`, so cards that moved, arrived or left in
    between neither repeat nor go missing. A page with `after` carries only
    cards, not columns or tags, which the board already has. `pin` is an
    application to include wherever it falls, such as the one just moved, so
    it does not drop out of sight past the first page. A board reloaded after a
    change asks for as many cards per stage as it was showing (`limit`).
    """
    visible = await (await conn.execute("select id from job where id=%s", (job_id,))).fetchone()
    if visible is None:
        raise HTTPException(404, "No such requisition.")
    if after is not None and stage_id is None:
        raise HTTPException(422, "A page after a card needs that card's stage_id.")
    whole_board = after is None
    # Every stage, not only the occupied ones. v_pipeline_current groups over
    # live applications, so an empty stage produces no row there, and a board
    # missing its empty columns is a board you cannot move anyone into.
    columns = [] if not whole_board else await (
        await conn.execute(
            """
            with stage_totals as (
                select e.job_stage_id, count(*) as applications,
                       avg(extract(epoch from (now() - e.entered_at)) / 86400.0)
                           as avg_days_in_stage,
                       max(extract(epoch from (now() - e.entered_at)) / 86400.0)
                           as oldest_days_in_stage
                  from application a
                  join application_stage_entry e
                    on e.application_id = a.id and e.exited_at is null
                 where a.job_id = %s and a.status = 'active'
                 group by e.job_stage_id
            )
            select s.id                          as job_stage_id,
                   s.name                        as stage_name,
                   s.position                    as stage_position,
                   s.is_terminal,
                   coalesce(p.applications, 0)   as applications,
                   p.avg_days_in_stage,
                   p.oldest_days_in_stage
              from job_stage s
              left join stage_totals p on p.job_stage_id = s.id
             where s.job_id = %s
             order by s.position
            """,
            (job_id, job_id),
        )
    ).fetchall()

    cards = await (
        await conn.execute(
            """
            with eligible as materialized (
                select a.id, a.candidate_id, a.current_stage_id, a.applied_at,
                       c.first_name, c.last_name,
                       extract(epoch from (now() - e.entered_at)) / 86400.0 as days_in_stage,
                       row_number() over (
                         partition by a.current_stage_id order by a.applied_at, a.id) as position,
                       count(*) over (partition by a.current_stage_id) as matching
                  from application a
                  join candidate c on c.id = a.candidate_id
                  left join application_stage_entry e
                    on e.application_id = a.id and e.exited_at is null
                 where a.job_id = %(job)s and a.status = 'active'
                   and (%(stage)s::uuid is null or a.current_stage_id = %(stage)s)
                   and (%(query)s = '' or strpos(lower(coalesce(nullif(trim(concat_ws(' ',
                         c.first_name, c.last_name)), ''), 'Unnamed candidate')),
                         lower(%(query)s)) > 0)
                   and (not %(waiting)s
                        or e.entered_at < now() - make_interval(days => %(stalled)s))
                   and (%(tag)s::uuid is null or exists (
                         select 1 from candidate_tag ct
                          where ct.candidate_id = any(candidate_family(a.candidate_id))
                            and ct.tag_id = %(tag)s))
                   and (%(after)s::uuid is null or (a.applied_at, a.id) > (
                         select x.applied_at, x.id from application x where x.id = %(after)s))
            ), page as materialized (
                select * from eligible
                 where position <= %(limit)s or id = %(pin)s::uuid
            )
            select a.id as application_id,
                   a.candidate_id,
                   nullif(trim(concat_ws(' ', a.first_name, a.last_name)), '') as candidate_name,
                   a.current_stage_id as job_stage_id,
                   a.days_in_stage,
                   -- A pinned card past the page is shown already, so not counted.
                   greatest(a.matching - %(limit)s, 0) - (exists (
                     select 1 from page p
                      where p.position > %(limit)s
                        and p.current_stage_id = a.current_stage_id))::int as remaining,
                   a.position = %(limit)s and a.matching > %(limit)s as page_end,
                   a.applied_at,
                   exists (select 1 from referral r where r.application_id = a.id) as referred,
                   (select count(*) from application_answer ans
                     where ans.application_id = a.id and ans.meets_requirement = false)
                     as unmet_requirements,
                   (select coalesce(jsonb_agg(jsonb_build_object(
                             'id', t.id, 'name', t.name::text, 'colour', t.colour)
                             order by t.name), '[]'::jsonb)
                      from tag t
                     where t.id in (select ct.tag_id from candidate_tag ct
                                     where ct.candidate_id = any(candidate_family(a.candidate_id))))
                     as tags
              from page a
             order by a.applied_at, a.id
            """,
            {
                "job": job_id,
                "stage": stage_id,
                "query": query.strip(),
                "tag": tag_id,
                "waiting": waiting_only,
                "stalled": STALLED_DAYS,
                "after": after,
                "pin": pin,
                "limit": limit,
            },
        )
    ).fetchall()

    manage = None if not whole_board else await (
        await conn.execute("select can_manage_job(%s) as allowed", (job_id,))
    ).fetchone()

    tags = [] if not whole_board else await (
        await conn.execute(
            "select t.id, t.name::text as name, t.colour from tag t where t.id in ("
            "select ct.tag_id from candidate_tag ct where ct.candidate_id in ("
            "select unnest(candidate_family(a.candidate_id)) from application a "
            "where a.job_id = %s and a.status = 'active')) order by t.name",
            (job_id,),
        )
    ).fetchall()

    return Board(
        job_id=job_id,
        columns=[StageColumn(**row) for row in columns],
        cards=[BoardCard(**row) for row in cards],
        can_manage=bool(manage and manage["allowed"]),
        remaining={
            row["job_stage_id"]: row["remaining"]
            for row in cards
            if row["job_stage_id"] is not None and row["remaining"] > 0
        },
        next_after={
            row["job_stage_id"]: row["application_id"]
            for row in cards
            if row["job_stage_id"] is not None and row["page_end"]
        },
        available_tags=[TagChip(**row) for row in tags],
    )


@router.get("/{job_id}/applications", response_model=list[JobApplicant])
async def job_applications(job_id: uuid.UUID, conn: Tx, caller: Caller) -> list[JobApplicant]:
    """Everyone who applied to this job, one row each, with how to reach them.

    The board answers where everyone is, so it carries names and stages and
    drops anyone no longer active. This answers who applied, which is a
    different question: it keeps the people who are out of the running, and it
    carries the contact details a recruiter actually works from.

    One email, phone and institution each, because this is a list and not a
    profile. They are read across the merge family, and the name from the
    canonical row, since a merged candidate's email can hang off the row that
    was merged away. Which of them the caller may see is row-level security's
    decision rather than this query's: a hidden row arrives as null.
    """
    visible = await (await conn.execute("select id from job where id=%s", (job_id,))).fetchone()
    if visible is None:
        raise HTTPException(404, "No such requisition.")
    rows = await (
        await conn.execute(
            """
            select a.id                              as application_id,
                   canonical_candidate(a.candidate_id) as candidate_id,
                   nullif(trim(concat_ws(' ', c.first_name, c.last_name)), '') as name,
                   c.current_company,
                   a.status::text                    as status,
                   s.name                            as stage_name,
                   a.applied_at,
                   (select e.email from candidate_email e
                     where e.candidate_id = any(candidate_family(a.candidate_id))
                     order by e.is_primary desc, e.email limit 1) as email,
                   (select p.phone from candidate_phone p
                     where p.candidate_id = any(candidate_family(a.candidate_id))
                     order by p.is_primary desc, p.phone limit 1) as phone,
                   -- position is the profile's own ordering, most recent first.
                   (select ed.institution from candidate_education ed
                     where ed.candidate_id = any(candidate_family(a.candidate_id))
                     order by ed.position limit 1) as college,
                   (select count(*) from application_answer ans
                     where ans.application_id = a.id and ans.meets_requirement = false)
                     as unmet_requirements
              from application a
              join candidate c on c.id = canonical_candidate(a.candidate_id)
              left join job_stage s on s.id = a.current_stage_id
             where a.job_id = %s
             order by a.applied_at desc
            """,
            (job_id,),
        )
    ).fetchall()
    return [JobApplicant(**row) for row in rows]


async def _disposition(
    conn: Tx,
    caller: Caller,
    application_id: uuid.UUID,
    decision_type: DecisionType,
    body: DispositionRequest,
) -> DecisionResult:
    try:
        state = await decisions.record(
            conn,
            caller,
            application_id=application_id,
            decision_type=decision_type,
            to_stage_id=body.to_stage_id,
            reason_code_id=body.reason_code_id,
            note=body.note,
        )
    except decisions.ApplicationNotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such application.") from None
    except DecisionRefused as exc:
        # 422, not 500: the domain refused this on purpose and the caller can fix it.
        raise HTTPException(
            422,
            detail={"code": exc.code, "message": str(exc)},
        ) from None

    return DecisionResult(
        application_id=state.application_id,
        decision_id=state.decision_id,
        status=state.status,
        current_stage_id=state.current_stage_id,
        current_stage_name=state.current_stage_name,
    )


applications = APIRouter(prefix="/applications", tags=["pipeline"])


@applications.post("/{application_id}/advance", response_model=DecisionResult)
async def advance(
    application_id: uuid.UUID, body: DispositionRequest, conn: Tx, caller: Caller
) -> DecisionResult:
    if body.to_stage_id is None:
        raise HTTPException(
            422,
            detail={"code": "stage_required", "message": "Advancing needs a target stage."},
        )
    return await _disposition(conn, caller, application_id, DecisionType.ADVANCE, body)


@applications.post("/{application_id}/reject", response_model=DecisionResult)
async def reject(
    application_id: uuid.UUID, body: DispositionRequest, conn: Tx, caller: Caller
) -> DecisionResult:
    """Refused by the database if no reason code is supplied. That is the point."""
    return await _disposition(conn, caller, application_id, DecisionType.REJECT, body)


@applications.get("/{application_id}/history")
async def history(application_id: uuid.UUID, conn: Tx, caller: Caller) -> list[DictRow]:
    """Every decision ever recorded against this application, oldest first.

    This is what a candidate is owed under a subject access request, and what a
    regulator asks for. It is a read of the log, not a reconstruction.
    """
    rows = await (
        await conn.execute(
            """
            select d.id, d.decision_type, d.occurred_at, d.note, d.is_automated,
                   rc.code as reason_code, rc.label as reason_label,
                   fs.name as from_stage, ts.name as to_stage,
                   u.full_name as actor_name, d.actor_kind,
                   d.model_run_id, d.human_review_id
              from decision d
              left join reason_code rc on rc.id = d.reason_code_id
              left join job_stage fs on fs.id = d.from_stage_id
              left join job_stage ts on ts.id = d.to_stage_id
              left join app_user u on u.id = d.actor_user_id
             where d.application_id = %s
             order by d.occurred_at, d.id
            """,
            (application_id,),
        )
    ).fetchall()
    return list(rows)


# ---------------------------------------------------------------------------
# Reference data
# ---------------------------------------------------------------------------

reference = APIRouter(tags=["reference"])


class ReasonCode(BaseModel):
    id: uuid.UUID
    code: str
    label: str
    category: str
    description: str | None
    requires_note: bool


@reference.get("/reason-codes", response_model=list[ReasonCode])
async def reason_codes(conn: Tx, caller: Caller, category: str | None = None) -> list[ReasonCode]:
    """The disposition vocabulary, for the pickers that enforce it.

    The interface cannot let someone reject without a reason, because the
    database will not accept it. This is how the interface offers the choice.
    """
    rows = await (
        await conn.execute(
            """
            select id, code, label, category, description, requires_note
              from reason_code
             -- The casts are load-bearing: without them Postgres cannot infer
             -- a type for a parameter that only ever appears in an IS NULL test.
             where is_active
               and (%s::text is null or category::text = %s::text)
             order by category, position, label
            """,
            (category, category),
        )
    ).fetchall()
    return [ReasonCode(**row) for row in rows]
