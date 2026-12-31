"""Slow batch work cannot hold the delivery lane or leak its worker lock."""

from __future__ import annotations

import asyncio

import pytest

from ats import worker


@pytest.mark.asyncio
async def test_delivery_continues_while_import_is_blocked_and_locks_close(monkeypatch):
    stop = asyncio.Event()
    batch_started = asyncio.Event()
    release_batch = asyncio.Event()
    locks = {}
    passes = []

    class Lock:
        closed = False

        async def close(self):
            self.closed = True

    async def take_lock(lock_id=worker.WORKER_LOCK):
        locks[lock_id] = Lock()
        return locks[lock_id]

    async def held(lock):
        return True

    async def blocked_import():
        batch_started.set()
        await release_batch.wait()

    async def delivery(clock, *, include_batch):
        assert include_batch is False
        await batch_started.wait()
        passes.append("delivery")
        if len(passes) == 2:
            stop.set()

    async def pause(event, seconds):
        await asyncio.sleep(0)

    monkeypatch.setattr(worker, "take_lock", take_lock)
    monkeypatch.setattr(worker, "still_held", held)
    monkeypatch.setattr(worker, "run_candidate_imports", blocked_import)
    monkeypatch.setattr(worker, "run_pass", delivery)
    monkeypatch.setattr(worker, "pause", pause)
    await asyncio.wait_for(worker.keep_working(stop), timeout=2)
    assert passes == ["delivery", "delivery"]
    assert not release_batch.is_set()
    assert set(locks) == {worker.WORKER_LOCK, worker.BATCH_WORKER_LOCK}
    assert all(lock.closed for lock in locks.values())
