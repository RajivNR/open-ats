"""Recording dispositions.

The database owns the rules. A trigger derives stage and status from the log, a
check constraint refuses a rejection with no coded reason, and another trigger
refuses an automated decision from a high-risk model with no human review of
that exact run. See db/migrations/0004 and 0007.

This module does two things that belong above the database. It fills in the
from-stage so a caller never has to know it, and it turns constraint names into
errors a caller can act on. Without the second part every domain rule surfaces
to the user as a five-hundred.
"""

from __future__ import annotations

import enum
import uuid
from dataclasses import dataclass

import psycopg

from ats.db import Conn, Principal


class DecisionType(enum.StrEnum):
    APPLY = "apply"
    ADVANCE = "advance"
    REJECT = "reject"
    HOLD = "hold"
    RESUME = "resume"
    WITHDRAW = "withdraw"
    OFFER_EXTEND = "offer_extend"
    OFFER_ACCEPT = "offer_accept"
    OFFER_DECLINE = "offer_decline"
    HIRE = "hire"
    REOPEN = "reopen"


class DecisionRefused(Exception):
    """A decision the domain will not record, with the reason why."""

    def __init__(self, message: str, *, code: str) -> None:
        super().__init__(message)
        self.code = code


class ApplicationNotFound(Exception):
    pass


# Constraint and trigger names, mapped to what a caller should be told. Keyed on
# the identifiers in the migrations, so renaming one there breaks this loudly.
_REFUSALS: dict[str, tuple[str, str]] = {
    "decision_reason_required": (
        "reason_required",
        "This disposition needs a reason code. Rejections, withdrawals, holds "
        "and declined offers are never recorded without one.",
    ),
    "decision_automated_has_run": (
        "automated_needs_run",
        "A decision marked automated must reference the model run that drove it.",
    ),
    "decision_actor": (
        "actor_mismatch",
        "A decision attributed to a user must name that user, and one that is not must not.",
    ),
    "decision_correction": (
        "correction_note_required",
        "A decision that supersedes another must say why.",
    ),
}


@dataclass(frozen=True, slots=True)
class ApplicationState:
    """The projection the database rebuilt after the decision landed."""

    application_id: uuid.UUID
    status: str
    current_stage_id: uuid.UUID | None
    current_stage_name: str | None
    closed_at: object | None
    decision_id: uuid.UUID


def _translate(exc: psycopg.Error) -> Exception:
    text = str(exc)

    for name, (code, message) in _REFUSALS.items():
        if name in text:
            return DecisionRefused(message, code=code)

    # Raised by enforce_high_risk_oversight(). Matched on the message because a
    # trigger's exception carries no constraint name.
    if "EU AI Act Art. 14" in text:
        return DecisionRefused(
            "This decision is driven by a high-risk AI system, so it cannot be "
            "recorded until a human review of that model run exists.",
            code="human_review_required",
        )
    if "does not review model_run" in text:
        return DecisionRefused(
            "The human review supplied does not belong to the model run supplied.",
            code="review_run_mismatch",
        )
    if "did not accept the output of model_run" in text:
        return DecisionRefused(
            "The reviewer did not accept this model's output, so the system cannot "
            "make this decision. Record the reviewer's own decision instead.",
            code="review_not_accepted",
        )
    if "was not run on application" in text:
        return DecisionRefused(
            "The model run supplied was not run on this application.",
            code="run_application_mismatch",
        )
    if "did not succeed and cannot drive a decision" in text:
        return DecisionRefused(
            "The model run supplied did not complete, so it cannot drive a decision.",
            code="run_not_succeeded",
        )
    if "append-only" in text or "retained history" in text:
        return DecisionRefused(
            "This record is history and cannot be changed. Record a correcting decision instead.",
            code="append_only",
        )
    if isinstance(exc, psycopg.errors.RestrictViolation):
        return DecisionRefused(text.split("\n")[0], code="decision_invalid")
    if isinstance(exc, psycopg.errors.InsufficientPrivilege):
        return DecisionRefused("You cannot change this application.", code="forbidden")
    return exc


async def record(
    conn: Conn,
    principal: Principal,
    *,
    application_id: uuid.UUID,
    decision_type: DecisionType,
    to_stage_id: uuid.UUID | None = None,
    reason_code_id: uuid.UUID | None = None,
    note: str | None = None,
    is_automated: bool = False,
    model_run_id: uuid.UUID | None = None,
    human_review_id: uuid.UUID | None = None,
) -> ApplicationState:
    """Append one decision and return the state the database derived from it.

    The connection must already carry tenant context; see `db.tenant_tx`.
    """
    current = await (
        await conn.execute(
            "select current_stage_id from application where id = %s for update",
            (application_id,),
        )
    ).fetchone()
    if current is None:
        raise ApplicationNotFound(str(application_id))

    actor_kind = "system" if is_automated else "user"
    actor_user_id = None if is_automated else principal.user_id

    try:
        row = await (
            await conn.execute(
                """
                insert into decision (
                    org_id, application_id, decision_type, from_stage_id, to_stage_id,
                    reason_code_id, note, actor_kind, actor_user_id,
                    is_automated, model_run_id, human_review_id
                )
                values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                returning id
                """,
                (
                    principal.org_id,
                    application_id,
                    decision_type.value,
                    current["current_stage_id"],
                    to_stage_id,
                    reason_code_id,
                    note,
                    actor_kind,
                    actor_user_id,
                    is_automated,
                    model_run_id,
                    human_review_id,
                ),
            )
        ).fetchone()
    except psycopg.Error as exc:
        raise _translate(exc) from exc

    assert row is not None
    state = await (
        await conn.execute(
            """
            select a.id, a.status, a.current_stage_id, a.closed_at, s.name as stage_name
              from application a
              left join job_stage s on s.id = a.current_stage_id
             where a.id = %s
            """,
            (application_id,),
        )
    ).fetchone()
    assert state is not None

    return ApplicationState(
        application_id=state["id"],
        status=state["status"],
        current_stage_id=state["current_stage_id"],
        current_stage_name=state["stage_name"],
        closed_at=state["closed_at"],
        decision_id=row["id"],
    )
