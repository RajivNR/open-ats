"""Questions a job asks applicants, managed by whoever manages the job.

A question can set a requirement, and an answer that misses it is flagged for
the hiring team rather than rejected: see migration 0051. Candidates answer on
the careers site (routers/careers.py); the team reads answers on the profile.
"""

from __future__ import annotations

import datetime as dt
import secrets
import uuid
from typing import Annotated, Literal

import psycopg
from fastapi import APIRouter, Depends, HTTPException, status
from psycopg.rows import DictRow
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from ats.api.deps import Caller, Tx, require_role
from ats.api.routers.jobs import Manager, _require_manage
from ats.core.auth import SessionContext

router = APIRouter(prefix="/jobs", tags=["jobs"])
Admin = Annotated[SessionContext, Depends(require_role("owner", "admin"))]

QuestionKind = Literal[
    "short_text", "long_text", "yes_no", "single_choice", "multiple_choice", "number"
]
CHOICE_KINDS = {"single_choice", "multiple_choice"}
MAX_QUESTIONS = 30


class OptionInput(BaseModel):
    # Present for an option that already exists, so earlier answers keep their meaning.
    id: str | None = Field(default=None, max_length=40)
    label: str = Field(min_length=1, max_length=200)
    # Single choice only: choosing this option meets the requirement.
    accepted: bool = False


class QuestionInput(BaseModel):
    prompt: str = Field(min_length=1, max_length=500)
    help_text: str | None = Field(default=None, max_length=1000)
    kind: QuestionKind
    is_required: bool = False
    options: list[OptionInput] = Field(default_factory=list, max_length=50)
    # Yes/no only: the answer that meets the requirement.
    required_answer: Literal["yes", "no"] | None = None
    # Number only: the lowest answer that meets the requirement.
    minimum_number: float | None = Field(default=None, ge=-1e9, le=1e9)


class Option(BaseModel):
    id: str
    label: str
    accepted: bool


class Question(BaseModel):
    id: uuid.UUID
    position: int
    prompt: str
    help_text: str | None
    kind: QuestionKind
    is_required: bool
    options: list[Option]
    required_answer: Literal["yes", "no"] | None
    minimum_number: float | None
    # How many applications have answered it. An answered question can be
    # reworded, but not deleted or changed to another kind.
    answers: int
    # True when this is a copy of a library question. The copy is still the
    # job's own: editing it changes nothing anywhere else.
    from_library: bool = False


class Removed(BaseModel):
    status: Literal["deleted", "retired"]


class Order(BaseModel):
    question_ids: list[uuid.UUID]


_COLUMNS = """
    q.id, q.position, q.prompt, q.help_text, q.kind::text as kind, q.is_required,
    q.options, q.accepted_answers, q.minimum_number, q.library_question_id is not null
      as from_library,
    (select count(*) from application_answer ans where ans.question_id = q.id) as answers
"""


def _question(row: DictRow) -> Question:
    accepted = set(row["accepted_answers"] or [])
    options = [
        Option(id=str(o["id"]), label=str(o["label"]), accepted=o["id"] in accepted)
        for o in row["options"]
    ]
    required_answer: Literal["yes", "no"] | None = None
    if row["kind"] == "yes_no" and accepted:
        required_answer = "yes" if "yes" in accepted else "no"
    minimum = row["minimum_number"]
    return Question(
        id=row["id"],
        position=row["position"],
        prompt=row["prompt"],
        help_text=row["help_text"],
        kind=row["kind"],
        is_required=row["is_required"],
        options=options,
        required_answer=required_answer,
        minimum_number=float(minimum) if minimum is not None else None,
        answers=row["answers"],
        from_library=row["from_library"],
    )


