"""A failed model call says what to do about it, not what the SDK tripped on."""

from __future__ import annotations

import anthropic
import httpx

from ats.config import settings
from ats.core.model_errors import NO_KEY, describe_model_error, missing_key


def _response(status: int) -> httpx.Response:
    return httpx.Response(
        status, request=httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    )


def test_a_missing_key_is_named_as_such():
    sdk = TypeError('"Could not resolve authentication method. Expected one of api_key..."')
    assert describe_model_error(sdk) == NO_KEY
    assert "ANTHROPIC_API_KEY" in NO_KEY


def test_the_common_api_failures_read_as_instructions():
    refused = anthropic.AuthenticationError("bad key", response=_response(401), body=None)
    assert "refused the key" in describe_model_error(refused)
    limited = anthropic.RateLimitError("slow down", response=_response(429), body=None)
    assert "Try again" in describe_model_error(limited)
    offline = anthropic.APIConnectionError(request=_response(500).request)
    assert "Could not reach" in describe_model_error(offline)


def test_anything_else_keeps_its_own_words():
    assert describe_model_error(ValueError("odd")) == "ValueError: odd"


def test_the_missing_key_is_reported_before_anyone_presses_a_button(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setattr(settings(), "anthropic_api_key", None)
    assert missing_key() == NO_KEY
    monkeypatch.setattr(settings(), "anthropic_api_key", "sk-test")
    assert missing_key() is None
