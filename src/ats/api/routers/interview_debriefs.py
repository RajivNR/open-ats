"""The debrief: the panel's feedback side by side, where it disagrees, how
each member now votes, and the decision it reaches (migration 0094).

Feedback stays independent. Someone who still owes a scorecard on the
application sees only which feedback they owe, never the panel's, so nobody
writes theirs anchored to anyone else's. Votes are cast only once one's own
feedback is in, and belong to the stage the candidate is at, so the next round
starts clean.

The decision is a pipeline move like any other, recorded in the decision log
by the person who made it, with the votes as they stood kept beside it. The
debrief informs that decision; nothing here makes it.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections import Counter
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Response, status
from pydantic import BaseModel, Field

from ats.api.deps import Caller, Tx
from ats.core.decisions import DecisionType

router = APIRouter(prefix="/applications", tags=["interviews"])

Vote = Literal["strong_no", "no", "yes", "strong_yes"]
FOR = {"strong_yes", "yes"}
AGAINST = {"no", "strong_no"}


class PanelMember(BaseModel):
    user_id: uuid.UUID
    name: str | None
    sent: bool


class DebriefInterview(BaseModel):
    id: uuid.UUID
    title: str
    stage_name: str | None
    scheduled_start: dt.datetime | None
    panel: list[PanelMember]


class Owed(BaseModel):
    interview_id: uuid.UUID
    title: str


class Cell(BaseModel):
    scorecard_id: uuid.UUID
    interviewer: str | None
    interview_title: str
    rating: int | None
    scale_max: int | None
    yes_no: bool | None
    text: str | None
    note: str | None


class Criterion(BaseModel):
    name: str
    kind: str
    cells: list[Cell]
    # The panel does not agree on it: ratings two or more apart, or yes and no.
    split: bool


class Verdict(BaseModel):
    scorecard_id: uuid.UUID
    interviewer: str | None
    interview_title: str
    overall: str | None
    summary: str | None
    submitted_at: dt.datetime


class VoteRow(BaseModel):
    user_id: uuid.UUID
    name: str | None
    vote: Vote
    note: str | None
    voted_at: dt.datetime


class DecisionRow(BaseModel):
    outcome: str
    stage_name: str | None
    note: str | None
    tally: dict[str, int]
    decided_by_name: str | None
    decided_at: dt.datetime


class StageChoice(BaseModel):
    id: uuid.UUID
    name: str


class Debrief(BaseModel):
    application_id: uuid.UUID
    candidate_id: uuid.UUID
    candidate_name: str | None
    job_title: str
    status: str
    stage_id: uuid.UUID | None
    stage_name: str | None
    # So the page can say what comes next once it moves on (0099).
    stage_kind: str | None = None
    # The reader still owes feedback: only `owed` and the interviews are filled.
    locked: bool
    owed: list[Owed]
    interviews: list[DebriefInterview]
    criteria: list[Criterion]
    verdicts: list[Verdict]
    # Where the panel disagrees, in words, so it is discussed rather than averaged.
    disagreements: list[str]
    votes: list[VoteRow]
    tally: dict[str, int]
    my_vote: VoteRow | None
    can_vote: bool
    can_decide: bool
    later_stages: list[StageChoice]
    decisions: list[DecisionRow]


class VoteIn(BaseModel):
    vote: Vote
    note: str | None = Field(default=None, max_length=2000)


class DecisionIn(BaseModel):
    outcome: Literal["advance", "reject", "hold"]
    to_stage_id: uuid.UUID | None = None
    reason_code_id: uuid.UUID | None = None
    note: str | None = Field(default=None, max_length=2000)


async def _application(conn: Tx, application_id: uuid.UUID) -> dict[str, Any]:
    row = await (
        await conn.execute(
            """
            select a.id, a.status::text as status, a.current_stage_id, a.job_id,
                   canonical_candidate(a.candidate_id) as candidate_id,
                   s.name as stage_name, s.kind::text as stage_kind, s.position as stage_position,
                   j.title as job_title,
                   nullif(btrim(concat_ws(' ', coalesce(c.preferred_name, c.first_name),
                                          c.last_name)), '') as candidate_name,
                   can_view_job(a.job_id) as can_view, can_manage_job(a.job_id) as can_manage,
                   can_read_panel_feedback(a.id) as reads_feedback
              from application a
              join job j on j.id = a.job_id
              join candidate c on c.id = canonical_candidate(a.candidate_id)
              left join job_stage s on s.id = a.current_stage_id
             where a.id = %s
            """,
            (application_id,),
        )
    ).fetchone()
    if row is None or not row["can_view"]:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such application.")
    return dict(row)


def _disagreements(criteria: list[Criterion], verdicts: list[Verdict]) -> list[str]:
    said: list[str] = []
    overall = [v.overall for v in verdicts if v.overall]
    pro = sum(1 for v in overall if v in FOR)
    con = sum(1 for v in overall if v in AGAINST)
    if pro and con:
        said.append(f"Overall, {pro} for and {con} against.")
    for criterion in criteria:
        if not criterion.split:
            continue
        if criterion.kind == "rating":
            ratings = [c.rating for c in criterion.cells if c.rating is not None]
            said.append(f"{criterion.name}: rated from {min(ratings)} to {max(ratings)}.")
        else:
            said.append(f"{criterion.name}: some said yes, some no.")
    return said


@router.get("/{application_id}/debrief", response_model=Debrief)
async def debrief(application_id: uuid.UUID, conn: Tx, caller: Caller) -> Debrief:
    app = await _application(conn, application_id)
    interviews = await (
        await conn.execute(
            """
            select i.id, i.title, s.name as stage_name, i.scheduled_start,
                   coalesce((select jsonb_agg(jsonb_build_object(
                              'user_id', p.user_id, 'name', u.full_name,
                              'sent', exists (select 1 from scorecard sc
                                               where sc.interview_id = i.id
                                                 and sc.submitted_by = p.user_id
                                                 and sc.submitted_at is not null))
                            order by u.full_name)
                       from interview_participant p join app_user u on u.id = p.user_id
                      where p.interview_id = i.id and p.role in ('interviewer', 'shadow')), '[]')
                     as panel
              from interview i
              left join job_stage s on s.id = i.job_stage_id
             where i.application_id = %s and i.status not in ('cancelled', 'no_show')
             order by coalesce(i.scheduled_start, i.created_at)
            """,
            (application_id,),
        )
    ).fetchall()
    rows = [DebriefInterview(**row) for row in interviews]
    owed = [
        Owed(interview_id=i.id, title=i.title)
        for i in rows
        if any(member.user_id == caller.user_id and not member.sent for member in i.panel)
    ]
    base = {
        "application_id": application_id,
        "candidate_id": app["candidate_id"],
        "candidate_name": app["candidate_name"],
        "job_title": app["job_title"],
        "status": app["status"],
        "stage_id": app["current_stage_id"],
        "stage_name": app["stage_name"],
        "stage_kind": app["stage_kind"],
        "interviews": rows,
        "owed": owed,
    }
    if not app["reads_feedback"]:
        return Debrief(
            **base, locked=True, criteria=[], verdicts=[], disagreements=[], votes=[], tally={},
            my_vote=None, can_vote=False, can_decide=False, later_stages=[], decisions=[],
        )

    verdicts = [
        Verdict(**row)
        for row in await (
            await conn.execute(
                """
                select sc.id as scorecard_id, u.full_name as interviewer,
                       i.title as interview_title, sc.overall::text as overall, sc.summary,
                       sc.submitted_at
                  from scorecard sc
                  join interview i on i.id = sc.interview_id
                  left join app_user u on u.id = sc.submitted_by
                 where sc.application_id = %s and sc.submitted_at is not null
                 order by i.scheduled_start nulls last, sc.submitted_at
                """,
                (application_id,),
            )
        ).fetchall()
    ]
    responses = await (
        await conn.execute(
            """
            select sa.name, sa.kind::text as kind, sa.position, sa.scale_max,
                   sc.id as scorecard_id, u.full_name as interviewer, i.title as interview_title,
                   r.rating, r.bool_value as yes_no, r.text_value as text, r.note
              from scorecard_response r
              join scorecard sc on sc.id = r.scorecard_id
              join scorecard_attribute sa on sa.id = r.attribute_id
              join interview i on i.id = sc.interview_id
              left join app_user u on u.id = sc.submitted_by
             where sc.application_id = %s and sc.submitted_at is not null
             order by sa.position, i.scheduled_start nulls last, sc.submitted_at
            """,
            (application_id,),
        )
    ).fetchall()
    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in responses:
        grouped.setdefault(row["name"].strip().lower(), []).append(dict(row))
    criteria: list[Criterion] = []
    for found in grouped.values():
        kind = found[0]["kind"]
        cells = [
            Cell(**{**{k: r[k] for k in Cell.model_fields},
                    "scale_max": r["scale_max"] if kind == "rating" else None})
            for r in found
        ]
        ratings = [c.rating for c in cells if c.rating is not None]
        answers = {c.yes_no for c in cells if c.yes_no is not None}
        split = (len(ratings) > 1 and max(ratings) - min(ratings) >= 2) or len(answers) > 1
        criteria.append(Criterion(name=found[0]["name"], kind=kind, cells=cells, split=split))

    stage = app["current_stage_id"]
    votes = [
        VoteRow(**row)
        for row in await (
            await conn.execute(
                "select v.user_id, u.full_name as name, v.vote::text as vote, v.note, v.voted_at"
                " from debrief_vote v left join app_user u on u.id = v.user_id"
                " where v.application_id = %s and v.job_stage_id = %s order by v.voted_at",
                (application_id, stage),
            )
        ).fetchall()
    ] if stage else []
    later = await (
        await conn.execute(
            "select s.id, s.name from job_stage s where s.job_id = %s and s.position > %s"
            " order by s.position",
            (app["job_id"], app["stage_position"] if app["stage_position"] is not None else -1),
        )
    ).fetchall()
    decisions = [
        DecisionRow(**row)
        for row in await (
            await conn.execute(
                """
                select d.outcome, s.name as stage_name, d.note, d.tally,
                       u.full_name as decided_by_name, d.decided_at
                  from debrief_decision d
                  left join job_stage s on s.id = d.job_stage_id
                  left join app_user u on u.id = d.decided_by
                 where d.application_id = %s order by d.decided_at desc
                """,
                (application_id,),
            )
        ).fetchall()
    ]
    live = app["status"] in ("active", "on_hold")
    return Debrief(
        **base,
        locked=False,
        criteria=criteria,
        verdicts=verdicts,
        disagreements=_disagreements(criteria, verdicts),
        votes=votes,
        tally=dict(Counter(v.vote for v in votes)),
        my_vote=next((v for v in votes if v.user_id == caller.user_id), None),
        can_vote=live and stage is not None,
        can_decide=live and bool(app["can_manage"]),
        later_stages=[StageChoice(**row) for row in later],
        decisions=decisions,
    )


@router.put("/{application_id}/debrief/vote", response_model=Debrief)
async def cast_vote(
    application_id: uuid.UUID, body: VoteIn, conn: Tx, caller: Caller
) -> Debrief:
    app = await _application(conn, application_id)
    if not app["reads_feedback"]:
        raise HTTPException(403, "Send your own feedback first; then you can vote.")
    if app["status"] not in ("active", "on_hold") or app["current_stage_id"] is None:
        raise HTTPException(409, "This application is no longer in the pipeline.")
    await conn.execute(
        """
        insert into debrief_vote (org_id, application_id, job_stage_id, user_id, vote, note)
        values (current_org_id(), %s, %s, %s, %s, %s)
        on conflict (application_id, job_stage_id, user_id) do update
          set vote = excluded.vote, note = excluded.note, voted_at = now()
        """,
        (application_id, app["current_stage_id"], caller.user_id, body.vote,
         (body.note or "").strip() or None),
    )
    return await debrief(application_id, conn, caller)


@router.delete("/{application_id}/debrief/vote", status_code=204)
async def withdraw_vote(application_id: uuid.UUID, conn: Tx, caller: Caller) -> Response:
    app = await _application(conn, application_id)
    await conn.execute(
        "delete from debrief_vote where application_id = %s and job_stage_id = %s"
        " and user_id = %s",
        (application_id, app["current_stage_id"], caller.user_id),
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{application_id}/debrief/decision", response_model=Debrief)
async def decide(
    application_id: uuid.UUID, body: DecisionIn, conn: Tx, caller: Caller
) -> Debrief:
    """Make the debrief's decision: a pipeline move, logged as any other, with
    the votes as they stood kept beside it."""
    from psycopg.types.json import Jsonb

    from ats.api.routers.pipeline import DispositionRequest, _disposition

    app = await _application(conn, application_id)
    if not app["can_manage"]:
        raise HTTPException(403, "Deciding needs someone who manages this job.")
    if not app["reads_feedback"]:
        raise HTTPException(403, "Send your own feedback first; then you can decide.")
    if app["status"] not in ("active", "on_hold"):
        raise HTTPException(409, "This application is no longer in the pipeline.")
    if body.outcome == "advance" and body.to_stage_id is None:
        raise HTTPException(422, "Choose the stage they move to.")
    if body.outcome in ("reject", "hold") and body.reason_code_id is None:
        raise HTTPException(422, "Give the reason.")
    kind = {"advance": DecisionType.ADVANCE, "reject": DecisionType.REJECT,
            "hold": DecisionType.HOLD}[body.outcome]
    tally = await (
        await conn.execute(
            "select coalesce(jsonb_object_agg(vote, n), '{}') as tally from ("
            " select vote::text as vote, count(*)::int as n from debrief_vote"
            " where application_id = %s and job_stage_id = %s group by vote) t",
            (application_id, app["current_stage_id"]),
        )
    ).fetchone()
    note = (body.note or "").strip() or None
    result = await _disposition(
        conn,
        caller,
        application_id,
        kind,
        DispositionRequest(
            to_stage_id=body.to_stage_id if body.outcome == "advance" else None,
            reason_code_id=body.reason_code_id if body.outcome != "advance" else None,
            note=note,
        ),
    )
    await conn.execute(
        """
        insert into debrief_decision (org_id, application_id, job_stage_id, outcome, note,
                                      tally, decision_id, decided_by)
        values (current_org_id(), %s, %s, %s, %s, %s, %s, %s)
        """,
        (application_id, app["current_stage_id"], body.outcome, note,
         Jsonb(tally["tally"] if tally else {}), result.decision_id, caller.user_id),
    )
    return await debrief(application_id, conn, caller)