def _stored(body: QuestionInput, existing: list[dict[str, str]]) -> dict[str, object]:
    """Validate a question and turn it into columns, keeping existing option ids."""
    prompt = body.prompt.strip()
    if not prompt:
        raise HTTPException(422, "Write the question.")
    help_text = (body.help_text or "").strip() or None

    options: list[dict[str, str]] = []
    accepted: list[str] | None = None
    if body.kind in CHOICE_KINDS:
        labels = [o.label.strip() for o in body.options]
        if len([label for label in labels if label]) < 2:
            raise HTTPException(422, "A choice question needs at least two options.")
        if len({label.casefold() for label in labels}) != len(labels) or "" in labels:
            raise HTTPException(422, "Each option needs its own label.")
        known = {o["id"] for o in existing}
        for option, label in zip(body.options, labels, strict=True):
            option_id = option.id if option.id in known else secrets.token_hex(4)
            options.append({"id": option_id, "label": label})
        chosen = [o["id"] for o, given in zip(options, body.options, strict=True) if given.accepted]
        if chosen and body.kind != "single_choice":
            raise HTTPException(422, "Only single-choice questions can set a requirement.")
        if chosen and len(chosen) == len(options):
            raise HTTPException(
                422, "If every option meets the requirement, leave the requirement off."
            )
        accepted = chosen or None
    elif body.options:
        raise HTTPException(422, "Only choice questions have options.")

    if body.required_answer is not None:
        if body.kind != "yes_no":
            raise HTTPException(422, "Only yes/no questions can require an answer.")
        accepted = [body.required_answer]
    if body.minimum_number is not None and body.kind != "number":
        raise HTTPException(422, "Only number questions can set a minimum.")

    return {
        "prompt": prompt,
        "help_text": help_text,
        "kind": body.kind,
        "is_required": body.is_required,
        "options": Jsonb(options),
        "accepted_answers": accepted,
        "minimum_number": body.minimum_number,
    }


async def _visible(conn: Tx, job_id: uuid.UUID) -> None:
    row = await (await conn.execute("select id from job where id = %s", (job_id,))).fetchone()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such requisition.")


async def _one(conn: Tx, job_id: uuid.UUID, question_id: uuid.UUID) -> Question:
    row = await (
        await conn.execute(
            f"select {_COLUMNS} from job_question q"
            " where q.id = %s and q.job_id = %s and q.retired_at is null",
            (question_id, job_id),
        )
    ).fetchone()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such question.")
    return _question(row)


@router.get("/{job_id}/questions", response_model=list[Question])
async def list_questions(job_id: uuid.UUID, conn: Tx, caller: Caller) -> list[Question]:
    """The questions applicants are asked, in order. Retired ones are left out."""
    await _visible(conn, job_id)
    rows = await (
        await conn.execute(
            f"select {_COLUMNS} from job_question q"
            " where q.job_id = %s and q.retired_at is null order by q.position, q.created_at",
            (job_id,),
        )
    ).fetchall()
    return [_question(row) for row in rows]


async def _insert(
    conn: Tx, caller: Caller, job_id: uuid.UUID, bodies: list[QuestionInput]
) -> list[uuid.UUID]:
    """Add questions after the existing ones, all or none.

    Every question is validated before any is written, so a batch with one bad
    question leaves the job exactly as it was.
    """
    await _visible(conn, job_id)
    await _require_manage(conn, job_id)
    await conn.execute("select id from job where id = %s for update", (job_id,))
    count = await (
        await conn.execute(
            "select count(*) as n, coalesce(max(position), -1) + 1 as next from job_question"
            " where job_id = %s and retired_at is null",
            (job_id,),
        )
    ).fetchone()
    assert count is not None
    if count["n"] + len(bodies) > MAX_QUESTIONS:
        raise HTTPException(422, f"A job can ask at most {MAX_QUESTIONS} questions.")
    stored = [_stored(body, []) for body in bodies]
    ids: list[uuid.UUID] = []
    for offset, values in enumerate(stored):
        row = await (
            await conn.execute(
                "insert into job_question (org_id, job_id, position, prompt, help_text, kind,"
                " is_required, options, accepted_answers, minimum_number, created_by)"
                " values (%(org)s, %(job)s, %(position)s, %(prompt)s, %(help_text)s, %(kind)s,"
                " %(is_required)s, %(options)s, %(accepted_answers)s, %(minimum_number)s, %(user)s)"
                " returning id",
                {
                    **values,
                    "org": caller.org_id,
                    "job": job_id,
                    "position": count["next"] + offset,
                    "user": caller.user_id,
                },
            )
        ).fetchone()
        assert row is not None
        ids.append(row["id"])
    return ids


@router.post("/{job_id}/questions", response_model=Question, status_code=status.HTTP_201_CREATED)
async def add_question(
    job_id: uuid.UUID, body: QuestionInput, conn: Tx, caller: Caller, manager: Manager
) -> Question:
    [question_id] = await _insert(conn, caller, job_id, [body])
    return await _one(conn, job_id, question_id)


class QuestionBatch(BaseModel):
    questions: list[QuestionInput] = Field(min_length=1, max_length=MAX_QUESTIONS)


@router.post(
    "/{job_id}/questions/batch",
    response_model=list[Question],
    status_code=status.HTTP_201_CREATED,
)
async def add_questions(
    job_id: uuid.UUID, body: QuestionBatch, conn: Tx, caller: Caller, manager: Manager
) -> list[Question]:
    """Add several questions at once: a ready-made set, another job's, or a quick list.

    Returns the job's full list, in order.
    """
    await _insert(conn, caller, job_id, body.questions)
    return await list_questions(job_id, conn, caller)


