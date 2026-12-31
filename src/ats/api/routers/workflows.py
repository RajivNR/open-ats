"""Application lifecycle, all-or-nothing bulk decisions and reporting."""

from __future__ import annotations

import csv
import io
import uuid
from typing import Any, Literal

import psycopg
from fastapi import APIRouter, HTTPException, Query, Response
from pydantic import BaseModel, Field

from ats.api.deps import Caller, Tx
from ats.api.routers.analytics import STALLED_DAYS
from ats.api.routers.candidates import _require_active_source, _require_write
from ats.api.routers.pipeline import DecisionResult, DispositionRequest, _disposition
from ats.core.decisions import DecisionType

router = APIRouter(tags=["workflows"])


class AssignApplication(BaseModel):
    job_id: uuid.UUID
    source_id: uuid.UUID | None = None
    is_prospect: bool = True


@router.post(
    "/candidates/{candidate_id}/applications", response_model=DecisionResult, status_code=201
)
async def assign_candidate(
    candidate_id: uuid.UUID,
    body: AssignApplication,
    conn: Tx,
    caller: Caller,
) -> DecisionResult:
    await _require_write(conn, candidate_id)
    # One candidate lock serializes concurrent assignments of the same person.
    await conn.execute("select id from candidate where id=%s for update", (candidate_id,))
    job = await (
        await conn.execute(
            "select id from job where id=%s and status='open' and can_manage_job(id)",
            (body.job_id,),
        )
    ).fetchone()
    if not job:
        raise HTTPException(403, "Choose an open requisition you can manage.")
    await _require_active_source(conn, body.source_id)
    if await (
        await conn.execute(
            "select id from application where candidate_id=any(candidate_family(%s)) and job_id=%s"
            " and status in ('active','on_hold')",
            (candidate_id, body.job_id),
        )
    ).fetchone():
        raise HTTPException(409, "This candidate already has a live application for this job.")
    stage = await (
        await conn.execute(
            "select id from job_stage"
            " where job_id=%s and not is_terminal order by position limit 1",
            (body.job_id,),
        )
    ).fetchone()
    if not stage:
        raise HTTPException(409, "Configure a pipeline before adding candidates.")
    row = await (
        await conn.execute(
            "insert into application(org_id,candidate_id,job_id,source_id,is_prospect,created_by)"
            " values(%s,%s,%s,%s,%s,%s) returning id",
            (
                caller.org_id,
                candidate_id,
                body.job_id,
                body.source_id,
                body.is_prospect,
                caller.user_id,
            ),
        )
    ).fetchone()
    assert row
    return await _disposition(
        conn, caller, row["id"], DecisionType.APPLY, DispositionRequest(to_stage_id=stage["id"])
    )


class LifecycleAction(DispositionRequest):
    action: Literal["hold", "resume", "withdraw", "reopen", "hire"]


@router.post("/applications/{application_id}/actions", response_model=DecisionResult)
async def lifecycle(
    application_id: uuid.UUID,
    body: LifecycleAction,
    conn: Tx,
    caller: Caller,
) -> DecisionResult:
    return await _disposition(conn, caller, application_id, DecisionType(body.action), body)


class BulkAction(DispositionRequest):
    application_ids: list[uuid.UUID] = Field(min_length=1, max_length=200)
    action: Literal["advance", "reject", "hold", "withdraw"]


@router.post("/jobs/{job_id}/bulk-actions", response_model=list[DecisionResult])
async def bulk_action(
    job_id: uuid.UUID,
    body: BulkAction,
    conn: Tx,
    caller: Caller,
) -> list[DecisionResult]:
    ids = sorted(set(body.application_ids))
    if len(ids) != len(body.application_ids):
        raise HTTPException(422, "Select each application once.")
    # Consistent lock ordering prevents deadlocks between overlapping selections.
    rows = await (
        await conn.execute(
            "select id from application where id=any(%s) and job_id=%s and can_manage_job(job_id)"
            " order by id for update",
            (ids, job_id),
        )
    ).fetchall()
    if len(rows) != len(ids):
        raise HTTPException(404, "Every selected application must belong to this accessible job.")
    results = []
    for application_id in ids:
        try:
            result = await _disposition(
                conn, caller, application_id, DecisionType(body.action), body
            )
        except (HTTPException, psycopg.IntegrityError) as exc:
            detail = exc.detail if isinstance(exc, HTTPException) else "Invalid disposition."
            raise HTTPException(
                422,
                {
                    "message": "No changes saved. One selected application refused the action.",
                    "application_id": str(application_id),
                    "cause": detail,
                },
            ) from None
        results.append(result)
    return results


