"""Acting on many people at once from the Candidates list (migration 0093).

Tagging people and keeping them in a talent pool already take many at once
(POST /tags/{id}/candidates, POST /talent-pools/{id}/members). This adds the
two that took one person at a time, adding people to a job and starting them
on an outreach sequence, and an export of the list as a spreadsheet.

Each person goes through the same endpoint and the same checks as when done
one at a time, each in a savepoint, so one refusal skips that person and says
why rather than undoing everyone else.
"""

from __future__ import annotations

import csv
import io
import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field

from ats.api.deps import Caller, Tx, require_role
from ats.core.auth import SessionContext
from ats.core.email_config import site_address

router = APIRouter(prefix="/candidates", tags=["candidates"])
Runner = Annotated[SessionContext, Depends(require_role("owner", "admin", "recruiter"))]

MAX_PEOPLE = 200


class CandidateBulkAction(BaseModel):
    action: Literal["job", "outreach"]
    candidate_ids: list[uuid.UUID] = Field(min_length=1, max_length=MAX_PEOPLE)
    # For "job": the job they join, as prospects. For "outreach": the job the
    # sequence is about, when it names one.
    job_id: uuid.UUID | None = None
    sequence_id: uuid.UUID | None = None


class CandidateSkipped(BaseModel):
    candidate_id: uuid.UUID
    name: str | None
    reason: str


class CandidateBulkResult(BaseModel):
    done: int
    skipped: list[CandidateSkipped]


class ExportRequest(BaseModel):
    candidate_ids: list[uuid.UUID] = Field(min_length=1, max_length=1000)


async def _names(conn: Tx, ids: list[uuid.UUID]) -> dict[uuid.UUID, str | None]:
    rows = await (
        await conn.execute(
            "select id, nullif(btrim(concat_ws(' ', coalesce(preferred_name, first_name),"
            " last_name)), '') as name from candidate where id = any(%s)",
            (ids,),
        )
    ).fetchall()
    return {row["id"]: row["name"] for row in rows}


@router.post("/bulk", response_model=CandidateBulkResult)
async def bulk_action(
    body: CandidateBulkAction, conn: Tx, caller: Caller, runner: Runner
) -> CandidateBulkResult:
    from ats.api.routers.outreach import StartOutreach, start_outreach
    from ats.api.routers.workflows import AssignApplication, assign_candidate

    ids = list(dict.fromkeys(body.candidate_ids))
    if body.action == "job":
        if body.job_id is None:
            raise HTTPException(422, "Choose the job to add them to.")
        job = await (
            await conn.execute(
                "select 1 from job where id = %s and status = 'open' and can_manage_job(id)",
                (body.job_id,),
            )
        ).fetchone()
        if job is None:
            raise HTTPException(403, "Choose an open requisition you can manage.")
    elif body.sequence_id is None:
        raise HTTPException(422, "Choose the outreach sequence.")

    names = await _names(conn, ids)
    done = 0
    skipped: list[CandidateSkipped] = []
    for candidate_id in ids:
        if candidate_id not in names:
            skipped.append(
                CandidateSkipped(candidate_id=candidate_id, name=None, reason="Not found.")
            )
            continue
        try:
            async with conn.transaction():
                if body.action == "job":
                    assert body.job_id is not None
                    await assign_candidate(
                        candidate_id, AssignApplication(job_id=body.job_id), conn, caller
                    )
                else:
                    assert body.sequence_id is not None
                    await start_outreach(
                        candidate_id,
                        StartOutreach(sequence_id=body.sequence_id, job_id=body.job_id),
                        conn,
                        caller,
                        runner,
                    )
        except HTTPException as exc:
            detail = exc.detail
            reason = detail.get("message") if isinstance(detail, dict) else str(detail)
            if exc.status_code == 404 and body.action == "outreach" and "sequence" in str(reason):
                # The sequence itself is missing: nobody can be started on it.
                raise
            skipped.append(CandidateSkipped(candidate_id=candidate_id, name=names[candidate_id],
                                   reason=str(reason)))
            continue
        done += 1
    return CandidateBulkResult(done=done, skipped=skipped)


COLUMNS = ["Name", "Email", "Phone", "Current title", "Current employer", "City", "Country",
           "Skills", "Tags", "Applications in process", "Last activity", "Profile"]


@router.post("/export")
async def export_candidates(
    body: ExportRequest, conn: Tx, caller: Caller, runner: Runner
) -> Response:
    """The chosen people as a CSV, recorded in the audit log. Anyone the caller
    cannot see is left out, as they would be from the list itself."""
    ids = list(dict.fromkeys(body.candidate_ids))
    rows = await (
        await conn.execute(
            """
            select c.id,
                   nullif(btrim(concat_ws(' ', coalesce(c.preferred_name, c.first_name),
                                          c.last_name)), '') as name,
                   (select e.email::text from candidate_email e
                     where e.candidate_id = any(candidate_family(c.id))
                     order by e.is_primary desc, e.created_at limit 1) as email,
                   (select p.phone from candidate_phone p
                     where p.candidate_id = any(candidate_family(c.id))
                     order by p.is_primary desc, p.created_at limit 1) as phone,
                   c.current_title, c.current_company, c.city, c.country_code,
                   (select string_agg(distinct s.name::text, '; ')
                      from candidate_skill cs join skill s on s.id = cs.skill_id
                     where cs.candidate_id = any(candidate_family(c.id))) as skills,
                   (select string_agg(distinct t.name::text, '; ')
                      from candidate_tag ct join tag t on t.id = ct.tag_id
                     where ct.candidate_id = any(candidate_family(c.id))) as tags,
                   (select count(*) from application a
                     where a.candidate_id = any(candidate_family(c.id))
                       and a.status = 'active')::int as active,
                   (select max(a.last_activity_at) from application a
                     where a.candidate_id = any(candidate_family(c.id))) as last_activity
              from candidate c
             where c.id = any(%s) and c.redacted_at is null and can_access_candidate(c.id)
            """,
            (ids,),
        )
    ).fetchall()
    order = {candidate_id: index for index, candidate_id in enumerate(ids)}
    rows = sorted(rows, key=lambda row: order.get(row["id"], 0))
    await conn.execute("select record_candidate_export(%s)", ([row["id"] for row in rows],))

    base = site_address()
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(COLUMNS)
    for row in rows:
        writer.writerow([
            _cell(row["name"]), _cell(row["email"]), _cell(row["phone"]),
            _cell(row["current_title"]), _cell(row["current_company"]), _cell(row["city"]),
            _cell(row["country_code"]), _cell(row["skills"]), _cell(row["tags"]), row["active"],
            row["last_activity"].date().isoformat() if row["last_activity"] else "",
            f"{base}/candidates/{row['id']}" if base else str(row["id"]),
        ])
    return Response(
        # A byte-order mark, so a spreadsheet opens names with accents correctly.
        content="﻿" + out.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="candidates.csv"'},
    )


def _cell(value: object) -> str:
    """A value a spreadsheet will not run as a formula."""
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text