@router.put("/{job_id}/questions/{question_id}", response_model=Question)
async def edit_question(
    job_id: uuid.UUID,
    question_id: uuid.UUID,
    body: QuestionInput,
    conn: Tx,
    caller: Caller,
    manager: Manager,
) -> Question:
    """Change a question. Applicants who already answered keep the wording they saw."""
    await _require_manage(conn, job_id)
    current = await (
        await conn.execute(
            "select q.kind::text as kind, q.options,"
            " exists(select 1 from application_answer ans where ans.question_id = q.id) as answered"
            " from job_question q where q.id = %s and q.job_id = %s and q.retired_at is null"
            " for update",
            (question_id, job_id),
        )
    ).fetchone()
    if current is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such question.")
    if current["answered"] and current["kind"] != body.kind:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "People have answered this question, so it cannot change kind. "
            "Remove it and add a new one instead.",
        )
    values = _stored(body, current["options"])
    await conn.execute(
        "update job_question set prompt = %(prompt)s, help_text = %(help_text)s,"
        " kind = %(kind)s, is_required = %(is_required)s, options = %(options)s,"
        " accepted_answers = %(accepted_answers)s, minimum_number = %(minimum_number)s"
        " where id = %(id)s",
        {**values, "id": question_id},
    )
    return await _one(conn, job_id, question_id)


@router.delete("/{job_id}/questions/{question_id}", response_model=Removed)
async def remove_question(
    job_id: uuid.UUID, question_id: uuid.UUID, conn: Tx, caller: Caller, manager: Manager
) -> Removed:
    """Stop asking a question. One nobody has answered is deleted; others are retired."""
    await _require_manage(conn, job_id)
    retired = await (
        await conn.execute(
            "update job_question q set retired_at = now()"
            " where q.id = %s and q.job_id = %s and q.retired_at is null"
            " and exists(select 1 from application_answer ans where ans.question_id = q.id)"
            " returning q.id",
            (question_id, job_id),
        )
    ).fetchone()
    if retired is not None:
        return Removed(status="retired")
    deleted = await (
        await conn.execute(
            "delete from job_question where id = %s and job_id = %s and retired_at is null"
            " returning id",
            (question_id, job_id),
        )
    ).fetchone()
    if deleted is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such question.")
    return Removed(status="deleted")


@router.put("/{job_id}/question-order", response_model=list[Question])
async def reorder_questions(
    job_id: uuid.UUID, body: Order, conn: Tx, caller: Caller, manager: Manager
) -> list[Question]:
    """Put the questions in this order. Every current question must be listed once."""
    await _visible(conn, job_id)
    await _require_manage(conn, job_id)
    current = await (
        await conn.execute(
            "select id from job_question where job_id = %s and retired_at is null for update",
            (job_id,),
        )
    ).fetchall()
    if sorted(r["id"] for r in current) != sorted(body.question_ids) or len(
        set(body.question_ids)
    ) != len(body.question_ids):
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "The questions changed while you were editing. Reload and try again.",
        )
    for position, question_id in enumerate(body.question_ids):
        await conn.execute(
            "update job_question set position = %s where id = %s", (position, question_id)
        )
    return await list_questions(job_id, conn, caller)


# ---------------------------------------------------------------------------
# The library shared across jobs
# ---------------------------------------------------------------------------

library = APIRouter(prefix="/application-question-library", tags=["jobs"])

_LIBRARY_COLUMNS = """
    q.id, q.prompt, q.help_text, q.kind::text as kind, q.options, q.accepted_answers,
    q.minimum_number, q.is_required, q.retired_at,
    (select count(distinct j.job_id) from job_question j where j.library_question_id = q.id)
      as used_by_jobs
"""


class LibraryQuestion(BaseModel):
    id: uuid.UUID
    prompt: str
    help_text: str | None
    kind: QuestionKind
    is_required: bool
    options: list[Option]
    required_answer: Literal["yes", "no"] | None
    minimum_number: float | None
    # How many jobs have taken a copy. The copies are independent of this row.
    used_by_jobs: int
    retired_at: dt.datetime | None


