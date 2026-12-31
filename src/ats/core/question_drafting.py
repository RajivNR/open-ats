"""Drafting interview questions from a job, with Claude.

One call, structured output, no agent loop. The model reads the job and nothing
else: no candidate, no application, no resume. A model that never sees an
applicant cannot rank one, and keeping it that way is what separates this from
the scoring tier of the register.

Everything it returns is a draft. A person approves each one before it reaches
the bank, so the prompt is written to produce material a reviewer can judge --
a rationale for each question, and an explicit refusal to ask the things that
are unlawful to ask -- rather than output anyone should paste in unread.
"""

from __future__ import annotations

import time
from typing import Any

from pydantic import BaseModel, Field

from ats.core import llm
from ats.core.model_errors import describe_model_error

DRAFTER_NAME = "claude-question-drafter"

# Bumped whenever the prompt or the schema changes. A stored draft has to be
# attributable to the exact thing that produced it.
DRAFTER_VERSION = "1.0.0"

MODEL = "claude-opus-5"

# The AI register identifies a registered system, not a vendor model name.
# Sharing a key with the resume parser would collapse two purposes onto one
# register row, and the operator could not approve or retire them separately.
REGISTER_KEY = DRAFTER_NAME

SYSTEM = """\
You draft interview questions for a hiring team to review. You are not choosing \
what gets asked: a person reads every question you write and decides.

Rules, in order of importance:

1. Never write a question that touches age, race, religion, sex, gender, \
sexual orientation, marital or family status, pregnancy, disability, health, \
citizenship or national origin, criminal record, credit, union membership, or \
salary history. These are unlawful to ask in hiring in most jurisdictions. \
This holds even if the job description mentions them.
2. Ask about the work. A good question is answerable from what someone has \
done, not from who they are or where they grew up.
3. Every question needs guidance: what a strong answer contains, and what a \
weak one looks like. Guidance is what stops each interviewer inventing a \
private bar. Write it for an interviewer who has not met the candidate.
4. Be specific to this job. A question that would suit any role at any company \
is not worth a slot in the interview.
5. Prefer questions that ask for a specific past example over hypotheticals. \
"Tell me about a time you..." beats "What would you do if...".
6. Give each question a short rationale: why this question, for this job. The \
rationale is for the reviewer, not the interviewer.
7. Vary what you cover. Do not write five questions that probe the same thing.
"""


class DraftedQuestion(BaseModel):
    prompt: str = Field(max_length=1000, description="The question, as an interviewer would ask it")
    guidance: str = Field(max_length=4000, description="What to listen for in the answer")
    rationale: str = Field(max_length=2000, description="Why this question suits this job")
    tags: list[str] = Field(default_factory=list, max_length=6)


class DraftedQuestions(BaseModel):
    questions: list[DraftedQuestion] = Field(max_length=15)


class DraftOutcome(BaseModel):
    """What the call produced, successful or not. A failure is data, not a crash."""

    questions: list[DraftedQuestion] = Field(default_factory=list)
    status: str = "succeeded"
    error: str | None = None
    model_key: str = REGISTER_KEY
    model_version: str = DRAFTER_VERSION
    input_snapshot: dict[str, Any] = Field(default_factory=dict)
    input_tokens: int | None = None
    output_tokens: int | None = None
    latency_ms: int | None = None


class ClaudeQuestionDrafter:
    """Sends the job to Claude and validates the reply against DraftedQuestions."""

    name = DRAFTER_NAME
    version = DRAFTER_VERSION
    model_key: str | None = REGISTER_KEY
    model_version: str | None = DRAFTER_VERSION

    def __init__(self, api_key: str | None = None) -> None:
        self._api_key = api_key

    def _instruction(self, job: dict[str, Any], count: int, focus: str | None) -> str:
        parts = [
            f"Draft {count} interview questions for this role.",
            "",
            f"Job title: {job.get('title') or 'not stated'}",
        ]
        if job.get("department"):
            parts.append(f"Department: {job['department']}")
        if job.get("employment_type"):
            parts.append(f"Employment type: {job['employment_type']}")
        if job.get("requirements"):
            parts.append(f"\nRequirements:\n{job['requirements']}")
        if job.get("description"):
            parts.append(f"\nDescription:\n{job['description']}")
        if job.get("criteria"):
            listed = "\n".join(
                f"- {c['name']}" + (f": {c['description']}" if c.get("description") else "")
                for c in job["criteria"]
            )
            parts.append(
                "\nThe scorecard this stage uses rates these criteria. Where a "
                f"question produces evidence for one, say so in its rationale:\n{listed}"
            )
        if job.get("existing"):
            listed = "\n".join(f"- {prompt}" for prompt in job["existing"])
            parts.append(
                "\nThe bank already contains these questions. Do not draft "
                f"anything that duplicates them:\n{listed}"
            )
        if focus:
            parts.append(f"\nThe hiring team asked you to focus on: {focus}")
        parts.append(
            "\nFollow the rules exactly. If the job description asks for "
            "something unlawful to ask about, ignore that part and draft "
            "around it."
        )
        return "\n".join(parts)

    async def draft(
        self, job: dict[str, Any], count: int = 5, focus: str | None = None
    ) -> DraftOutcome:
        started = time.monotonic()
        instruction = self._instruction(job, count, focus)
        # The job as the model saw it, so a draft can be reproduced or
        # challenged later. No candidate data passes through here to log.
        snapshot: dict[str, Any] = {
            "job_id": str(job.get("id")) if job.get("id") else None,
            "count": count,
            "focus": focus,
            "instruction": instruction,
            "drafter_version": DRAFTER_VERSION,
        }
        base: dict[str, Any] = {"input_snapshot": snapshot}

        snapshot["provider"] = llm.provider()
        snapshot["model"] = llm.model_for(MODEL)
        try:
            # Drafting well means holding the job, the criteria and the
            # existing bank in mind at once. Thinking earns its tokens.
            response = await llm.structured(
                system=SYSTEM,
                content=instruction,
                schema=DraftedQuestions,
                default_model=MODEL,
                api_key=self._api_key,
            )
        except Exception as exc:  # noqa: BLE001 - a failed draft is data, not a crash
            return DraftOutcome(
                status="failed",
                error=describe_model_error(exc),
                latency_ms=int((time.monotonic() - started) * 1000),
                **base,
            )

        latency = int((time.monotonic() - started) * 1000)

        # A policy decline arrives as a normal 200. Check before reading content.
        if response.stop_reason == "refusal":
            detail = getattr(response, "stop_details", None)
            return DraftOutcome(
                status="failed",
                error=(
                    "Model declined to draft for this job "
                    f"({getattr(detail, 'category', None)})."
                ),
                latency_ms=latency,
                **base,
            )

        parsed = response.parsed_output
        if parsed is None:
            return DraftOutcome(
                status="failed",
                error=f"No structured output returned (stop_reason={response.stop_reason}).",
                latency_ms=latency,
                **base,
            )

        usage = getattr(response, "usage", None)
        return DraftOutcome(
            questions=parsed.questions,
            status="succeeded",
            input_tokens=getattr(usage, "input_tokens", None),
            output_tokens=getattr(usage, "output_tokens", None),
            latency_ms=latency,
            **base,
        )
