"""Staff-entered profiles and validated, repeatable CSV intake."""

from __future__ import annotations

import csv
import io
import uuid
from typing import Literal

import psycopg
from fastapi import APIRouter, HTTPException, UploadFile
from pydantic import BaseModel, Field, ValidationError, model_validator

from ats.api.deps import Caller, Tx
from ats.api.routers.candidates import (
    EducationPatch,
    ExperiencePatch,
    NewCandidate,
    NewSkill,
    Profile,
    Recruiter,
    _build_profile,
    _require_write,
)
from ats.core.candidate_creation import (
    DuplicateCandidateEmail,
    InactiveCandidateSource,
    create_candidate,
)

router = APIRouter(prefix="/candidates", tags=["candidate-management"])


class MergeRequest(BaseModel):
    source_candidate_id: uuid.UUID


@router.post("/{candidate_id}/merge", response_model=Profile)
async def merge_profile(
    candidate_id: uuid.UUID, body: MergeRequest, conn: Tx, caller: Caller
) -> Profile:
    try:
        await conn.execute(
            "select merge_candidates(%s,%s)", (candidate_id, body.source_candidate_id)
        )
    except psycopg.errors.InsufficientPrivilege:
        raise HTTPException(
            403, "Only administrators may consolidate candidate identities."
        ) from None
    except psycopg.errors.RestrictViolation as exc:
        raise HTTPException(409, str(exc).split("\n")[0]) from None
    return await _build_profile(conn, candidate_id)


class PersonPatch(BaseModel):
    first_name: str = Field(min_length=1, max_length=100)
    last_name: str = Field(min_length=1, max_length=100)
    preferred_name: str | None = Field(default=None, max_length=100)
    headline: str | None = Field(default=None, max_length=300)
    current_title: str | None = Field(default=None, max_length=200)
    current_company: str | None = Field(default=None, max_length=200)
    city: str | None = Field(default=None, max_length=200)
    region: str | None = Field(default=None, max_length=200)
    country_code: str | None = Field(default=None, pattern=r"^[A-Z]{2}$")


@router.patch("/{candidate_id}/person", response_model=Profile)
async def edit_person(
    candidate_id: uuid.UUID,
    body: PersonPatch,
    conn: Tx,
    caller: Caller,
) -> Profile:
    await _require_write(conn, candidate_id)
    fields = body.model_dump(exclude_unset=True)
    if any(not str(fields[key]).strip() for key in ("first_name", "last_name")):
        raise HTTPException(422, "Names cannot be blank.")
    await conn.execute(
        f"update candidate set {','.join(f'{key}=%s' for key in fields)} where id=%s",
        [*fields.values(), candidate_id],
    )
    return await _build_profile(conn, candidate_id)


class NewExperience(ExperiencePatch):
    company: str = Field(min_length=1, max_length=200)
    is_current: bool = False

    @model_validator(mode="after")
    def dates(self) -> NewExperience:
        if self.start_date and self.end_date and self.end_date < self.start_date:
            raise ValueError("End date must follow start date.")
        if self.is_current and self.end_date:
            raise ValueError("A current role cannot have an end date.")
        if not self.company.strip():
            raise ValueError("Company is required.")
        return self


class NewEducation(EducationPatch):
    institution: str = Field(min_length=1, max_length=200)

    @model_validator(mode="after")
    def dates(self) -> NewEducation:
        if self.start_date and self.end_date and self.end_date < self.start_date:
            raise ValueError("End date must follow start date.")
        if not self.institution.strip():
            raise ValueError("Institution is required.")
        return self


async def add_profile_row(
    table: str,
    candidate_id: uuid.UUID,
    body: BaseModel,
    conn: Tx,
    caller: Caller,
) -> Profile:
    await _require_write(conn, candidate_id)
    fields = body.model_dump()
    await conn.execute(
        f"insert into {table}(org_id,candidate_id,source,confirmed_at,position,{','.join(fields)})"
        f" select %s,%s,'recruiter',now(),coalesce(max(position),0)+10,"
        f"{','.join(['%s'] * len(fields))} from {table} where candidate_id=%s",
        [caller.org_id, candidate_id, *fields.values(), candidate_id],
    )
    return await _build_profile(conn, candidate_id)


