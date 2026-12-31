"""Backpressure, timeout rollback, and bounded board pages."""

import asyncio
import uuid
from contextlib import AsyncExitStack, asynccontextmanager
from typing import get_type_hints

import httpx
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.routing import APIRoute
from psycopg_pool import PoolTimeout, TooManyRequests
from starlette.requests import Request
from test_http import http as http
from test_http import login

from ats.api import capacity
from ats.api.capacity import ReadTx, read_tx
from ats.api.deps import Tx, current_principal, current_session
from ats.api.main import app
from ats.config import settings
from ats.db import Principal, pool, tenant_tx


class FakeConn:
    def __init__(self) -> None:
        self.statements: list[tuple] = []
        self.cancelled = False

    async def execute(self, sql, params=None):
        self.statements.append((sql, params))

    async def cancel_safe(self):
        self.cancelled = True


class FakeRequest:
    def __init__(self) -> None:
        self.gone = False

    async def is_disconnected(self) -> bool:
        return self.gone


@pytest.fixture
def fake_db(monkeypatch):
    """read_tx without a database: each transaction is a FakeConn."""
    opened: list[FakeConn] = []

    @asynccontextmanager
    async def fake_tenant_tx(principal):
        conn = FakeConn()
        opened.append(conn)
        yield conn

    monkeypatch.setattr(capacity, "tenant_tx", fake_tenant_tx)
    monkeypatch.setenv("DB_READ_CONCURRENCY", "1")
    monkeypatch.setenv("DB_READ_WAIT_SECONDS", "0.3")
    settings.cache_clear()
    yield opened
    settings.cache_clear()
    assert capacity.slots.active == 0 and not capacity.slots.users


def principal() -> Principal:
    return Principal(org_id=uuid.uuid4(), user_id=uuid.uuid4())


def gated_app(who: dict[str, Principal], release: asyncio.Event, started: list[str]) -> FastAPI:
    """A route behind ReadTx that holds its slot until `release` is set."""
    mini = FastAPI()

    @mini.get("/slow/{name}")
    async def slow(name: str, conn: ReadTx) -> dict[str, str]:
        started.append(name)
        await release.wait()
        return {"done": name}

    async def caller(name: str) -> Principal:
        return who[name.split("-")[0]]

    mini.dependency_overrides[current_principal] = caller
    return mini


def test_a_busy_read_waits_for_its_turn_and_one_person_holds_one_slot(fake_db):
    async def scenario():
        release, started = asyncio.Event(), []
        mini = gated_app({"ada": principal(), "grace": principal()}, release, started)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=mini), base_url="http://test"
        ) as client:
            first = asyncio.create_task(client.get("/slow/ada-1"))
            while not started:
                await asyncio.sleep(0.01)
            # The same person's next search, and someone else's, both wait
            # rather than being refused at once.
            mine = asyncio.create_task(client.get("/slow/ada-2"))
            theirs = asyncio.create_task(client.get("/slow/grace-1"))
            await asyncio.sleep(0.1)
            assert started == ["ada-1"]
            release.set()
            responses = await asyncio.gather(first, mine, theirs)
            assert [r.status_code for r in responses] == [200, 200, 200]
            assert sorted(started) == ["ada-1", "ada-2", "grace-1"]

            # A turn that never comes ends in a retryable refusal.
            release.clear()
            started.clear()
            held = asyncio.create_task(client.get("/slow/ada-3"))
            while not started:
                await asyncio.sleep(0.01)
            refused = await client.get("/slow/grace-2")
            assert refused.status_code == 503
            assert refused.headers["Retry-After"] == "2"
            release.set()
            assert (await held).status_code == 200

    asyncio.run(scenario())


def test_the_statement_timeout_is_set_on_expensive_reads(fake_db):
    async def scenario():
        reads = read_tx(FakeRequest(), principal())
        await reads.__anext__()
        await reads.aclose()

    asyncio.run(scenario())
    [conn] = fake_db
    assert conn.statements == [
        (
            "select set_config('statement_timeout', %s, true), "
            "set_config('plan_cache_mode', 'force_custom_plan', true), "
            "set_config('work_mem', %s, true)",
            ("15000", "16MB"),
        )
    ]


