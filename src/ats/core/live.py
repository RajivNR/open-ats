"""Live updates: pass the database's change announcements to open browsers (0130).

One listener per API process holds a dedicated connection doing LISTEN
ats_live, and hands each announcement to the queues of that organization's
open event streams. Announcements carry identifiers only; browsers re-read
data through the normal, permission-checked endpoints.
"""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from collections import defaultdict
from typing import Any

import psycopg

from ats.config import settings

log = logging.getLogger("ats.live")
QUEUE_SIZE = 200
_subscribers: dict[uuid.UUID, set[asyncio.Queue[dict[str, Any]]]] = defaultdict(set)


def subscribe(org_id: uuid.UUID) -> asyncio.Queue[dict[str, Any]]:
    queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=QUEUE_SIZE)
    _subscribers[org_id].add(queue)
    return queue


def unsubscribe(org_id: uuid.UUID, queue: asyncio.Queue[dict[str, Any]]) -> None:
    _subscribers[org_id].discard(queue)
    if not _subscribers[org_id]:
        _subscribers.pop(org_id, None)


def deliver(payload: str) -> int:
    """Hand one announcement to its organization's streams. Returns how many got it."""
    try:
        event = json.loads(payload)
        org = uuid.UUID(event["org"])
    except (ValueError, KeyError, TypeError):
        return 0
    delivered = 0
    for queue in list(_subscribers.get(org, ())):
        try:
            queue.put_nowait({k: v for k, v in event.items() if k != "org"})
            delivered += 1
        except asyncio.QueueFull:
            # A tab that stopped reading: it refreshes everything when it resumes.
            pass
    return delivered


async def _pass_on(conn: psycopg.AsyncConnection[Any], stop: asyncio.Event) -> None:
    """Deliver announcements until stopped, leaving nothing reading the connection."""
    notifies = conn.notifies()
    stopping = asyncio.ensure_future(stop.wait())
    waiting: asyncio.Future[Any] | None = None
    try:
        while not stop.is_set():
            waiting = asyncio.ensure_future(anext(notifies))
            await asyncio.wait({waiting, stopping}, return_when=asyncio.FIRST_COMPLETED)
            if not waiting.done():
                return
            deliver(waiting.result().payload)
    finally:
        reading = [task for task in (waiting, stopping) if task is not None]
        for task in reading:
            task.cancel()
        await asyncio.gather(*reading, return_exceptions=True)
        await notifies.aclose()


async def listen(stop: asyncio.Event) -> None:
    """Keep a LISTEN connection open until stopped, reconnecting after failures."""
    delay = 1.0
    while not stop.is_set():
        try:
            conn = await psycopg.AsyncConnection.connect(
                settings().database_url, autocommit=True
            )
            # Not `async with conn`: leaving that commits first, which waits for
            # the lock a paused reader holds, and a cancelled wait never closes.
            try:
                await conn.execute("listen ats_live")
                delay = 1.0
                await _pass_on(conn, stop)
            finally:
                await conn.close()
        except (psycopg.Error, OSError) as exc:
            log.info("Live updates listener lost its connection (%s); retrying.", exc)
            try:
                await asyncio.wait_for(stop.wait(), timeout=delay)
            except TimeoutError:
                pass
            delay = min(delay * 2, 30.0)