def _library_question(row: DictRow) -> LibraryQuestion:
    accepted = set(row["accepted_answers"] or [])
    minimum = row["minimum_number"]
    return LibraryQuestion(
        id=row["id"],
        prompt=row["prompt"],
        help_text=row["help_text"],
        kind=row["kind"],
        is_required=row["is_required"],
        options=[
            Option(id=str(o["id"]), label=str(o["label"]), accepted=o["id"] in accepted)
            for o in row["options"]
        ],
        required_answer=(
            ("yes" if "yes" in accepted else "no")
            if row["kind"] == "yes_no" and accepted
            else None
        ),
        minimum_number=float(minimum) if minimum is not None else None,
        used_by_jobs=row["used_by_jobs"],
        retired_at=row["retired_at"],
    )


async def _library_one(conn: Tx, question_id: uuid.UUID) -> LibraryQuestion:
    row = await (
        await conn.execute(
            f"select {_LIBRARY_COLUMNS} from application_question_library q where q.id = %s",  # noqa: S608
            (question_id,),
        )
    ).fetchone()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such question in the library.")
    return _library_question(row)


@library.get("", response_model=list[LibraryQuestion])
async def list_library(
    conn: Tx, caller: Caller, include_retired: bool = False
) -> list[LibraryQuestion]:
    """The organization's shared questions. Anyone who can manage a job copies from it."""
    rows = await (
        await conn.execute(
            f"select {_LIBRARY_COLUMNS} from application_question_library q"  # noqa: S608
            " where %s or q.retired_at is null order by lower(q.prompt)",
            (include_retired,),
        )
    ).fetchall()
    return [_library_question(row) for row in rows]


@library.post("", response_model=LibraryQuestion, status_code=status.HTTP_201_CREATED)
async def add_to_library(
    body: QuestionInput, conn: Tx, caller: Caller, admin: Admin
) -> LibraryQuestion:
    """Add a question every job can ask. Administrators curate this, as they do
    the interview question bank.
    """
    values = _stored(body, [])
    try:
        row = await (
            await conn.execute(
                "insert into application_question_library (org_id, prompt, help_text, kind,"
                " is_required, options, accepted_answers, minimum_number, created_by)"
                " values (%(org)s, %(prompt)s, %(help_text)s, %(kind)s, %(is_required)s,"
                " %(options)s, %(accepted_answers)s, %(minimum_number)s, %(user)s) returning id",
                {**values, "org": caller.org_id, "user": caller.user_id},
            )
        ).fetchone()
    except psycopg.errors.UniqueViolation:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "The library already has that question."
        ) from None
    assert row is not None
    return await _library_one(conn, row["id"])


@library.put("/{question_id}", response_model=LibraryQuestion)
async def edit_library_question(
    question_id: uuid.UUID, body: QuestionInput, conn: Tx, caller: Caller, admin: Admin
) -> LibraryQuestion:
    """Change the shared wording. Jobs already asking a copy are not touched: what
    an applicant was asked stays what they were asked.
    """
    current = await (
        await conn.execute(
            "select options from application_question_library where id = %s"
            " and retired_at is null for update",
            (question_id,),
        )
    ).fetchone()
    if current is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such question in the library.")
    values = _stored(body, current["options"])
    try:
        await conn.execute(
            "update application_question_library set prompt = %(prompt)s,"
            " help_text = %(help_text)s, kind = %(kind)s, is_required = %(is_required)s,"
            " options = %(options)s, accepted_answers = %(accepted_answers)s,"
            " minimum_number = %(minimum_number)s where id = %(id)s",
            {**values, "id": question_id},
        )
    except psycopg.errors.UniqueViolation:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "The library already has that question."
        ) from None
    return await _library_one(conn, question_id)


@library.post("/{question_id}/restore", response_model=LibraryQuestion)
async def restore_library_question(
    question_id: uuid.UUID, conn: Tx, caller: Caller, admin: Admin
) -> LibraryQuestion:
    """Put a retired question back in the library, as it was worded when it left."""
    try:
        restored = await (
            await conn.execute(
                "update application_question_library set retired_at = null"
                " where id = %s and retired_at is not null returning id",
                (question_id,),
            )
        ).fetchone()
    except psycopg.errors.UniqueViolation:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "The library already has a question worded like this one. Remove or reword it first.",
        ) from None
    if restored is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No retired question like that.")
    return await _library_one(conn, question_id)


@library.delete("/{question_id}", response_model=Removed)
async def remove_from_library(
    question_id: uuid.UUID, conn: Tx, caller: Caller, admin: Admin
) -> Removed:
    """Take a question out of the library. One a job has copied is retired, so the
    copies keep their source; one nobody has taken is deleted.
    """
    retired = await (
        await conn.execute(
            "update application_question_library q set retired_at = now()"
            " where q.id = %s and q.retired_at is null"
            " and exists (select 1 from job_question j where j.library_question_id = q.id)"
            " returning q.id",
            (question_id,),
        )
    ).fetchone()
    if retired is not None:
        return Removed(status="retired")
    deleted = await (
        await conn.execute(
            "delete from application_question_library where id = %s and retired_at is null"
            " returning id",
            (question_id,),
        )
    ).fetchone()
    if deleted is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such question in the library.")
    return Removed(status="deleted")