def test_a_search_nobody_waits_for_is_cancelled_and_frees_its_slot(fake_db, monkeypatch):
    monkeypatch.setattr(capacity, "DISCONNECT_CHECK_SECONDS", 0.01)

    async def scenario():
        running = FakeRequest()
        reads = read_tx(running, principal())
        conn = await reads.__anext__()
        # Someone else queues behind it, then closes the tab before their turn.
        queued = FakeRequest()
        waiting = asyncio.create_task(read_tx(queued, principal()).__anext__())
        await asyncio.sleep(0.05)
        queued.gone = True
        with pytest.raises(HTTPException) as gave_up:
            await waiting
        assert gave_up.value.status_code == 499
        # The running one's browser goes away: its query is cancelled.
        running.gone = True
        await asyncio.sleep(0.05)
        assert conn.cancelled
        await reads.aclose()

    asyncio.run(scenario())


def test_signed_out_requests_never_take_a_slot(http):
    client, _, _ = http
    for path in ("/api/candidates/search", "/api/analytics"):
        assert client.get(path).status_code == 401
    assert capacity.slots.active == 0


def test_read_queue_is_ordered_and_cancellation_does_not_block_it(fake_db):
    async def scenario():
        users = [principal() for _ in range(4)]

        def key(p):
            return (p.org_id, p.user_id)

        assert capacity.slots.try_take(key(users[0]))
        tasks = []
        for user in users[1:]:
            tasks.append(asyncio.create_task(capacity._wait_for_slot(FakeRequest(), key(user))))
            await asyncio.sleep(0)
        tasks[1].cancel()
        with pytest.raises(asyncio.CancelledError):
            await tasks[1]
        capacity.slots.give_back(key(users[0]))
        await tasks[0]
        assert not tasks[2].done()
        capacity.slots.give_back(key(users[1]))
        await tasks[2]
        capacity.slots.give_back(key(users[3]))
        assert not capacity.slots.waiting

    asyncio.run(scenario())


def test_session_resolution_has_reserved_capacity_when_work_pool_is_full(http):
    client, _, data = http
    login(client, data)
    token = client.cookies.get("ats_session")

    async def scenario():
        async with AsyncExitStack() as stack:
            for _ in range(pool().max_size):
                await stack.enter_async_context(pool().connection())
            request = Request(
                {
                    "type": "http",
                    "headers": [(b"authorization", f"Bearer {token}".encode())],
                }
            )
            session = await asyncio.wait_for(current_session(request), 2)
            assert session.principal.user_id == data["user"]

    client.portal.call(scenario)


def test_ordinary_requests_keep_the_server_statement_timeout(http):
    client, _, data = http
    login(client, data)

    async def timeout_here(conn: Tx) -> dict[str, str]:
        row = await (await conn.execute("show statement_timeout")).fetchone()
        plan = await (await conn.execute("show plan_cache_mode")).fetchone()
        return {"timeout": row["statement_timeout"], "planning": plan["plan_cache_mode"]}

    route = APIRoute("/api/test-statement-timeout", timeout_here, methods=["GET"])
    app.router.routes.insert(0, route)
    try:
        assert client.get("/api/test-statement-timeout").json() == {
            "timeout": "0",
            "planning": "auto",
        }
    finally:
        app.router.routes.remove(route)


def test_expensive_reads_plan_for_the_current_filter_values(http):
    client, db, data = http
    login(client, data)

    async def planning_here(conn: ReadTx) -> dict[str, str]:
        row = await (await conn.execute("show plan_cache_mode")).fetchone()
        memory = await (await conn.execute("show work_mem")).fetchone()
        return {"planning": row["plan_cache_mode"], "memory": memory["work_mem"]}

    async def ordinary_memory(conn: Tx) -> dict[str, str]:
        row = await (await conn.execute("show work_mem")).fetchone()
        return {"memory": row["work_mem"]}

    route = APIRoute("/api/test-read-planning", planning_here, methods=["GET"])
    ordinary = APIRoute("/api/test-ordinary-memory", ordinary_memory, methods=["GET"])
    app.router.routes.insert(0, route)
    app.router.routes.insert(0, ordinary)
    try:
        baseline_memory = db.execute("show work_mem").fetchone()["work_mem"]
        assert client.get("/api/test-ordinary-memory").json() == {"memory": baseline_memory}
        assert client.get("/api/test-read-planning").json() == {
            "planning": "force_custom_plan",
            "memory": "16MB",
        }
        assert client.get("/api/test-ordinary-memory").json() == {"memory": baseline_memory}
    finally:
        app.router.routes.remove(route)
        app.router.routes.remove(ordinary)


