"""The AI features run on Anthropic or on any OpenAI-compatible server."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx
import pytest
from pydantic import BaseModel

from ats.config import settings
from ats.core import llm
from ats.core.model_errors import NO_MODEL, describe_model_error, missing_key

REAL_CLIENT = httpx.AsyncClient


class Answer(BaseModel):
    name: str
    years: int | None = None


def use_openai(monkeypatch, *, model="qwen3:14b", base="http://models.local/v1", key=None):
    monkeypatch.setattr(settings(), "ai_provider", "openai")
    monkeypatch.setattr(settings(), "ai_model", model)
    monkeypatch.setattr(settings(), "ai_base_url", base)
    monkeypatch.setattr(settings(), "ai_api_key", key)


def serve(monkeypatch, handler) -> list[httpx.Request]:
    """Answer the module's HTTP calls with ``handler`` and keep what was sent."""
    seen: list[httpx.Request] = []

    def record(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    def client(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        kwargs["transport"] = httpx.MockTransport(record)
        return REAL_CLIENT(*args, **kwargs)

    monkeypatch.setattr(llm.httpx, "AsyncClient", client)
    return seen


def completion(content: str, **message: Any) -> httpx.Response:
    return httpx.Response(200, json={
        "choices": [{"message": {"content": content, **message}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 120, "completion_tokens": 30},
    })


def ask(content: Any = "Read this.") -> llm.ModelReply[Answer]:
    return asyncio.run(llm.structured(
        system="Extract.", content=content, schema=Answer, default_model="claude-opus-5",
    ))


def test_an_openai_compatible_server_gets_the_schema_and_its_answer_is_validated(monkeypatch):
    use_openai(monkeypatch, key="sk-local")
    seen = serve(monkeypatch, lambda _: completion('```json\n{"name": "Ada", "years": 9}\n```'))

    reply = ask()

    assert reply.parsed_output == Answer(name="Ada", years=9)
    assert reply.stop_reason == "end_turn"
    assert (reply.usage.input_tokens, reply.usage.output_tokens) == (120, 30)
    assert reply.model == "qwen3:14b"
    sent = seen[0]
    assert str(sent.url) == "http://models.local/v1/chat/completions"
    assert sent.headers["authorization"] == "Bearer sk-local"
    body = json.loads(sent.content)
    assert body["model"] == "qwen3:14b"
    assert body["response_format"]["json_schema"]["schema"]["title"] == "Answer"
    assert "JSON Schema" in body["messages"][0]["content"]


def test_a_local_server_needs_no_key(monkeypatch):
    use_openai(monkeypatch)
    seen = serve(monkeypatch, lambda _: completion('{"name": "Ada"}'))
    ask()
    assert "authorization" not in seen[0].headers


def test_a_server_without_schema_support_is_asked_again_in_json_mode(monkeypatch):
    use_openai(monkeypatch)

    def answer(request: httpx.Request) -> httpx.Response:
        if json.loads(request.content)["response_format"]["type"] == "json_schema":
            return httpx.Response(400, text="unsupported response_format type")
        return completion('{"name": "Grace"}')

    seen = serve(monkeypatch, answer)
    assert ask().parsed_output == Answer(name="Grace")
    assert len(seen) == 2


def test_a_refusal_and_an_unreadable_answer_are_reported_not_invented(monkeypatch):
    use_openai(monkeypatch)
    serve(monkeypatch, lambda _: completion("", refusal="I can't help with that."))
    refused = ask()
    assert refused.stop_reason == "refusal" and refused.parsed_output is None

    serve(monkeypatch, lambda _: completion("Sure! The name is Ada."))
    assert ask().parsed_output is None


def test_failures_read_as_instructions(monkeypatch):
    use_openai(monkeypatch)
    serve(monkeypatch, lambda _: httpx.Response(404, text="model not found"))
    with pytest.raises(llm.ModelHTTPError) as missing:
        ask()
    assert "AI_MODEL" in describe_model_error(missing.value)

    def offline(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    serve(monkeypatch, offline)
    with pytest.raises(llm.ModelUnreachable) as unreachable:
        ask()
    assert "AI_BASE_URL" in describe_model_error(unreachable.value)


def test_openai_without_a_model_is_reported_before_anyone_presses_a_button(monkeypatch):
    use_openai(monkeypatch, model="")
    assert missing_key() == NO_MODEL
    use_openai(monkeypatch)
    assert missing_key() is None


def test_images_go_as_image_parts_and_text_stays_text():
    source = {"type": "base64", "media_type": "image/png", "data": "AAA"}
    image = {"type": "image", "source": source}
    parts = llm._openai_content([image, {"type": "text", "text": "Extract."}])
    assert parts[0] == {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAA"}}
    texts = [{"type": "text", "text": "a"}, {"type": "text", "text": "b"}]
    assert llm._openai_content(texts) == "a\n\nb"


def test_a_cv_goes_to_other_providers_as_text_pulled_out_locally(monkeypatch):
    from ats.core.parsing import claude, get_parser, heuristic

    monkeypatch.setattr(heuristic, "extract_text", lambda *_: "Ada Lovelace, engineer")
    use_openai(monkeypatch)
    blocks = claude.ClaudeResumeParser()._content(b"%PDF-1.4", "application/pdf", "cv.pdf")
    assert blocks[0] == {"type": "text", "text": "Ada Lovelace, engineer"}

    monkeypatch.setattr(settings(), "ai_provider", "anthropic")
    blocks = claude.ClaudeResumeParser()._content(b"%PDF-1.4", "application/pdf", "cv.pdf")
    assert blocks[0]["type"] == "document"

    assert get_parser("model").name == "claude"
