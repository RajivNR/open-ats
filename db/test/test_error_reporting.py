"""Error reports say where the code failed and nothing about whom it failed for."""

import asyncio
import logging

import httpx
import pytest
import sentry_sdk
from fastapi import FastAPI
from sentry_sdk.envelope import Envelope
from sentry_sdk.transport import Transport

from ats import error_reporting, logs
from ats.config import settings
from ats.timing import RequestTimingMiddleware

SECRETS = ("priya@example.test", "sign-in-token", "hunter2", "Priya Nair")


def test_scrub_removes_people_and_secrets_from_an_event():
    event = {
        "request": {"url": "https://ats.example/api/portal/sign-in-token", "cookies": "s=1"},
        "user": {"email": "priya@example.test"},
        "extra": {"sys.argv": ["--password", "hunter2"]},
        "breadcrumbs": {"values": [{"message": "GET /candidates?q=Priya Nair"}]},
        "transaction": "/api/portal/sign-in-token",
        "message": "Could not email priya@example.test",
        "logentry": {
            "message": "Could not email %s",
            "params": ["priya@example.test"],
            "formatted": "Could not email priya@example.test",
        },
        "exception": {
            "values": [
                {
                    "type": "UniqueViolation",
                    "value": "Key (email)=(priya@example.test) already exists.",
                    "stacktrace": {
                        "frames": [
                            {"function": "create", "lineno": 12, "vars": {"password": "hunter2"}}
                        ]
                    },
                }
            ]
        },
    }
    cleaned = error_reporting.scrub(event)
    text = repr(cleaned)
    for secret in SECRETS:
        assert secret not in text
    # What is left still locates the failure.
    exception = cleaned["exception"]["values"][0]
    assert exception["type"] == "UniqueViolation"
    assert exception["stacktrace"]["frames"][0] == {"function": "create", "lineno": 12}
    assert cleaned["logentry"] == {"message": "Could not email %s"}


def test_nothing_is_configured_without_a_dsn(monkeypatch):
    monkeypatch.setattr(error_reporting, "_active", False)
    monkeypatch.setattr(settings(), "sentry_dsn", "")
    assert error_reporting.configure("api") is False
    # And reporting is then a no-op rather than an error.
    error_reporting.report(ValueError("x"), route="/r", method="GET", request_id="a" * 32)


class _Captured(Transport):
    events: list[dict] = []

    def capture_envelope(self, envelope: Envelope) -> None:
        event = envelope.get_event()
        if event is not None:
            _Captured.events.append(event)


@pytest.fixture
def reporting(monkeypatch):
    """The real SDK set up as configure() sets it up, sending to a list."""
    original = sentry_sdk.init
    monkeypatch.setattr(
        sentry_sdk, "init", lambda **options: original(**options, transport=_Captured)
    )
    monkeypatch.setattr(error_reporting, "_active", False)
    monkeypatch.setattr(settings(), "sentry_dsn", "https://public@errors.example.test/1")
    _Captured.events = []
    assert error_reporting.configure("api") is True
    try:
        yield _Captured.events
    finally:
        sentry_sdk.get_client().close()
        sentry_sdk.get_global_scope().set_client(None)


def test_an_unhandled_request_error_is_reported_once_without_its_data(reporting):
    mini = FastAPI()
    mini.add_middleware(RequestTimingMiddleware)

    @mini.get("/portal/{token}")
    async def portal(token: str, q: str = ""):
        password = "hunter2"  # noqa: F841 - a local a report must not carry
        raise RuntimeError(f"No candidate priya@example.test for {token}")

    async def scenario() -> None:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=mini), base_url="http://test"
        ) as client:
            try:
                await client.get(
                    "/portal/sign-in-token?q=Priya Nair",
                    headers={"X-Request-ID": "b" * 32, "Cookie": "session=hunter2"},
                )
            except RuntimeError as exc:
                # What uvicorn does with the exception next. Still one report.
                logging.getLogger("uvicorn.error").error(
                    "Exception in ASGI application\n", exc_info=exc
                )
            else:
                raise AssertionError("The request should have failed")

    asyncio.run(scenario())
    sentry_sdk.flush()

    assert len(reporting) == 1
    event = reporting[0]
    text = repr(event)
    for secret in SECRETS:
        assert secret not in text
    assert "request" not in event and "user" not in event
    assert event["exception"]["values"][-1]["type"] == "RuntimeError"
    assert event["tags"] == {"route": "/portal/{token}", "method": "GET", "request_id": "b" * 32}
    assert event["server_name"] == "api"


def test_application_log_lines_carry_their_request_id():
    record = logging.LogRecord("ats.core.x", logging.INFO, __file__, 1, "Sent %s", (3,), None)
    token = logs.request_id.set("c" * 32)
    try:
        assert logs.RequestIdFilter().filter(record) is True
    finally:
        logs.request_id.reset(token)
    line = logging.Formatter(logs.FORMAT).format(record)
    assert f"INFO ats.core.x request={'c' * 32} Sent 3" in line
    # Outside a request, background work logs a dash.
    logs.RequestIdFilter().filter(record)
    assert "request=- Sent 3" in logging.Formatter(logs.FORMAT).format(record)
