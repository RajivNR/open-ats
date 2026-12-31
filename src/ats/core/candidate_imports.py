"""Running imports from Greenhouse, Lever, Ashby and Workable, a page per pass.

An administrator starts an import (migration 0108); each worker pass reads one
page of people from the source (ats.core.ats_imports) and adds them as that
administrator, so row-level security and the usual checks apply:

- someone whose email is already in openATS is left as they are and counted as a
  duplicate, the same rule as the CSV import;
- someone this source already brought in (candidate_import_link) is skipped,
  so an import resumed after a failure, or run again, adds nobody twice;
- someone without an email address is skipped, as the CSV import requires one;
- a CV comes along when the source has one, through the same checks as an
  upload: its type, its size and the virus scan. One that fails them is left
  behind and the person is still added.

Each person is added in a transaction of their own, and the cursor moves on
once the whole page is done, so a pass that dies is safe to repeat.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from dataclasses import dataclass
from typing import Any

import psycopg
from pydantic import ValidationError

from ats.config import settings
from ats.core import ats_imports, installation_keys, sealing, storage, virus_scan
from ats.core.ats_imports import Credentials, Person, SourceRefused, SourceUnavailable
from ats.core.candidate_creation import (
    DuplicateCandidateEmail,
    InactiveCandidateSource,
    NewCandidate,
    create_candidate,
)
from ats.core.parsing.documents import validate_document
from ats.db import Principal, tenant_tx, unscoped_tx

log = logging.getLogger("ats.imports")
NO_SURNAME = "—"


def _keys() -> str:
    return installation_keys.keys(settings().import_secret_keys, "imports")


def seal_key(api_key: str) -> str:
    return sealing.seal(api_key, _keys(), "IMPORT_SECRET_KEYS")


def open_key(sealed: str) -> str:
    return sealing.unseal(sealed, _keys(), "IMPORT_SECRET_KEYS")


@dataclass
class Counts:
    imported: int = 0
    duplicates: int = 0
    skipped: int = 0
    cvs: int = 0
    failed: int = 0


async def _source_id(principal: Principal, source: str) -> uuid.UUID:
    """The candidate source "Imported from <name>", made the first time."""
    name = f"Imported from {ats_imports.SOURCE_NAMES[source]}"  # type: ignore[index]
    async with tenant_tx(principal) as conn:
        row = await (
            await conn.execute(
                "insert into candidate_source (org_id, kind, name) values (%s, 'import', %s)"
                " on conflict (org_id, name) do update set is_active = candidate_source.is_active"
                " returning id",
                (principal.org_id, name),
            )
        ).fetchone()
    assert row is not None
    return uuid.UUID(str(row["id"]))


async def add_person(
    principal: Principal,
    import_id: uuid.UUID | None,
    source: str,
    person: Person,
    source_id: uuid.UUID,
) -> tuple[str, uuid.UUID | None]:
    """Add one person. Returns what happened and, when added, their candidate id."""
    if not person.email:
        return "skipped", None
    first = (person.first_name or "").strip()
    last = (person.last_name or "").strip()
    if not first and last:
        first, last = last, ""
    try:
        new = NewCandidate(
            first_name=first or person.email.split("@", 1)[0],
            last_name=last or NO_SURNAME,
            email=person.email,
            phone=(person.phone or "").strip()[:50] or None,
            source_id=source_id,
            headline=(person.headline or "").strip()[:300] or None,
            current_title=(person.current_title or "").strip()[:200] or None,
            current_company=(person.current_company or "").strip()[:200] or None,
            linkedin_url=(person.linkedin_url or "").strip()[:500] or None,
        )
    except ValidationError:
        return "failed", None
    try:
        async with tenant_tx(principal) as conn:
            seen = await (
                await conn.execute(
                    "select candidate_id from candidate_import_link"
                    " where org_id = %s and source = %s and external_id = %s",
                    (principal.org_id, source, person.external_id),
                )
            ).fetchone()
            if seen is not None:
                return "skipped", None
            try:
                candidate_id = await create_candidate(new, conn, principal)
            except DuplicateCandidateEmail:
                return "duplicate", None
            except InactiveCandidateSource:
                return "failed", None
            await conn.execute(
                "insert into candidate_import_link (org_id, source, external_id, candidate_id,"
                " import_id) values (%s,%s,%s,%s,%s)",
                (principal.org_id, source, person.external_id[:200], candidate_id, import_id),
            )
            for name in dict.fromkeys(t.strip()[:60] for t in person.tags if t.strip()):
                await conn.execute(
                    "with t as (insert into tag (org_id, name) values (%s, %s)"
                    " on conflict (org_id, name) do update set name = excluded.name returning id)"
                    " insert into candidate_tag (org_id, candidate_id, tag_id, tagged_by)"
                    " select %s, %s, t.id, %s from t on conflict do nothing",
                    (principal.org_id, name, principal.org_id, candidate_id, principal.user_id),
                )
    except psycopg.Error as exc:
        log.warning("Importing a person from %s failed: %s", source, type(exc).__name__)
        return "failed", None
    return "imported", candidate_id


async def attach_cv(principal: Principal, candidate_id: uuid.UUID, cv: tuple[str, bytes]) -> bool:
    """Store a CV against the candidate, if it passes the checks an upload would."""
    name, data = cv
    if not data or len(data) > settings().max_upload_bytes:
        return False
    try:
        content_type = await asyncio.to_thread(validate_document, data, name)
    except (ValueError, UnicodeError):
        return False
    try:
        await virus_scan.scan(data)
    except (virus_scan.FileInfected, virus_scan.ScanUnavailable):
        return False
    digest = storage.checksum(data)
    key = storage.content_key(f"{principal.org_id}/candidates/{candidate_id}", digest, name)
    store = storage.get_storage()
    if not await store.exists(key):
        await store.put(key, data, content_type)
    async with tenant_tx(principal) as conn:
        await conn.execute(
            "insert into document (org_id, candidate_id, kind, filename, storage_key, mime_type,"
            " byte_size, checksum_sha256, uploaded_by, scanned_at, scan_result)"
            " values (%s,%s,'resume',%s,%s,%s,%s,%s,%s,"
            " case when %s then now() end, case when %s then 'clean' end)"
            " on conflict (org_id, storage_key) do nothing",
            (
                principal.org_id,
                candidate_id,
                name[:255],
                key,
                content_type,
                len(data),
                digest,
                principal.user_id,
                settings().virus_scan != "off",
                settings().virus_scan != "off",
            ),
        )
    return True


async def _hold(import_id: Any, error: str, stop: bool) -> None:
    async with unscoped_tx() as conn:
        await conn.execute("select hold_candidate_import(%s, %s, %s)", (import_id, error, stop))


async def run_candidate_imports() -> int:
    """Read and add one page of the oldest import that is due. Returns people added."""
    async with unscoped_tx() as conn:
        job = await (await conn.execute("select * from claim_candidate_import()")).fetchone()
    if job is None:
        return 0
    principal = Principal(job["org_id"], job["created_by"])
    async with tenant_tx(principal) as conn:
        allowed = await (await conn.execute("select is_org_admin() as ok")).fetchone()
    if not allowed or not allowed["ok"]:
        await _hold(
            job["id"], "The administrator who started this import no longer has access.", True
        )
        return 0
    try:
        creds = Credentials(
            job["source"], open_key(job["credentials_sealed"] or ""), job["account"]
        )
    except (sealing.CannotOpen, sealing.KeysUnusable) as exc:
        await _hold(job["id"], str(exc), True)
        return 0

    counts = Counts()
    async with ats_imports.http_client() as client:
        try:
            page = await ats_imports.read_page(client, creds, job["cursor"])
        except SourceRefused as exc:
            await _hold(job["id"], str(exc), True)
            return 0
        except SourceUnavailable as exc:
            await _hold(job["id"], str(exc), False)
            return 0
        source_id = await _source_id(principal, job["source"])
        for person in page.people:
            outcome, candidate_id = await add_person(
                principal, job["id"], job["source"], person, source_id
            )
            tally = "duplicates" if outcome == "duplicate" else outcome
            setattr(counts, tally, getattr(counts, tally) + 1)
            if outcome == "imported" and candidate_id and job["include_cvs"]:
                cv = await ats_imports.read_resume(client, creds, person)
                if cv and await attach_cv(principal, candidate_id, cv):
                    counts.cvs += 1

    async with unscoped_tx() as conn:
        await conn.execute(
            "select advance_candidate_import(%s, %s, %s, %s, %s, %s, %s, %s)",
            (
                job["id"],
                page.next_cursor,
                page.next_cursor is None,
                counts.imported,
                counts.duplicates,
                counts.skipped,
                counts.cvs,
                counts.failed,
            ),
        )
    return counts.imported
