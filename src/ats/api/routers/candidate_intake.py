"""Adding candidates by hand, and reading a resume into an existing one.

Split from candidates.py, which keeps the profile these return.
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, File, HTTPException, UploadFile, status
from pydantic import BaseModel

from ats.api.deps import Caller, Tx
from ats.api.routers.candidates import (
    NewCandidate,
    Profile,
    Recruiter,
    _build_profile,
    _require_write,
)
from ats.api.uploads import ensure_clean
from ats.config import settings
from ats.core import storage
from ats.core.candidate_creation import (
    DuplicateCandidateEmail,
    InactiveCandidateSource,
)
from ats.core.candidate_creation import (
    create_candidate as create_candidate_record,
)
from ats.core.parsing import get_parser
from ats.core.parsing.documents import validate_document
from ats.core.parsing.store import ParserNotRegistered, ensure_registered, persist

router = APIRouter(prefix="/candidates", tags=["intake"])
reference = APIRouter(tags=["intake"])

# ---------------------------------------------------------------------------
# Creation
# ---------------------------------------------------------------------------


@router.post("", response_model=Profile, status_code=status.HTTP_201_CREATED)
async def create_candidate(
    body: NewCandidate, conn: Tx, caller: Caller, _manager: Recruiter
) -> Profile:
    """Add a candidate sourced outside the careers site: a referral, a search
    hit, someone met at an event. The careers flow creates its own; this is
    the other door in.
    """
    try:
        candidate_id = await create_candidate_record(body, conn, caller)
    except InactiveCandidateSource as exc:
        raise HTTPException(422, str(exc)) from None
    except DuplicateCandidateEmail as exc:
        detail = {"code": "duplicate_email", "message": str(exc)}
        if exc.candidate_id is not None:
            detail["candidate_id"] = str(exc.candidate_id)
        raise HTTPException(status.HTTP_409_CONFLICT, detail=detail) from None
    return await _build_profile(conn, candidate_id)


class SourceOption(BaseModel):
    id: uuid.UUID
    name: str


class CandidateOptions(BaseModel):
    sources: list[SourceOption]


@reference.get("/candidate-options", response_model=CandidateOptions)
async def candidate_options(conn: Tx, caller: Caller) -> CandidateOptions:
    sources = await (
        await conn.execute(
            "select id, name from candidate_source where is_active order by name", ()
        )
    ).fetchall()
    return CandidateOptions(sources=[SourceOption(**row) for row in sources])


# ---------------------------------------------------------------------------
# Intake
# ---------------------------------------------------------------------------


@router.post("/{candidate_id}/resume", status_code=status.HTTP_201_CREATED)
async def upload_resume(
    candidate_id: uuid.UUID,
    conn: Tx,
    caller: Caller,
    file: Annotated[UploadFile, File(description="The resume, ideally a PDF.")],
) -> dict[str, Any]:
    """Store a resume, parse it, and return the profile it filled in."""
    cfg = settings()

    candidate = await (
        await conn.execute("select id from candidate where id = %s", (candidate_id,))
    ).fetchone()
    if candidate is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such candidate.")
    await _require_write(conn, candidate_id)

    # Before anything is read or stored: if the configured parser is a model,
    # it has to be in the AI register. Checking here means an unapproved model
    # never costs an inference.
    parser = get_parser()
    try:
        await ensure_registered(conn, caller.org_id, parser)
    except ParserNotRegistered as exc:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail={"code": "model_not_registered", "message": str(exc)},
        ) from None

    data = await file.read(cfg.max_upload_bytes + 1)
    if not data:
        raise HTTPException(422, "The file is empty.")
    if len(data) > cfg.max_upload_bytes:
        raise HTTPException(
            status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            f"Resumes are limited to {cfg.max_upload_bytes // (1024 * 1024)}MB.",
        )

    try:
        content_type = await asyncio.to_thread(validate_document, data, file.filename or "")
    except (ValueError, UnicodeError) as exc:
        raise HTTPException(415, str(exc)) from None
    await ensure_clean(data)

    digest = storage.checksum(data)
    key = storage.content_key(
        f"{caller.org_id}/candidates/{candidate_id}", digest, file.filename or "resume"
    )
    store = storage.get_storage()
    if not await store.exists(key):
        await store.put(key, data, content_type)

    # The same bytes uploaded twice are the same document, not a second one.
    existing = await (
        await conn.execute(
            "select id from document where org_id = %s and storage_key = %s",
            (caller.org_id, key),
        )
    ).fetchone()

    if existing is not None:
        document_id = existing["id"]
    else:
        created = await (
            await conn.execute(
                """
                insert into document (org_id, candidate_id, kind, filename, storage_key,
                                      mime_type, byte_size, checksum_sha256, uploaded_by)
                values (%s,%s,'resume',%s,%s,%s,%s,%s,%s)
                returning id
                """,
                (
                    caller.org_id,
                    candidate_id,
                    file.filename or "resume",
                    key,
                    content_type,
                    len(data),
                    digest,
                    caller.user_id,
                ),
            )
        ).fetchone()
        assert created is not None
        document_id = created["id"]

    outcome = await parser.parse(data, content_type, file.filename or "resume")

    parse_id = await persist(
        conn,
        org_id=caller.org_id,
        candidate_id=candidate_id,
        document_id=document_id,
        outcome=outcome,
    )

    return {
        "document_id": document_id,
        "resume_parse_id": parse_id,
        "parser": f"{outcome.parser_name}@{outcome.parser_version}",
        "status": outcome.status,
        "error": outcome.error,
        "profile": (await _build_profile(conn, candidate_id)).model_dump(mode="json"),
    }


@router.post("/{candidate_id}/documents/{document_id}/read", status_code=status.HTTP_200_OK)
async def read_stored_resume(
    candidate_id: uuid.UUID, document_id: uuid.UUID, conn: Tx, caller: Caller
) -> dict[str, Any]:
    """Read a resume already on file into the profile.

    For a file that arrived without being read: a referral's resume is stored
    but never parsed, because parsing writes profile rows the referrer may not
    write (migration 0047). Whoever picks the referral up can read it here, with
    the same parser, AI register check and profile rows as an upload.
    """
    await _require_write(conn, candidate_id)
    document = await (
        await conn.execute(
            "select id, filename, storage_key, mime_type, kind::text as kind from document"
            " where id = %s and candidate_id = any(candidate_family(%s))",
            (document_id, candidate_id),
        )
    ).fetchone()
    if document is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such document for this candidate.")
    if document["kind"] != "resume":
        raise HTTPException(422, "Only a resume can be read into the profile.")

    parser = get_parser()
    try:
        await ensure_registered(conn, caller.org_id, parser)
    except ParserNotRegistered as exc:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail={"code": "model_not_registered", "message": str(exc)},
        ) from None

    try:
        data = await storage.get_storage().get(document["storage_key"])
    except (OSError, KeyError):
        raise HTTPException(
            status.HTTP_409_CONFLICT, "The file is no longer in storage, so it cannot be read."
        ) from None
    outcome = await parser.parse(data, document["mime_type"], document["filename"])
    parse_id = await persist(
        conn,
        org_id=caller.org_id,
        candidate_id=candidate_id,
        document_id=document["id"],
        outcome=outcome,
    )
    return {
        "document_id": document["id"],
        "resume_parse_id": parse_id,
        "parser": f"{outcome.parser_name}@{outcome.parser_version}",
        "status": outcome.status,
        "error": outcome.error,
        "profile": (await _build_profile(conn, candidate_id)).model_dump(mode="json"),
    }
