"""AI help with writing, under the AI register (migration 0129).

Four assistants, each its own register entry so each is approved, paused
and audited on its own:

- job description: drafts a posting from the job's facts. No candidate data.
- candidate email: drafts an email to a candidate for a stated purpose.
- interview brief: what to probe in an interview, from the job and the
  candidate's work history. The candidate's name is never sent.
- notes summary: the team's notes on a candidate, summarised.

Every answer is a draft a person reads and changes. Nothing here sends,
saves to a record, scores or ranks.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, Field

from ats.core import llm
from ats.core.model_errors import describe_model_error

Purpose = Literal["job_description", "candidate_email", "interview_brief", "notes_summary"]
VERSION = "1.0.0"
MODEL = "claude-opus-5"

REGISTER: dict[Purpose, tuple[str, str, str]] = {
    # purpose -> (register key, ai_purpose, what it is called)
    "job_description": ("assist-job-description", "drafting", "Drafting job descriptions"),
    "candidate_email": ("assist-candidate-email", "drafting", "Drafting emails to candidates"),
    "interview_brief": ("assist-interview-brief", "summarization", "Interview briefs"),
    "notes_summary": ("assist-notes-summary", "summarization", "Summaries of the team's notes"),
}

SYSTEM = """\
You help a hiring team write. You produce a draft that a person will read, \
change and decide whether to use. Follow these rules:
1. Use only the facts given. Never invent requirements, benefits, pay, dates, \
names or anything about a person.
2. Plain, warm, specific English. Short sentences. No buzzwords, no hype.
3. Never judge, score, rank or recommend for or against a candidate, and never \
speculate about age, gender, ethnicity, health, family, religion or anything \
else protected by law.
4. If what you were given is not enough, write the draft with a clearly marked \
gap such as [add the start date] rather than guessing.
"""

TASKS: dict[Purpose, str] = {
    "job_description": (
        "Draft a job posting in Markdown: a short opening paragraph about the role, "
        "then '## What you'll do', '## What we're looking for' and '## How we hire'. "
        "Keep requirements to what the facts state; mark anything missing."
    ),
    "candidate_email": (
        "Draft an email to the candidate for the purpose given. A subject line on the "
        "first line as 'Subject: ...', then the body. Address them by first name. Keep "
        "it under 150 words. For a rejection, be kind and clear, give no reason beyond "
        "any reason given, and do not promise feedback."
    ),
    "interview_brief": (
        "Write a brief for an interviewer about to meet this candidate: three to six "
        "bullet points on what in their background to ask about, tied to the job's "
        "requirements and the questions assigned. Refer to them only as 'the candidate'. "
        "Do not assess them; say what to find out."
    ),
    "notes_summary": (
        "Summarise the team's notes on this candidate in five bullet points or fewer: "
        "what has happened, open questions, and agreed next steps. Attribute opinions "
        "to whoever wrote them. Do not add your own view."
    ),
}


class Draft(BaseModel):
    text: str = Field(max_length=12000)


@dataclass
class AssistOutcome:
    text: str | None
    status: Literal["succeeded", "failed"]
    error: str | None
    snapshot: dict[str, Any]
    latency_ms: int


def _facts(facts: dict[str, Any]) -> str:
    lines = []
    for key, value in facts.items():
        if value in (None, "", [], {}):
            continue
        if isinstance(value, list):
            value = "\n" + "\n".join(f"- {item}" for item in value)
        lines.append(f"{key.replace('_', ' ').capitalize()}: {value}")
    return "\n".join(lines)


async def draft(purpose: Purpose, facts: dict[str, Any], instructions: str | None) -> AssistOutcome:
    instruction = f"{TASKS[purpose]}\n\nFacts:\n{_facts(facts)}"
    if instructions and instructions.strip():
        instruction += f"\n\nThe person asking added: {instructions.strip()[:500]}"
    snapshot = {
        "purpose": purpose,
        "version": VERSION,
        "provider": llm.provider(),
        "model": llm.model_for(MODEL),
        "instruction": instruction,
    }
    started = time.monotonic()
    try:
        reply = await llm.structured(
            system=SYSTEM,
            content=instruction,
            schema=Draft,
            default_model=MODEL,
            max_tokens=4000,
            think=False,
        )
    except Exception as exc:  # noqa: BLE001 - a failed draft is data, not a crash
        return AssistOutcome(
            None,
            "failed",
            describe_model_error(exc),
            snapshot,
            int((time.monotonic() - started) * 1000),
        )
    latency = int((time.monotonic() - started) * 1000)
    if reply.stop_reason == "refusal" or reply.parsed_output is None:
        return AssistOutcome(
            None,
            "failed",
            "The model gave no usable draft. Try again or write it yourself.",
            snapshot,
            latency,
        )
    return AssistOutcome(reply.parsed_output.text.strip(), "succeeded", None, snapshot, latency)