def test_statement_timeout_rolls_back_and_the_next_request_succeeds(http):
    client, db, data = http
    login(client, data)

    async def slow_tx(principal):
        async with tenant_tx(principal) as conn:
            await conn.execute(
                "update job set title='Should roll back' where id=%s", (data["job"],)
            )
            await conn.execute("set local statement_timeout = '5ms'")
            await conn.execute("select pg_sleep(0.1)")
            yield conn

    # Keep the real principal dependency on the override.
    slow_tx.__annotations__["principal"] = get_type_hints(read_tx, include_extras=True)["principal"]
    app.dependency_overrides[read_tx] = slow_tx
    try:
        response = client.get("/api/candidates/search")
        assert response.status_code == 504, response.text
        assert "pg_sleep" not in response.text
    finally:
        app.dependency_overrides.pop(read_tx)
    assert client.get("/api/candidates/search").status_code == 200
    assert (
        db.execute("select title from job where id=%s", (data["job"],)).fetchone()["title"]
        == "Engineer"
    )


@pytest.mark.parametrize("error", [PoolTimeout, TooManyRequests])
def test_pool_pressure_has_a_retryable_response(http, error):
    client, db, data = http
    login(client, data)

    async def busy():
        raise error("internal connection details")

    app.dependency_overrides[read_tx] = busy
    try:
        response = client.get("/api/candidates/search")
        assert response.status_code == 503
        assert response.headers["Retry-After"] == "2"
        assert "internal" not in response.text
    finally:
        app.dependency_overrides.pop(read_tx)


def test_board_pages_and_filters_reach_candidates_beyond_the_first_page(http):
    client, db, data = http
    ids = []
    for i in range(5):
        response = client.post(
            f"/api/careers/{data['slug']}/jobs/{data['job']}/apply",
            json={
                "first_name": f"Person {i}",
                "last_name": "Page",
                "email": f"page-{i}@example.test",
                "consent_to_processing": True,
            },
        )
        assert response.status_code == 200, response.text
        ids.append(response.json()["application_id"])
    login(client, data)
    url = f"/api/jobs/{data['job']}/board"
    first = client.get(url, params={"limit": 2}).json()
    stage = first["cards"][0]["job_stage_id"]
    assert len(first["cards"]) == 2
    assert first["remaining"][stage] == 3
    assert next(c for c in first["columns"] if c["job_stage_id"] == stage)["applications"] == 5
    pages = first["cards"]
    after = first["next_after"][stage]
    while after:
        page = client.get(url, params={"limit": 2, "after": after, "stage_id": stage}).json()
        # A later page is cards only; the board already has its columns and tags.
        assert page["columns"] == [] and page["available_tags"] == []
        pages += page["cards"]
        after = page["next_after"].get(stage)
    assert sorted(c["application_id"] for c in pages) == sorted(ids)
    filtered = client.get(url, params={"limit": 1, "query": "Person 4"}).json()
    assert [c["candidate_name"] for c in filtered["cards"]] == ["Person 4 Page"]
    candidate = filtered["cards"][0]["candidate_id"]
    tag_response = client.post(f"/api/candidates/{candidate}/tags", json={"name": "Later page"})
    assert tag_response.status_code == 201, tag_response.text
    tag = tag_response.json()[0]["id"]
    tagged = client.get(url, params={"limit": 1, "tag_id": tag}).json()
    assert [c["candidate_id"] for c in tagged["cards"]] == [candidate]
    assert any(
        t["id"] == tag for t in client.get(url, params={"limit": 1}).json()["available_tags"]
    )
    # Age this disposable fixture as the history tests do; runtime writes still
    # go through decisions. SET LOCAL restores the trigger mode on transaction exit.
    with db.transaction():
        db.execute("set local session_replication_role = replica")
        db.execute(
            "update application_stage_entry set entered_at=now()-interval '8 days'"
            " where application_id=%s and exited_at is null",
            (ids[-1],),
        )
    # Cards without a name read "Unnamed candidate", on the server as on the
    # board, so the name filter finds them past the first page too.
    db.execute(
        "update candidate set first_name=null, last_name=null where id=("
        "select candidate_id from application where id=%s)",
        (ids[-1],),
    )
    unnamed = client.get(url, params={"limit": 1, "query": "unnamed"}).json()
    assert [c["application_id"] for c in unnamed["cards"]] == [ids[-1]]
    assert unnamed["cards"][0]["candidate_name"] is None
    waiting = client.get(url, params={"limit": 1, "waiting_only": True}).json()
    assert [c["application_id"] for c in waiting["cards"]] == [ids[-1]]
    assert client.get(url, params={"limit": 1001}).status_code == 422
    assert client.get(url, params={"after": ids[0]}).status_code == 422


