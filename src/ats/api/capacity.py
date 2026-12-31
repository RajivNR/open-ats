"""Keep expensive reads from occupying every database connection.

Candidate search and the reports dashboard can each take seconds on a large
organization. `ReadTx` lets only DB_READ_CONCURRENCY of them run at once per
process, and only one per person, so a few slow reads cannot hold every pooled
connection while everything else waits.

- A slot is taken after sign-in is checked, so requests without a valid
  session never hold one.
- A request that finds no free slot waits for one, up to DB_READ_WAIT_SECONDS,
  rather than being refused at once; only then is it answered 503 with
  Retry-After.
- A search someone has moved on from (the browser cancelled it, or the tab
  closed) gives up its place in the queue, and if it is already running, its
  query is cancelled in the database, so the search they typed next is not
  stuck behind it.
- Its statement timeout (DB_STATEMENT_TIMEOUT_MS) applies to these reads only.
  Writes, exports and erasure keep running to completion.

The counters belong to one ASGI worker and are changed without an await.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Annotated

from fastapi import Depends, HTTPException, Request

from ats.api.deps import current_principal
from ats.config import settings
from ats.db import Conn, Principal, tenant_tx
from ats.timing import phase

DISCONNECT_CHECK_SECONDS = 0.25


class ReadSlots:
    def __init__(self) -> None:
        self.active = 0
        self.users: set[object] = set()
        self.waiting: list[Waiter] = []

    def capacity(self) -> int:
        cfg = settings()
        reserved = min(cfg.db_auth_pool_max, cfg.db_pool_max - 1)
        return min(cfg.db_read_concurrency, max(1, cfg.db_pool_max - reserved - 1))

    def try_take(self, user: object, waiter: Waiter | None = None) -> bool:
        if self.active >= self.capacity() or user in self.users:
            return False
        # Oldest eligible caller goes first. A second request from somebody
        # already running must not block the other people behind it.
        first = next((w for w in self.waiting if w.user not in self.users), None)
        if first is not None and first is not waiter:
            return False
        self.active += 1
        self.users.add(user)
        if waiter is not None:
            self.waiting.remove(waiter)
        self.wake()
        return True

    def give_back(self, user: object) -> None:
        self.active -= 1
        self.users.discard(user)
        self.wake()

    def wake(self) -> None:
        for waiter in self.waiting:
            waiter.ready.set()


@dataclass(eq=False)
class Waiter:
    user: object
    ready: asyncio.Event = field(default_factory=asyncio.Event)


slots = ReadSlots()


class ClientGone(Exception):
    """The browser stopped waiting; nobody will read this response."""


async def _wait_for_slot(request: Request, user: object) -> None:
    if slots.try_take(user):
        return
    if len(slots.waiting) >= settings().db_read_max_waiting:
        raise _busy()
    waiter = Waiter(user)
    slots.waiting.append(waiter)
    deadline = time.monotonic() + settings().db_read_wait_seconds
    try:
        while True:
            if await request.is_disconnected():
                raise ClientGone
            if slots.try_take(user, waiter):
                return
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise _busy()
            waiter.ready.clear()
            try:
                await asyncio.wait_for(
                    waiter.ready.wait(), min(DISCONNECT_CHECK_SECONDS, remaining)
                )
            except TimeoutError:
                pass
    finally:
        if waiter in slots.waiting:
            slots.waiting.remove(waiter)
            slots.wake()


def _busy() -> HTTPException:
    return HTTPException(
        503,
        "Search and reports are busy. Please try again shortly.",
        headers={"Retry-After": "2"},
    )


async def _cancel_when_gone(request: Request, conn: Conn, finished: asyncio.Event) -> None:
    while not finished.is_set():
        disconnected = await request.is_disconnected()
        # is_disconnected uses an AnyIO cancellation scope and may consume a
        # task cancellation. The explicit signal also stops that race, before
        # a completed query can be cancelled or its connection returned late.
        if finished.is_set():
            return
        if disconnected:
            await conn.cancel_safe()
            return
        await asyncio.sleep(DISCONNECT_CHECK_SECONDS)


async def read_tx(
    request: Request, principal: Annotated[Principal, Depends(current_principal)]
) -> AsyncIterator[Conn]:
    """A tenant transaction for an expensive read, admitted by `slots`."""
    async with admitted_read(request, principal) as conn:
        yield conn


@contextlib.asynccontextmanager
async def admitted_read(request: Request, principal: Principal) -> AsyncIterator[Conn]:
    """`read_tx` for a handler that first checks whether it needs the database.

    The Reports dashboard answers repeat visits from its cache, which must not
    queue for a read slot it would not use.
    """
    user = (principal.org_id, principal.user_id)
    try:
        with phase("admission"):
            await _wait_for_slot(request, user)
    except ClientGone:
        # 499 is what proxies log for a client that closed the request.
        raise HTTPException(499, "The request was cancelled.") from None
    try:
        async with tenant_tx(principal) as conn:
            await conn.execute(
                # Optional job/status filters change cardinality dramatically.
                # Generic prepared plans underestimate materialized scopes and
                # can choose quadratic joins after several otherwise fast reads.
                "select set_config('statement_timeout', %s, true), "
                "set_config('plan_cache_mode', 'force_custom_plan', true), "
                "set_config('work_mem', %s, true)",
                (str(settings().db_statement_timeout_ms), f"{settings().db_read_work_mem_mb}MB"),
            )
            finished = asyncio.Event()
            watcher = asyncio.create_task(_cancel_when_gone(request, conn, finished))
            try:
                yield conn
            finally:
                finished.set()
                watcher.cancel()
                with phase("read_cleanup"):
                    with contextlib.suppress(asyncio.CancelledError):
                        await watcher
    finally:
        slots.give_back(user)


ReadTx = Annotated[Conn, Depends(read_tx, scope="function")]
