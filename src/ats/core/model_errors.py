"""Say why a call to the model failed, in words an administrator can act on.

A failed model call is recorded against its model run and shown to the person
who asked for it. The SDK's own messages name its internals ("Could not resolve
authentication method…"), which tells nobody that the server lacks a key.
"""

from __future__ import annotations

import anthropic

from ats.core.llm import ModelHTTPError, ModelUnreachable

NO_KEY = (
    "No Anthropic API key is set on the server. Add ANTHROPIC_API_KEY to the "
    "server's environment (the .env file in development) and restart the API."
)
NO_MODEL = (
    "AI_PROVIDER is openai but no model is named. Set AI_MODEL (and AI_BASE_URL "
    "for anything other than OpenAI itself, such as http://localhost:11434/v1 "
    "for Ollama) and restart the API."
)


def describe_model_error(exc: BaseException) -> str:
    """A sentence for the common failures, and the raw error for anything else."""
    if isinstance(exc, TypeError) and "authentication method" in str(exc):
        return NO_KEY
    if isinstance(exc, anthropic.AuthenticationError):
        return "The Anthropic API refused the key. Check ANTHROPIC_API_KEY on the server."
    if isinstance(exc, anthropic.PermissionDeniedError):
        return "The Anthropic API key does not have access to this model."
    if isinstance(exc, anthropic.NotFoundError):
        return "The model this feature uses is not available to this API key."
    if isinstance(exc, anthropic.RateLimitError):
        return "The Anthropic API is rate limiting this key. Try again in a minute."
    if isinstance(exc, anthropic.APIConnectionError):
        return "Could not reach the Anthropic API. Check the server's network connection."
    if isinstance(exc, anthropic.InternalServerError):
        return "The Anthropic API had a problem answering. Try again shortly."
    if isinstance(exc, ModelUnreachable):
        return (
            "Could not reach the model server at AI_BASE_URL. Check it is running "
            "and that the API server can reach that address."
        )
    if isinstance(exc, ModelHTTPError):
        if exc.status in (401, 403):
            return "The model server refused the key. Check AI_API_KEY on the server."
        if exc.status == 404:
            return (
                "The model server does not know AI_MODEL, or AI_BASE_URL is wrong "
                "(it usually ends in /v1)."
            )
        if exc.status == 429:
            return "The model server is rate limiting this key. Try again in a minute."
        if exc.status >= 500:
            return "The model server had a problem answering. Try again shortly."
        return f"The model server rejected the request ({exc.status}): {exc.detail}"
    return f"{type(exc).__name__}: {exc}"


def missing_key() -> str | None:
    """What stops the AI features running, or None when they can.

    Checked before anyone presses a button, so a switched-on feature that
    cannot run says so up front instead of failing on first use.
    """
    import os

    from ats.config import settings
    from ats.core.llm import provider

    if provider() == "openai":
        return None if settings().ai_model else NO_MODEL
    return None if settings().anthropic_api_key or os.environ.get("ANTHROPIC_API_KEY") else NO_KEY
