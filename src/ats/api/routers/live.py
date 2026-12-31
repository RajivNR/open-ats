"""The live updates stream: server-sent events of what changed (migration 0130)."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse

from ats.api.deps import Session
from ats.core import live

router = APIRouter(prefix="/live", tags=["live"])
HEARTBEAT_SECONDS = 25


@router.get("", response_class=StreamingResponse)
async def stream(request: Request, session: Session) -> StreamingResponse:
    """What changed in this organization, as it happens: kind and identifiers only.

    The browser re-reads anything it shows through the normal endpoints, so
    nothing here reveals what the person could not already see.
    """
    org_id = session.principal.org_id
    queue = live.subscribe(org_id)

    async def events() -> AsyncIterator[str]:
        try:
            yield "retry: 5000\n\n"
            while not await request.is_disconnected():
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=HEARTBEAT_SECONDS)
                except TimeoutError:
                    yield ": still here\n\n"
                    continue
                yield f"data: {json.dumps(event)}\n\n"
        finally:
            live.unsubscribe(org_id, queue)

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