class FromLibrary(BaseModel):
    library_question_ids: list[uuid.UUID] = Field(min_length=1, max_length=MAX_QUESTIONS)


@router.post(
    "/{job_id}/questions/from-library",
    response_model=list[Question],
    status_code=status.HTTP_201_CREATED,
)
async def copy_from_library(
    job_id: uuid.UUID, body: FromLibrary, conn: Tx, caller: Caller, manager: Manager
) -> list[Question]:
    """Take copies of library questions into this job, all or none.

    The copy is the job's own from then on: editing it changes nothing else, and
    editing the library later changes nothing here. A question the job already
    has a copy of is not added twice.
    """
    await _visible(conn, job_id)
    await _require_manage(conn, job_id)
    await conn.execute("select id from job where id = %s for update", (job_id,))
    rows = await (
        await conn.execute(
            "select id, prompt, help_text, kind, is_required, options, accepted_answers,"
            " minimum_number from application_question_library"
            " where id = any(%s) and retired_at is null",
            (body.library_question_ids,),
        )
    ).fetchall()
    found = {row["id"]: row for row in rows}
    if any(one not in found for one in body.library_question_ids):
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            "Some of those questions are no longer in the library. Reload and try again.",
        )
    already = {
        row["library_question_id"]
        for row in await (
            await conn.execute(
                "select library_question_id from job_question where job_id = %s"
                " and retired_at is null and library_question_id is not null",
                (job_id,),
            )
        ).fetchall()
    }
    wanted = [found[one] for one in body.library_question_ids if one not in already]
    if not wanted:
        return await list_questions(job_id, conn, caller)

    count = await (
        await conn.execute(
            "select count(*) as n, coalesce(max(position), -1) + 1 as next from job_question"
            " where job_id = %s and retired_at is null",
            (job_id,),
        )
    ).fetchone()
    assert count is not None
    if count["n"] + len(wanted) > MAX_QUESTIONS:
        raise HTTPException(422, f"A job can ask at most {MAX_QUESTIONS} questions.")
    for offset, source in enumerate(wanted):
        await conn.execute(
            "insert into job_question (org_id, job_id, position, prompt, help_text, kind,"
            " is_required, options, accepted_answers, minimum_number, library_question_id,"
            " created_by) values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (
                caller.org_id,
                job_id,
                count["next"] + offset,
                source["prompt"],
                source["help_text"],
                source["kind"],
                source["is_required"],
                Jsonb(source["options"]),
                source["accepted_answers"],
                source["minimum_number"],
                source["id"],
                caller.user_id,
            ),
        )
    return await list_questions(job_id, conn, caller)


@router.post(
    "/{job_id}/questions/{question_id}/to-library",
    response_model=LibraryQuestion,
    status_code=status.HTTP_201_CREATED,
)
async def save_to_library(
    job_id: uuid.UUID, question_id: uuid.UUID, conn: Tx, caller: Caller, admin: Admin
) -> LibraryQuestion:
    """Put a question this job asks into the library, so other jobs can ask it too."""
    await _require_manage(conn, job_id)
    source = await (
        await conn.execute(
            "select prompt, help_text, kind, is_required, options, accepted_answers,"
            " minimum_number, library_question_id from job_question"
            " where id = %s and job_id = %s and retired_at is null for update",
            (question_id, job_id),
        )
    ).fetchone()
    if source is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such question.")
    if source["library_question_id"] is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "This question came from the library.")
    try:
        row = await (
            await conn.execute(
                "insert into application_question_library (org_id, prompt, help_text, kind,"
                " is_required, options, accepted_answers, minimum_number, created_by)"
                " values (%s,%s,%s,%s,%s,%s,%s,%s,%s) returning id",
                (
                    caller.org_id,
                    source["prompt"],
                    source["help_text"],
                    source["kind"],
                    source["is_required"],
                    Jsonb(source["options"]),
                    source["accepted_answers"],
                    source["minimum_number"],
                    caller.user_id,
                ),
            )
        ).fetchone()
    except psycopg.errors.UniqueViolation:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "The library already has that question."
        ) from None
    assert row is not None
    # The job's copy now points at where it came from, like any other copy.
    await conn.execute(
        "update job_question set library_question_id = %s where id = %s", (row["id"], question_id)
    )
    return await _library_one(conn, row["id"])
