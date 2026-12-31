"""Timing survives failures and keeps request secrets out of diagnostics."""

import asyncio
import logging

import httpx
from fastapi import FastAPI, HTTPException

from ats.timing import RequestTimingMiddleware, current, phase


def test_concurrent_request_timings_are_isolated_and_redacted(caplog):
    mini = FastAPI()
    mini.add_middleware(RequestTimingMiddleware)

    @mini.get("/items/{secret}")
    async def item(secret: str, fail: bool = False):
        with phase("admission"):
            await asyncio.sleep(0.001)
            if fail:
                raise HTTPException(503, "busy")
        with phase("sql"):
            await asyncio.sleep(0.001)
        return {"ok": True}

    async def scenario():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=mini), base_url="http://test"
        ) as client:
            responses = await asyncio.gather(
                client.get("/items/private-a?token=hidden", headers={"X-Request-ID": "a" * 32}),
                client.get("/items/private-b?fail=true", headers={"X-Request-ID": "unsafe-secret"}),
            )
        assert [r.status_code for r in responses] == [200, 503]
        ids = [r.headers["x-request-id"] for r in responses]
        assert len(set(ids)) == 2
        assert ids[0] == "a" * 32 and len(ids[1]) == 32
        assert current.get() is None
        return ids

    with caplog.at_level(logging.INFO, logger="uvicorn.error"):
        ids = asyncio.run(scenario())
    logs = [r.message for r in caplog.records if "request_timing" in r.message]
    assert len(logs) == 2
    success = next(line for line in logs if f"id={ids[0]}" in line)
    failed = next(line for line in logs if f"id={ids[1]}" in line)
    assert "'sql': 1" in success and "'admission': 1" in success
    assert "'admission': 'HTTPException'" in failed and "'sql'" not in failed
    for line in logs:
        assert "route=/items/{secret}" in line
        assert "private-" not in line and "hidden" not in line and "token=" not in line
        assert "unsafe-secret" not in line


def test_cancelled_phase_is_recorded_and_propagated():
    from ats.timing import Timings

    timings = Timings()
    token = current.set(timings)
    try:
        try:
            with phase("pool"):
                raise asyncio.CancelledError
        except asyncio.CancelledError:
            pass
        else:
            raise AssertionError("Cancellation was swallowed")
        assert timings.errors == {"pool": "CancelledError"}
        assert timings.counts == {"pool": 1}
        assert timings.milliseconds["pool"] >= 0
    finally:
        current.reset(token)
