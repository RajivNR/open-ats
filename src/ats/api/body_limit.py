"""Refuse request bodies larger than anything openATS accepts, before they are read.

Every upload route caps its file, but the form parser has already written the
whole body to a temporary file by then. Without this, one anonymous request to
the public careers form could fill the server's disk. The cap is the largest
legitimate body (an upload or one recording chunk) plus room for the form's
other fields. Bodies without a declared length are counted as they arrive.
"""

from __future__ import annotations

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from ats.config import settings

FORM_OVERHEAD = 1024 * 1024


def body_limit() -> int:
    cfg = settings()
    return max(cfg.max_upload_bytes, cfg.max_recording_chunk_bytes) + FORM_OVERHEAD


class _TooLarge(Exception):
    pass


def _refusal(limit: int) -> JSONResponse:
    return JSONResponse(
        {
            "detail": "That is more than openATS accepts in one request "
            f"({limit // (1024 * 1024)}MB)."
        },
        status_code=413,
    )


class BodyLimitMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        limit = body_limit()
        for name, value in scope.get("headers", []):
            if name == b"content-length":
                try:
                    declared = int(value)
                except ValueError:
                    declared = 0
                if declared > limit:
                    await _refusal(limit)(scope, receive, send)
                    return

        received = 0
        over = False
        started = False

        async def counted_receive() -> Message:
            nonlocal received, over
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    over = True
                    raise _TooLarge
            return message

        async def tracked_send(message: Message) -> None:
            nonlocal started
            if over:
                # Whatever the route made of the cut-off body (FastAPI turns a
                # failed read into 400), the answer is that it was too large.
                if message["type"] == "http.response.start" and not started:
                    started = True
                    await _refusal(limit)(scope, receive, send)
                return
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, counted_receive, tracked_send)
        except _TooLarge:
            if not started:
                await _refusal(limit)(scope, receive, send)
