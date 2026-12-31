"""Importing candidates from Greenhouse, Lever, Ashby and Workable.

Owners and administrators preview what a source holds, then start an import
that the worker runs a page at a time (ats.core.candidate_imports). The API
key is checked by the preview, sealed for the import, and removed when it ends.
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Annotated, Literal

import psycopg
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from ats.api.deps import Caller, Tx, require_role
from ats.core import ats_imports
from ats.core.ats_imports import Credentials, SourceRefused, SourceUnavailable
from ats.core.auth import SessionContext
from ats.core.candidate_imports import seal_key

router = APIRouter(prefix="/imports", tags=["candidate imports"])
Admin = Annotated[SessionContext, Depends(require_role("owner", "admin"))]
PREVIEW_SIZE = 10

ImportSource = Literal["greenhouse", "lever", "ashby", "workable"]


class SourceAccess(BaseModel):
    source: ImportSource
    api_key: str = Field(min_length=8, max_length=500)
    # Workable only: the account name, the part before .workable.com.
    account: str = Field(default="", max_length=100)


class NewImport(SourceAccess):
    include_cvs: bool = True


class ImportPreviewPerson(BaseModel):
    name: str
    email: str | None
    title: str | None
    has_cv: bool
    # new, in_ats (email already used), already_imported, or no_email
    status: Literal["new", "in_ats", "already_imported", "no_email"]


class ImportPreview(BaseModel):
    source: ImportSource
    people: list[ImportPreviewPerson]
    more: bool


class CandidateImportRow(BaseModel):
    id: uuid.UUID
    source: ImportSource
    account: str
    include_cvs: bool
    status: Literal["queued", "running", "done", "failed", "cancelled"]
    pages: int
    imported: int
    duplicates: int
    skipped: int
    cvs: int
    failed: int
    last_error: str | None
    created_by_name: str | None
    created_at: dt.datetime
    finished_at: dt.datetime | None


def _forbidden_for_keys(admin: SessionContext) -> None:
    if admin.api_key_id is not None:
        raise HTTPException(403, "API keys cannot import candidates.")


def _credentials(body: SourceAccess) -> Credentials:
    try:
        account = ats_imports.check_account(body.source, body.account)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    return Credentials(body.source, body.api_key.strip(), account)


_SELECT = """
    select i.id, i.source, i.account, i.include_cvs, i.status, i.pages, i.imported,
           i.duplicates, i.skipped, i.cvs, i.failed, i.last_error, i.created_at,
           i.finished_at, u.full_name as created_by_name
      from candidate_import i
      left join app_user u on u.id = i.created_by
"""


@router.post("/preview", response_model=ImportPreview)
async def preview(body: SourceAccess, conn: Tx, caller: Caller, admin: Admin) -> ImportPreview:
    """The first people the source holds, and what an import would do with each."""
    _forbidden_for_keys(admin)
    creds = _credentials(body)
    try:
        async with ats_imports.http_client() as client:
            page = await ats_imports.read_page(client, creds, None, PREVIEW_SIZE)
    except SourceRefused as exc:
        raise HTTPException(422, str(exc)) from None
    except SourceUnavailable as exc:
        raise HTTPException(503, str(exc), headers={"Retry-After": "30"}) from None
    people = []
    for person in page.people:
        name = " ".join(p for p in (person.first_name, person.last_name) if p) or "No name"
        status: Literal["new", "in_ats", "already_imported", "no_email"] = "new"
        if not person.email:
            status = "no_email"
        else:
            linked = await (
                await conn.execute(
                    "select 1 from candidate_import_link"
                    " where org_id = %s and source = %s and external_id = %s",
                    (caller.org_id, body.source, person.external_id),
                )
            ).fetchone()
            used = await (
                await conn.execute(
                    "select candidate_email_in_use(%s, null) as used", (person.email.lower(),)
                )
            ).fetchone()
            if linked:
                status = "already_imported"
            elif used and used["used"]:
                status = "in_ats"
        people.append(
            ImportPreviewPerson(
                name=name,
                email=person.email,
                title=" at ".join(
                    p
                    for p in (person.current_title or person.headline, person.current_company)
                    if p
                )
                or None,
                has_cv=bool(person.resume_url or person.resume_ref),
                status=status,
            )
        )
    return ImportPreview(source=body.source, people=people, more=page.next_cursor is not None)


@router.post("", response_model=CandidateImportRow, status_code=201)
async def start_import(
    body: NewImport, conn: Tx, caller: Caller, admin: Admin
) -> CandidateImportRow:
    """Queue an import. The worker starts it within a minute and runs it a page at a time."""
    _forbidden_for_keys(admin)
    creds = _credentials(body)
    try:
        row = await (
            await conn.execute(
                "insert into candidate_import (org_id, source, account, credentials_sealed,"
                " include_cvs, created_by) values (%s,%s,%s,%s,%s,%s) returning id",
                (
                    caller.org_id,
                    body.source,
                    creds.account,
                    seal_key(creds.api_key),
                    body.include_cvs,
                    caller.user_id,
                ),
            )
        ).fetchone()
    except psycopg.errors.UniqueViolation:
        raise HTTPException(
            409, "An import is already running. Wait for it to finish, or cancel it."
        ) from None
    assert row is not None
    return await _import(conn, row["id"])


@router.get("", response_model=list[CandidateImportRow])
async def list_imports(conn: Tx, caller: Caller, admin: Admin) -> list[CandidateImportRow]:
    _forbidden_for_keys(admin)
    rows = await (await conn.execute(_SELECT + " order by i.created_at desc limit 20")).fetchall()
    return [CandidateImportRow(**row) for row in rows]


@router.post("/{import_id}/cancel", response_model=CandidateImportRow)
async def cancel_import(
    import_id: uuid.UUID, conn: Tx, caller: Caller, admin: Admin
) -> CandidateImportRow:
    """Stop an import. Everyone added so far stays; the key is removed."""
    _forbidden_for_keys(admin)
    await _import(conn, import_id)
    await conn.execute(
        "update candidate_import set status = 'cancelled', credentials_sealed = null,"
        " finished_at = now() where id = %s and status in ('queued', 'running')",
        (import_id,),
    )
    return await _import(conn, import_id)


async def _import(conn: Tx, import_id: object) -> CandidateImportRow:
    row = await (await conn.execute(_SELECT + " where i.id = %s", (import_id,))).fetchone()
    if row is None:
        raise HTTPException(404, "No such import.")
    return CandidateImportRow(**row)
