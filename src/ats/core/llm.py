"""One way to ask a model for structured output, whichever provider runs it.

openATS's AI features (resume parsing, question drafting, feedback summaries) each
need the same thing: a system prompt, some content, and a reply validated
against a Pydantic schema. This module sends that to the provider the server
names:

- ``AI_PROVIDER=anthropic`` (the default) uses the Anthropic SDK, as before.
- ``AI_PROVIDER=openai`` speaks the OpenAI chat completions API, which Ollama,
  vLLM, LM Studio, OpenRouter, Gemini's compatible endpoint and OpenAI itself
  all answer. ``AI_BASE_URL`` and ``AI_MODEL`` say where and which; a key is
  optional because a model on the same machine rarely needs one.

The reply has the attributes callers already read from the Anthropic SDK
(``stop_reason``, ``stop_details``, ``parsed_output``, ``usage``), so the code
that records model runs does not care which provider answered.
"""

from __future__ import annotations

import asyncio
import base64
import json
from dataclasses import dataclass, field
from typing import Any, Literal, cast

import httpx
from pydantic import BaseModel, ValidationError

from ats.config import settings

Provider = Literal["anthropic", "openai"]


@dataclass
class Usage:
    input_tokens: int | None = None
    output_tokens: int | None = None


@dataclass
class StopDetails:
    category: str | None = None


@dataclass
class ModelReply[T: BaseModel]:
    """The parts of a model's answer that openATS records."""

    parsed_output: T | None
    stop_reason: str | None
    usage: Usage = field(default_factory=Usage)
    stop_details: StopDetails | None = None
    model: str = ""


class ModelHTTPError(Exception):
    """An OpenAI-compatible server answered with an error status."""

    def __init__(self, status: int, detail: str) -> None:
        super().__init__(f"{status}: {detail}")
        self.status = status
        self.detail = detail


class ModelUnreachable(Exception):
    """The OpenAI-compatible server could not be reached at all."""


def provider() -> Provider:
    return "openai" if settings().ai_provider == "openai" else "anthropic"


def model_for(default: str) -> str:
    """The model to call: AI_MODEL when the server names one, else the feature's own."""
    return settings().ai_model or default


def reads_documents() -> bool:
    """Whether PDFs can go to the model as documents rather than extracted text.

    Anthropic reads a PDF's layout. The OpenAI chat API has no common document
    block across servers, so other providers get text pulled out locally.
    """
    return provider() == "anthropic"


async def structured[T: BaseModel](
    *,
    system: str,
    content: str | list[dict[str, Any]],
    schema: type[T],
    default_model: str,
    max_tokens: int = 16000,
    think: bool = True,
    api_key: str | None = None,
) -> ModelReply[T]:
    """Ask for a reply that validates against ``schema``.

    ``content`` is a string or a list of Anthropic-style blocks (text, image,
    document). Errors propagate; callers turn them into words with
    ``describe_model_error``.
    """
    model = model_for(default_model)
    if provider() == "anthropic":
        return await _anthropic(system, content, schema, model, max_tokens, think, api_key)
    return await _openai(system, content, schema, model, max_tokens)


async def _anthropic[T: BaseModel](
    system: str,
    content: str | list[dict[str, Any]],
    schema: type[T],
    model: str,
    max_tokens: int,
    think: bool,
    api_key: str | None,
) -> ModelReply[T]:
    from anthropic import AsyncAnthropic

    key = api_key or settings().anthropic_api_key
    # No api_key argument resolves the environment or an `ant auth login`
    # profile, which is what a developer usually has.
    # AI_TIMEOUT_SECONDS for both providers; the SDK's own default is ten minutes.
    timeout = settings().ai_timeout_seconds
    client = (
        AsyncAnthropic(api_key=key, timeout=timeout) if key else AsyncAnthropic(timeout=timeout)
    )
    extra: dict[str, Any] = {"thinking": {"type": "adaptive"}} if think else {}
    response = await client.messages.parse(
        model=model,
        max_tokens=max_tokens,
        system=system,
        messages=[{"role": "user", "content": cast(Any, content)}],
        output_format=schema,
        **extra,
    )
    usage = getattr(response, "usage", None)
    detail = getattr(response, "stop_details", None)
    return ModelReply(
        parsed_output=response.parsed_output,
        stop_reason=response.stop_reason,
        usage=Usage(getattr(usage, "input_tokens", None), getattr(usage, "output_tokens", None)),
        stop_details=StopDetails(getattr(detail, "category", None)) if detail else None,
        model=model,
    )


