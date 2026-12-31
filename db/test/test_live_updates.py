"""Live updates: changes announce themselves with identifiers only (migration 0130)."""

from __future__ import annotations

import asyncio
import json
import uuid

import psycopg
import pytest
from test_http import apply, login
from test_http import http as http

from ats.config import settings
from ats.core import live


def test_an_application_is_announced_with_identifiers_only(http, http_dsn):
    client, db, data = http
    with psycopg.connect(http_dsn, autocommit=True) as listener:
        listener.execute("listen ats_live")
        application = apply(client, data)
        login(client, data)
        client.post(
            f"/api/candidates/{_candidate(db, application)}/notes",
            json={"body_md": "Strong on SQL."},
        )
        payloads = [json.loads(n.payload) for n in listener.notifies(timeout=2, stop_after=3)]
    kinds = {p["kind"] for p in payloads}
    assert "application" in kinds
    first = next(p for p in payloads if p["kind"] == "application")
    assert first["org"] == str(data["org"]) and first["application"] == application
    assert set(first) == {"org", "kind", "job", "candidate", "application"}
    assert "Ada" not in json.dumps(payloads) and "SQL" not in json.dumps(payloads)


def _candidate(db, application):
    return db.execute(
        "select candidate_id from application where id=%s", (application,)
    ).fetchone()["candidate_id"]


def test_announcements_reach_only_their_own_organizations_streams():
    async def run():
        mine, theirs = uuid.uuid4(), uuid.uuid4()
        mine_queue, their_queue = live.subscribe(mine), live.subscribe(theirs)
        try:
            payload = json.dumps(
                {
                    "org": str(mine),
                    "kind": "note",
                    "job": None,
                    "candidate": "c",
                    "application": None,
                }
            )
            assert live.deliver(payload) == 1
            assert mine_queue.get_nowait() == {
                "kind": "note",
                "job": None,
                "candidate": "c",
                "application": None,
            }
            assert their_queue.empty()
            assert live.deliver("not json") == 0
        finally:
            live.unsubscribe(mine, mine_queue)
            live.unsubscribe(theirs, their_queue)

    asyncio.run(run())


@pytest.mark.parametrize("ending", ["stopped on an announcement", "cancelled while waiting"])
def test_the_listener_always_closes_its_connection(dsn, monkeypatch, ending):
    """Its reader holds the connection's lock, which closing must not wait on."""
    monkeypatch.setenv("DATABASE_URL", dsn)
    settings.cache_clear()
    opened = []
    connect = psycopg.AsyncConnection.connect

    async def remember(*args, **kwargs):
        opened.append(await connect(*args, **kwargs))
        return opened[-1]

    monkeypatch.setattr(psycopg.AsyncConnection, "connect", remember)

    async def scenario():
        stop, heard = asyncio.Event(), asyncio.Event()

        def deliver(payload):
            heard.set()
            if ending.startswith("stopped"):
                stop.set()

        monkeypatch.setattr(live, "deliver", deliver)
        listener = asyncio.create_task(live.listen(stop))
        async with asyncio.timeout(10):
            while not heard.is_set():
                with psycopg.connect(dsn, autocommit=True) as sender:
                    sender.execute("select pg_notify('ats_live', '{}')")
                await asyncio.sleep(0.05)
        if ending.startswith("cancelled"):
            listener.cancel()
        done, _ = await asyncio.wait({listener}, timeout=3)
        closed = [conn.closed for conn in opened]
        if not done:
            listener.cancel()
            await asyncio.wait({listener}, timeout=3)
        return bool(done), closed

    try:
        finished, closed = asyncio.run(scenario(), loop_factory=asyncio.SelectorEventLoop)
    finally:
        settings.cache_clear()
    assert finished, "the listener was still waiting on its own connection"
    assert closed == [True]