def test_board_pages_survive_changes_and_keep_a_moved_card_in_view(http):
    client, db, data = http
    ids = []
    for i in range(6):
        response = client.post(
            f"/api/careers/{data['slug']}/jobs/{data['job']}/apply",
            json={
                "first_name": f"Mover {i}",
                "last_name": "Page",
                "email": f"mover-{i}@example.test",
                "consent_to_processing": True,
            },
        )
        assert response.status_code == 200, response.text
        ids.append(response.json()["application_id"])
    login(client, data)
    url = f"/api/jobs/{data['job']}/board"
    first = client.get(url, params={"limit": 2}).json()
    stage = first["cards"][0]["job_stage_id"]
    later = next(
        c["job_stage_id"]
        for c in first["columns"]
        if c["job_stage_id"] != stage and not c["is_terminal"]
    )
    assert [c["application_id"] for c in first["cards"]] == ids[:2]

    # A colleague moves two people out of the first page's stage before the
    # next page is asked for. Counting would now skip two; the cursor does not.
    for moved in ids[:2]:
        response = client.post(
            f"/api/applications/{moved}/advance", json={"to_stage_id": str(later)}
        )
        assert response.status_code == 200, response.text
    page = client.get(
        url, params={"limit": 2, "after": first["next_after"][stage], "stage_id": stage}
    ).json()
    assert [c["application_id"] for c in page["cards"]] == ids[2:4]

    # The last applicant moves on, into a stage whose first page is full: a
    # reload pinned to them still shows them, and counts them only once.
    for moved in ids[4:]:
        response = client.post(
            f"/api/applications/{moved}/advance", json={"to_stage_id": str(later)}
        )
        assert response.status_code == 200, response.text
    pinned = client.get(url, params={"limit": 2, "pin": ids[-1]}).json()
    in_later = [c["application_id"] for c in pinned["cards"] if c["job_stage_id"] == later]
    assert in_later == [*ids[:2], ids[-1]]
    assert pinned["remaining"][later] == 1
    # As many cards per stage as the board was showing come back on reload.
    kept = client.get(url, params={"limit": 4}).json()
    assert len([c for c in kept["cards"] if c["job_stage_id"] == later]) == 4


def test_read_cleanup_finishes_when_disconnect_poll_consumes_cancellation(fake_db):
    async def scenario():
        entered = asyncio.Event()

        class SwallowingRequest(FakeRequest):
            async def is_disconnected(self):
                entered.set()
                try:
                    await asyncio.Event().wait()
                except asyncio.CancelledError:
                    # Reproduce the AnyIO CancelScope race in Starlette's poll.
                    return False

        reads = read_tx(SwallowingRequest(), principal())
        conn = await reads.__anext__()
        await entered.wait()
        await asyncio.wait_for(reads.aclose(), timeout=0.5)
        assert not conn.cancelled
        assert capacity.slots.active == 0

    asyncio.run(scenario())