def _openai_content(content: str | list[dict[str, Any]]) -> str | list[dict[str, Any]]:
    """Anthropic-style blocks as OpenAI chat parts. Documents must arrive as text."""
    if isinstance(content, str):
        return content
    parts: list[dict[str, Any]] = []
    for block in content:
        kind = block.get("type")
        if kind == "text":
            parts.append({"type": "text", "text": block["text"]})
        elif kind == "image":
            source = block["source"]
            parts.append({
                "type": "image_url",
                "image_url": {"url": f"data:{source['media_type']};base64,{source['data']}"},
            })
        elif kind == "document":
            # Callers convert PDFs to text before reaching here (reads_documents()).
            # Anything left is decoded as best we can rather than dropped.
            data = base64.standard_b64decode(block["source"]["data"])
            parts.append({"type": "text", "text": data.decode("utf-8", "replace")})
    if all(part["type"] == "text" for part in parts):
        return "\n\n".join(part["text"] for part in parts)
    return parts


def _endpoint() -> str:
    base = (settings().ai_base_url or "https://api.openai.com/v1").rstrip("/")
    return f"{base}/chat/completions"


# Busy or briefly failing servers answer 429 or 5xx; two more tries, waiting as
# asked (Retry-After) or 1 then 4 seconds, capped so a request never hangs long.
RETRY_STATUSES = {429, 500, 502, 503, 504}


async def _post_with_retries(
    client: httpx.AsyncClient, body: dict[str, Any], headers: dict[str, str]
) -> httpx.Response:
    response = await client.post(_endpoint(), json=body, headers=headers)
    for wait in (1.0, 4.0):
        if response.status_code not in RETRY_STATUSES:
            break
        try:
            wait = min(float(response.headers.get("retry-after", wait)), 20.0)
        except ValueError:
            pass
        await asyncio.sleep(wait)
        response = await client.post(_endpoint(), json=body, headers=headers)
    return response


async def _openai[T: BaseModel](
    system: str,
    content: str | list[dict[str, Any]],
    schema: type[T],
    model: str,
    max_tokens: int,
) -> ModelReply[T]:
    json_schema = schema.model_json_schema()
    # The schema goes in the prompt as well as in response_format: smaller local
    # servers accept response_format but follow it loosely, and some ignore it.
    instruction = (
        f"{system}\n\nAnswer with one JSON object only, no prose and no code fence. "
        f"It must validate against this JSON Schema:\n{json.dumps(json_schema)}"
    )
    body: dict[str, Any] = {
        "model": model,
        "max_tokens": max_tokens,
        "messages": [
            {"role": "system", "content": instruction},
            {"role": "user", "content": _openai_content(content)},
        ],
        "response_format": {
            "type": "json_schema",
            "json_schema": {"name": schema.__name__, "schema": json_schema},
        },
    }
    headers = {"Content-Type": "application/json"}
    key = settings().ai_api_key
    if key:
        headers["Authorization"] = f"Bearer {key}"
    try:
        async with httpx.AsyncClient(timeout=settings().ai_timeout_seconds) as client:
            response = await _post_with_retries(client, body, headers)
            if response.status_code == 400 and "response_format" in response.text:
                # An older server that knows JSON mode but not schemas.
                body["response_format"] = {"type": "json_object"}
                response = await client.post(_endpoint(), json=body, headers=headers)
    except httpx.TransportError as exc:
        raise ModelUnreachable(str(exc)) from exc
    if response.status_code >= 400:
        raise ModelHTTPError(response.status_code, response.text[:300])

    data = response.json()
    choice = (data.get("choices") or [{}])[0]
    message = choice.get("message") or {}
    usage = data.get("usage") or {}
    tokens = Usage(usage.get("prompt_tokens"), usage.get("completion_tokens"))
    if message.get("refusal"):
        detail = StopDetails(str(message["refusal"])[:120])
        return ModelReply(None, "refusal", tokens, detail, model)
    finish = choice.get("finish_reason")
    text = _strip_fence(message.get("content") or "")
    try:
        parsed = schema.model_validate_json(text)
    except ValidationError:
        parsed = None
    return ModelReply(parsed, finish if parsed is None else "end_turn", tokens, None, model)


def _strip_fence(text: str) -> str:
    """Some models wrap JSON in a ``` fence despite being told not to."""
    text = text.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1] if "\n" in text else ""
        if text.rstrip().endswith("```"):
            text = text.rstrip()[:-3]
    return text.strip()
