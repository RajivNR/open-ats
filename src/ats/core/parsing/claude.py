"""Resume parsing with Claude.

One call per document, structured output, no agent loop. Extraction is the
simplest tier of LLM work and does not need anything more.

The PDF goes to the model as a document block rather than as text we extracted
first. Layout carries meaning on a resume, and a two-column CV flattened to text
loses which dates belong to which employer.
"""

from __future__ import annotations

import asyncio
import base64
import time
from typing import Any

from ats.core import llm
from ats.core.model_errors import describe_model_error
from ats.core.parsing.types import ParsedResume, ParseOutcome

PARSER_NAME = "claude"

# Bumped whenever the prompt or the schema changes, because a stored parse has
# to be attributable to the exact thing that produced it. resume_parse keeps one
# row per attempt and this is how they are told apart.
PARSER_VERSION = "1.0.0"

MODEL = "claude-opus-5"

SYSTEM = """\
You extract structured data from resumes and CVs.

Rules, in order of importance:

1. Never infer. If the document does not state something, leave the field null. \
A plausible guess is worse than a blank, because this output pre-fills a form \
the candidate will confirm, and they will not catch an invention that looks right.
2. Quote rather than paraphrase. Job titles, employer names and skills go in as \
written, including capitalisation and punctuation.
3. Dates as written. Give YYYY, YYYY-MM or YYYY-MM-DD depending on what the \
document supports. Never pad a partial date with a made-up day or month.
4. A role with no end date and wording implying it continues is is_current true \
with end_date null.
5. Skills are named technologies, tools, languages and methods. Not soft skills, \
not sentences.
"""

INSTRUCTION = (
    "Extract this resume. Follow the rules exactly. Leave anything the document "
    "does not state as null."
)

_MEDIA = {
    "pdf": "application/pdf",
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
}


class ClaudeResumeParser:
    """Sends the document to Claude and validates the reply against ParsedResume."""

    name = PARSER_NAME
    version = PARSER_VERSION
    model_key: str | None = MODEL
    model_version: str | None = PARSER_VERSION

    def __init__(self, api_key: str | None = None) -> None:
        self._api_key = api_key

    def _content(self, data: bytes, mime_type: str, filename: str) -> list[dict[str, Any]]:
        suffix = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
        media = mime_type if mime_type in _MEDIA.values() else _MEDIA.get(suffix)

        if media == "application/pdf" and llm.reads_documents():
            block: dict[str, Any] = {
                "type": "document",
                "source": {
                    "type": "base64",
                    "media_type": "application/pdf",
                    "data": base64.standard_b64encode(data).decode("utf-8"),
                },
            }
        elif media in {"image/png", "image/jpeg"}:  # vision models on either API
            block = {
                "type": "image",
                "source": {
                    "type": "base64",
                    "media_type": media,
                    "data": base64.standard_b64encode(data).decode("utf-8"),
                },
            }
        else:
            # Plain text, or a format we did not recognise. Send it as text and
            # let the model deal with whatever encoding survived.
            from ats.core.parsing.heuristic import extract_text

            block = {"type": "text", "text": extract_text(data, mime_type, filename)}

        # Document before instruction: the model reads in order.
        return [block, {"type": "text", "text": INSTRUCTION}]

    async def parse(self, data: bytes, mime_type: str, filename: str) -> ParseOutcome:
        started = time.monotonic()
        base: dict[str, Any] = {
            "parser_name": PARSER_NAME,
            "parser_version": PARSER_VERSION,
            "model_key": llm.model_for(MODEL),
            "model_version": PARSER_VERSION,
        }

        try:
            # Resumes are messy: gaps, overlapping roles, contract work under
            # an agency name. Thinking is worth the tokens here.
            response = await llm.structured(
                system=SYSTEM,
                content=await asyncio.to_thread(self._content, data, mime_type, filename),
                schema=ParsedResume,
                default_model=MODEL,
                api_key=self._api_key,
            )
        except Exception as exc:  # noqa: BLE001 - a failed parse is data, not a crash
            return ParseOutcome(
                status="failed",
                error=describe_model_error(exc),
                latency_ms=int((time.monotonic() - started) * 1000),
                **base,
            )

        latency = int((time.monotonic() - started) * 1000)

        # A policy decline arrives as a normal 200. Check before reading content.
        if response.stop_reason == "refusal":
            detail = getattr(response, "stop_details", None)
            return ParseOutcome(
                status="failed",
                error=(
                    "Model declined to process this document "
                    f"({getattr(detail, 'category', None)})."
                ),
                latency_ms=latency,
                **base,
            )

        parsed = response.parsed_output
        if parsed is None:
            return ParseOutcome(
                status="failed",
                error=f"No structured output returned (stop_reason={response.stop_reason}).",
                latency_ms=latency,
                **base,
            )

        usage = getattr(response, "usage", None)
        return ParseOutcome(
            resume=parsed,
            status="succeeded",
            raw=parsed.model_dump(mode="json"),
            input_tokens=getattr(usage, "input_tokens", None),
            output_tokens=getattr(usage, "output_tokens", None),
            latency_ms=latency,
            **base,
        )
