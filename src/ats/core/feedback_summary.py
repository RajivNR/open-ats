"""Synthesising a panel's interview feedback with Claude.

One call, structured output, no agent loop. The model reads scorecards that
have already been submitted and nothing else -- no resume, no name, no
demographic field, no prior stage's decision.

The failure mode worth designing against is not hallucination. It is averaging:
a synthesis that turns three yes votes and one serious reservation into
"generally positive" has destroyed the single most useful thing in the file.
So the output is shaped to keep disagreement structurally separate from
agreement, the prompt is told to name the dissenter's point even when it is
alone, and the model is forbidden from recommending an outcome. The decision
stays with the person who has to defend it.
"""

from __future__ import annotations

import time
from typing import Any

from pydantic import BaseModel, Field

from ats.core import llm
from ats.core.model_errors import describe_model_error

SUMMARISER_NAME = "claude-feedback-summariser"

# Bumped whenever the prompt or the schema changes.
SUMMARISER_VERSION = "1.0.0"

MODEL = "claude-opus-5"

# The AI register identifies a registered system, not a vendor model name.
# Sharing a key with another purpose would collapse them onto one register
# row, and an operator could not approve or retire them separately.
REGISTER_KEY = SUMMARISER_NAME

SYSTEM = """\
You summarise interview feedback that a hiring team has already written, so a \
hiring manager can read a panel's assessment quickly. You are not assessing the \
candidate and you are not deciding anything.

Rules, in order of importance:

1. Never recommend an outcome. Do not say hire, do not say reject, do not say \
"a strong candidate" or "a weak candidate", do not suggest a next step. If you \
find yourself writing a verdict, you have misunderstood the task.
2. Never average. If three interviewers were positive and one had a serious \
reservation, that reservation is the most important thing in the file, and it \
goes in `split` with the interviewer's own words. A lone dissenting voice is \
never a rounding error. Do not soften it, do not bury it in a clause, and do \
not describe the panel as aligned when one person was not.
3. Quote rather than paraphrase. Attribute each point to the interviewer who \
made it, by name. A reader must be able to go back to the scorecard and find \
what you are referring to.
4. Never infer beyond what was written. If nobody probed something, it goes in \
`unresolved`, not into a guess. If the feedback is thin, say it is thin.
5. Never mention or infer age, race, religion, sex, gender, sexual orientation, \
marital or family status, pregnancy, disability, health, citizenship, national \
origin, criminal record, or accent, even if an interviewer wrote about one. If \
an interviewer's comment rests on one of these, put that in `unresolved` and \
describe it as a comment that needs review, without repeating the detail.
6. Do not repeat a candidate's personal contact details.

`summary` is at most four sentences: what the panel examined and where the \
weight of evidence sits, with no verdict. Everything else belongs in the lists.
"""


class Point(BaseModel):
    point: str = Field(max_length=1000, description="The observation, quoting where possible")
    interviewers: list[str] = Field(
        default_factory=list, max_length=20, description="Who made it, by name"
    )


class SplitPoint(BaseModel):
    point: str = Field(max_length=1000, description="What the panel did not agree on")
    positions: list[str] = Field(
        default_factory=list,
        max_length=20,
        description="Each position, attributed, in the interviewer's own words",
    )


class PanelSynthesis(BaseModel):
    summary: str = Field(max_length=8000)
    agreed: list[Point] = Field(default_factory=list, max_length=20)
    split: list[SplitPoint] = Field(default_factory=list, max_length=20)
    unresolved: list[Point] = Field(default_factory=list, max_length=20)


class SummaryOutcome(BaseModel):
    """What the call produced. A failure is data, not a crash."""

    synthesis: PanelSynthesis | None = None
    status: str = "succeeded"
    error: str | None = None
    model_key: str = REGISTER_KEY
    model_version: str = SUMMARISER_VERSION
    input_snapshot: dict[str, Any] = Field(default_factory=dict)
    input_tokens: int | None = None
    output_tokens: int | None = None
    latency_ms: int | None = None