ReportName = Literal[
    "waiting",
    "pipeline",
    "stage-duration",
    "time-to-hire",
    "rejections",
    "sources",
    "interviewer-calibration",
    "ai-decisions",
    "data-requests",
    "retention",
]
REPORTS = {
    "waiting": (
        "(select a.id as application_id, c.id as candidate_id, "
        "nullif(trim(concat_ws(' ', coalesce(c.preferred_name,c.first_name),c.last_name)), '') "
        "as candidate_name, j.id as job_id, j.reference as job_reference, j.title as job_title, "
        "s.name as stage_name, e.entered_at, "
        "extract(epoch from (now()-e.entered_at))/86400.0 as days_in_stage "
        "from application a join candidate c on c.id=a.candidate_id "
        "join job j on j.id=a.job_id "
        "join application_stage_entry e on e.application_id=a.id and e.exited_at is null "
        "join job_stage s on s.id=e.job_stage_id "
        f"where a.status='active' and e.entered_at < now()-make_interval(days=>{STALLED_DAYS}))",
        "job_id",
        False,
    ),
    "pipeline": ("v_pipeline_current", "job_id", False),
    "stage-duration": ("v_stage_duration", "job_id", False),
    "time-to-hire": ("v_time_to_hire", "job_id", False),
    "rejections": ("v_rejection_reason", "job_id", False),
    "sources": ("v_source_effectiveness", None, False),
    "interviewer-calibration": ("v_interviewer_calibration", None, False),
    "ai-decisions": ("v_ai_decision_register", "job_id", True),
    "data-requests": ("v_dsr_sla", None, True),
    "retention": ("v_retention_due", None, True),
}


class ReportData(BaseModel):
    rows: list[dict[str, Any]]
    total: int
    limit: int
    offset: int


@router.get("/reports/{report}", response_model=ReportData)
async def report_data(
    report: ReportName,
    conn: Tx,
    caller: Caller,
    job_id: uuid.UUID | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> ReportData:
    view, job_column, admin_only = REPORTS[report]
    if admin_only:
        admin = await (await conn.execute("select is_org_admin() as allowed")).fetchone()
        if not admin or not admin["allowed"]:
            raise HTTPException(403, "This report needs an owner or administrator.")
    if job_id and not job_column:
        raise HTTPException(422, "This organization-wide report cannot be filtered by job.")
    where = f" where {job_column}=%s" if job_id else ""
    params = [job_id] if job_id else []
    count = await (
        await conn.execute(f"select count(*) as total from {view} r{where}", params)
    ).fetchone()
    rows = await (
        await conn.execute(
            f"select r.* from {view} r{where} order by "
            + ("days_in_stage desc, application_id" if report == "waiting" else "to_jsonb(r)::text")
            + " limit %s offset %s",
            [*params, limit, offset],
        )
    ).fetchall()
    return ReportData(
        rows=[{k: v for k, v in r.items() if k != "org_id"} for r in rows],
        total=count["total"] if count else 0,
        limit=limit,
        offset=offset,
    )


@router.get("/reports/{report}/export")
async def export_report(
    report: ReportName,
    conn: Tx,
    caller: Caller,
    job_id: uuid.UUID | None = None,
) -> Response:
    data = await report_data(report, conn, caller, job_id, 10001, 0)
    if data.total > 10000:
        raise HTTPException(422, "Export is limited to 10,000 rows. Narrow the report by job.")
    stream = io.StringIO(newline="")
    if data.rows:
        writer = csv.writer(stream)
        writer.writerow(data.rows[0].keys())
        for row in data.rows:
            values = ["" if value is None else str(value) for value in row.values()]
            writer.writerow(
                ["'" + v if v.lstrip().startswith(("=", "+", "-", "@")) else v for v in values]
            )
    return Response(
        stream.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="ats-{report}.csv"'},
    )