@router.post("/{candidate_id}/experience", response_model=Profile, status_code=201)
async def add_experience(
    candidate_id: uuid.UUID,
    body: NewExperience,
    conn: Tx,
    caller: Caller,
) -> Profile:
    return await add_profile_row("candidate_work_experience", candidate_id, body, conn, caller)


@router.post("/{candidate_id}/education", response_model=Profile, status_code=201)
async def add_education(
    candidate_id: uuid.UUID,
    body: NewEducation,
    conn: Tx,
    caller: Caller,
) -> Profile:
    return await add_profile_row("candidate_education", candidate_id, body, conn, caller)


@router.post("/{candidate_id}/skills", response_model=Profile, status_code=201)
async def add_skill(candidate_id: uuid.UUID, body: NewSkill, conn: Tx, caller: Caller) -> Profile:
    await _require_write(conn, candidate_id)
    if not body.name.strip():
        raise HTTPException(422, "Skill name is required.")
    skill = await (
        await conn.execute(
            "insert into skill(org_id,name) values(%s,%s)"
            " on conflict(org_id,name) do update set name=excluded.name returning id",
            (caller.org_id, body.name.strip()),
        )
    ).fetchone()
    assert skill
    await conn.execute(
        "insert into candidate_skill(org_id,candidate_id,skill_id,source,confirmed_at)"
        " values(%s,%s,%s,'recruiter',now()) on conflict(candidate_id,skill_id) do nothing",
        (caller.org_id, candidate_id, skill["id"]),
    )
    return await _build_profile(conn, candidate_id)


class Contact(BaseModel):
    kind: Literal["email", "phone", "linkedin", "github", "portfolio", "website", "other"]
    value: str = Field(min_length=1, max_length=500)
    is_primary: bool = False


@router.post("/{candidate_id}/contacts", response_model=Profile, status_code=201)
async def add_contact(candidate_id: uuid.UUID, body: Contact, conn: Tx, caller: Caller) -> Profile:
    await _require_write(conn, candidate_id)
    await conn.execute("select id from candidate where id=%s for update", (candidate_id,))
    value = body.value.strip()
    if not value:
        raise HTTPException(422, "A contact value is required.")
    try:
        async with conn.transaction():
            if body.kind in {"email", "phone"}:
                table = "candidate_" + body.kind
                if body.kind == "email":
                    value = NewCandidate.valid_email(value)
                    await conn.execute(
                        "select pg_advisory_xact_lock(hashtextextended(%s,0))",
                        (str(caller.org_id) + value,),
                    )
                    duplicate = await (
                        await conn.execute(
                            "select candidate_email_in_use(%s,%s) as used",
                            (value, candidate_id),
                        )
                    ).fetchone()
                    if duplicate and duplicate["used"]:
                        raise HTTPException(409, "That email belongs to another candidate.")
                if body.is_primary:
                    await conn.execute(
                        f"update {table} set is_primary=false where candidate_id=%s",
                        (candidate_id,),
                    )
                await conn.execute(
                    f"insert into {table}(org_id,candidate_id,{body.kind},is_primary)"
                    " values(%s,%s,%s,%s)",
                    (caller.org_id, candidate_id, value, body.is_primary),
                )
            else:
                if not value.startswith(("https://", "http://")):
                    raise HTTPException(422, "Links must start with https:// or http://.")
                await conn.execute(
                    "insert into candidate_link(org_id,candidate_id,kind,url) values(%s,%s,%s,%s)",
                    (caller.org_id, candidate_id, body.kind, value),
                )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    except psycopg.errors.UniqueViolation:
        raise HTTPException(409, "This contact is already recorded.") from None
    return await _build_profile(conn, candidate_id)


RowKind = Literal["experience", "education", "skills", "emails", "phones", "links"]
ROW_TABLES = {
    "experience": "candidate_work_experience",
    "education": "candidate_education",
    "skills": "candidate_skill",
    "emails": "candidate_email",
    "phones": "candidate_phone",
    "links": "candidate_link",
}


@router.delete("/{candidate_id}/rows/{kind}/{row_id}", response_model=Profile)
async def delete_row(
    candidate_id: uuid.UUID,
    kind: RowKind,
    row_id: uuid.UUID,
    conn: Tx,
    caller: Caller,
) -> Profile:
    await _require_write(conn, candidate_id)
    deleted = await (
        await conn.execute(
            f"delete from {ROW_TABLES[kind]} where id=%s and candidate_id=%s returning id",
            (row_id, candidate_id),
        )
    ).fetchone()
    if not deleted:
        raise HTTPException(404, "No such profile row.")
    return await _build_profile(conn, candidate_id)