class ClaudeFeedbackSummariser:
    """Sends submitted scorecards to Claude and validates the reply."""

    name = SUMMARISER_NAME
    version = SUMMARISER_VERSION
    model_key: str | None = REGISTER_KEY
    model_version: str | None = SUMMARISER_VERSION

    def __init__(self, api_key: str | None = None) -> None:
        self._api_key = api_key

    def _instruction(self, panel: list[dict[str, Any]], stage: str | None) -> str:
        parts = [
            f"Summarise the interview feedback below.{f' Stage: {stage}.' if stage else ''}",
            f"There {'is' if len(panel) == 1 else 'are'} {len(panel)} submitted "
            f"scorecard{'' if len(panel) == 1 else 's'}.",
        ]
        if len(panel) == 1:
            parts.append(
                "Only one interviewer has submitted. There is no panel to compare, "
                "so say so plainly in the summary and leave `split` empty."
            )
        for card in panel:
            parts.append(f"\n--- {card['interviewer']} ---")
            if card.get("interview_title"):
                parts.append(f"Interview: {card['interview_title']}")
            if card.get("overall"):
                parts.append(f"Recommendation: {card['overall']}")
            if card.get("summary"):
                parts.append(f"Their summary: {card['summary']}")
            for answer in card.get("answers", []):
                value = answer.get("value")
                line = f"- {answer['name']}: {value}"
                if answer.get("note"):
                    line += f" — {answer['note']}"
                parts.append(line)
            for note in card.get("question_notes", []):
                parts.append(f"- Asked: {note['prompt']}")
                if note.get("note"):
                    parts.append(f"  Heard: {note['note']}")
        parts.append(
            "\nFollow the rules exactly. Do not recommend an outcome. Put every "
            "disagreement in `split`, including one held by a single interviewer."
        )
        return "\n".join(parts)

    async def summarise(
        self, panel: list[dict[str, Any]], stage: str | None = None
    ) -> SummaryOutcome:
        started = time.monotonic()
        instruction = self._instruction(panel, stage)
        # What the model saw, so the output can be reproduced or challenged. The
        # feedback is already stored once on the scorecards; this keeps the
        # rendered prompt rather than a second copy of every field.
        snapshot: dict[str, Any] = {
            "stage": stage,
            "scorecard_count": len(panel),
            "instruction": instruction,
            "summariser_version": SUMMARISER_VERSION,
        }
        base: dict[str, Any] = {"input_snapshot": snapshot}

        snapshot["provider"] = llm.provider()
        snapshot["model"] = llm.model_for(MODEL)
        try:
            # Holding four assessments apart without averaging them is
            # exactly the kind of work thinking is for.
            response = await llm.structured(
                system=SYSTEM,
                content=instruction,
                schema=PanelSynthesis,
                default_model=MODEL,
                api_key=self._api_key,
            )
        except Exception as exc:  # noqa: BLE001 - a failed call is data, not a crash
            return SummaryOutcome(
                status="failed",
                error=describe_model_error(exc),
                latency_ms=int((time.monotonic() - started) * 1000),
                **base,
            )

        latency = int((time.monotonic() - started) * 1000)

        if response.stop_reason == "refusal":
            detail = getattr(response, "stop_details", None)
            return SummaryOutcome(
                status="failed",
                error=(
                    "Model declined to summarise this feedback "
                    f"({getattr(detail, 'category', None)})."
                ),
                latency_ms=latency,
                **base,
            )

        parsed = response.parsed_output
        if parsed is None:
            return SummaryOutcome(
                status="failed",
                error=f"No structured output returned (stop_reason={response.stop_reason}).",
                latency_ms=latency,
                **base,
            )

        usage = getattr(response, "usage", None)
        return SummaryOutcome(
            synthesis=parsed,
            status="succeeded",
            input_tokens=getattr(usage, "input_tokens", None),
            output_tokens=getattr(usage, "output_tokens", None),
            latency_ms=latency,
            **base,
        )
