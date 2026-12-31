"""Request timing without recording tokens, query parameters or profile data."""

from __future__ import annotations

import logging
import re
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, Self, TypeVar

from psycopg import AsyncCursor
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from ats import error_reporting, logs

log = logging.getLogger("uvicorn.error")


@dataclass
class Timings:
    milliseconds: dict[str, float] = field(default_factory=dict)
    counts: dict[str, int] = field(default_factory=dict)
    errors: dict[str, str] = field(default_factory=dict)


current: ContextVar[Timings | None] = ContextVar("request_timings", default=None)


@contextmanager
def phase(name: str) -> Iterator[None]:
    timings = current.get()
    if timings is None:
        yield
        return
    start = time.perf_counter()
    try:
        yield
    except BaseException as exc:
        timings.errors[name] = type(exc).__name__
        raise
    finally:
        timings.milliseconds[name] = (
            timings.milliseconds.get(name, 0) + (time.perf_counter() - start) * 1000
        )
        timings.counts[name] = timings.counts.get(name, 0) + 1


Row = TypeVar("Row")


class TimedCursor(AsyncCursor[Row]):
    async def execute(
        self,
        query: Any,
        params: Any = None,
        *,
        prepare: bool | None = None,
        binary: bool | None = None,
    ) -> Self:
        # Includes the driver/network wait, not just server execution. No SQL
        # text or values are logged, including when execution fails.
        with phase("sql"):
            await super().execute(query, params, prepare=prepare, binary=binary)
        return self


class RequestTimingMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        timings = Timings()
        token = current.set(timings)
        supplied_id = next(
            (
                value.decode("ascii", errors="replace")
                for key, value in scope.get("headers", [])
                if key.lower() == b"x-request-id"
            ),
            "",
        )
        request_id = (
            supplied_id if re.fullmatch(r"[a-fA-F0-9]{32}", supplied_id) else uuid.uuid4().hex
        )
        id_token = logs.request_id.set(request_id)
        started = time.perf_counter()
        status = 500
        disconnected = False

        async def timed_receive() -> Message:
            nonlocal disconnected
            message = await receive()
            if message["type"] == "http.disconnect":
                disconnected = True
            return message

        async def timed_send(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                message["headers"] = [
                    *message.get("headers", []),
                    (b"x-request-id", request_id.encode("ascii")),
                ]
            await send(message)

        try:
            await self.app(scope, timed_receive, timed_send)
        except BaseException as exc:
            timings.errors["request"] = type(exc).__name__
            if isinstance(exc, Exception):
                error_reporting.report(
                    exc,
                    route=getattr(scope.get("route"), "path", "unmatched"),
                    method=scope["method"],
                    request_id=request_id,
                )
            raise
        finally:
            route = scope.get("route")
            # Route templates omit candidate IDs and public-link secrets.
            log.info(
                "request_timing id=%s method=%s route=%s status=%s total_ms=%.2f "
                "disconnected=%s phases_ms=%s counts=%s errors=%s",
                request_id,
                scope["method"],
                getattr(route, "path", "unmatched"),
                status,
                (time.perf_counter() - started) * 1000,
                disconnected,
                {key: round(value, 2) for key, value in timings.milliseconds.items()},
                timings.counts,
                timings.errors,
            )
            current.reset(token)
            logs.request_id.reset(id_token)