# Columns a CSV may add beyond first_name, last_name and email.
IMPORT_OPTIONAL = (
    "phone",
    "headline",
    "current_title",
    "current_company",
    "city",
    "region",
    "country_code",
    "linkedin_url",
)
IMPORT_COLUMN_NAMES = {
    "first_name": "First name",
    "last_name": "Last name",
    "email": "Email",
    "phone": "Phone",
    "headline": "Headline",
    "current_title": "Current title",
    "current_company": "Current company",
    "city": "City",
    "region": "Region",
    "country_code": "Country code",
    "linkedin_url": "LinkedIn address",
}


def _row_problem(exc: ValidationError) -> str:
    """The first thing wrong with a row, in words rather than a validator's."""
    error = exc.errors()[0]
    field = str(error["loc"][0]) if error["loc"] else ""
    name = IMPORT_COLUMN_NAMES.get(field, "A value")
    kind = error["type"]
    if kind in ("missing", "string_type", "string_too_short") and not error.get("input"):
        return f"{name} is missing."
    if kind == "string_too_long":
        return f"{name} is too long."
    if field == "country_code":
        return "Country code must be two capital letters, such as GB."
    message = str(error["msg"]).removeprefix("Value error, ")
    return f"{name}: {message}"


class ImportRow(BaseModel):
    row: int
    email: str
    status: Literal["ready", "imported", "duplicate", "invalid"]
    message: str | None = None
    candidate_id: uuid.UUID | None = None


class ImportResult(BaseModel):
    dry_run: bool
    rows: list[ImportRow]


@router.post("/import", response_model=ImportResult)
async def import_candidates(
    file: UploadFile,
    conn: Tx,
    caller: Caller,
    manager: Recruiter,
    dry_run: bool = True,
) -> ImportResult:
    raw = await file.read(2 * 1024 * 1024 + 1)
    if len(raw) > 2 * 1024 * 1024:
        raise HTTPException(413, "CSV files must be under 2 MB.")
    try:
        reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig")), strict=True)
        if not {"first_name", "last_name", "email"}.issubset(reader.fieldnames or []):
            raise HTTPException(
                422,
                "CSV needs first_name, last_name and email headers; "
                + ", ".join(IMPORT_OPTIONAL)
                + " are optional.",
            )
        records = list(reader)
    except (UnicodeDecodeError, csv.Error):
        raise HTTPException(422, "Upload a valid UTF-8 CSV file.") from None
    if not records or len(records) > 1000:
        raise HTTPException(422, "Import between 1 and 1,000 candidates at a time.")
    results = []
    seen: set[str] = set()
    for number, record in enumerate(records, 2):
        email = str(record.get("email") or "")
        try:
            person = NewCandidate.model_validate(
                {
                    key: (record.get(key) or "").strip() or None
                    for key in ("first_name", "last_name", "email", *IMPORT_OPTIONAL)
                }
            )
            await conn.execute(
                "select pg_advisory_xact_lock(hashtextextended(%s,0))",
                (str(caller.org_id) + person.email,),
            )
            exists = await (
                await conn.execute(
                    "select candidate_email_in_use(%s,null) as used",
                    (person.email,),
                )
            ).fetchone()
            if person.email in seen or (exists and exists["used"]):
                results.append(ImportRow(row=number, email=email, status="duplicate"))
                continue
            seen.add(person.email)
            if dry_run:
                results.append(ImportRow(row=number, email=email, status="ready"))
            else:
                async with conn.transaction():
                    candidate_id = await create_candidate(person, conn, caller)
                results.append(
                    ImportRow(
                        row=number,
                        email=email,
                        status="imported",
                        candidate_id=candidate_id,
                    )
                )
        except ValidationError as exc:
            results.append(
                ImportRow(row=number, email=email, status="invalid", message=_row_problem(exc))
            )
        except (DuplicateCandidateEmail, InactiveCandidateSource, psycopg.IntegrityError):
            results.append(
                ImportRow(
                    row=number,
                    email=email,
                    status="invalid",
                    message="This row could not be imported.",
                )
            )
    return ImportResult(dry_run=dry_run, rows=results)
