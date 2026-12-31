"""Database access and tenant context.

Everything the request path does with the database goes through `tenant_tx`.
That is deliberate: row-level security only protects us if the two session
settings it reads are actually set, and funnelling every query through one
context manager is what makes forgetting them impossible.
"""

from __future__ import annotations

import asyncio
import sys
import uuid
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import psycopg
from psycopg.rows import DictRow, dict_row
from psycopg_pool import AsyncConnectionPool

from ats.config import settings
from ats.timing import TimedCursor, phase

# Every connection leaves _configure with a dict row factory, so this is what
# callers actually hold. Stating it once here is what lets the type checker see
# `row["status"]` for what it is instead of an index into a tuple.
Conn = psycopg.AsyncConnection[DictRow]

_pool: AsyncConnectionPool | None = None
_auth_pool: AsyncConnectionPool | None = None


@asynccontextmanager
async def candidate_read_scope(conn: Conn, candidate_ids: list[uuid.UUID]) -> AsyncIterator[None]:
    """Restrict permission-set construction to profiles this read will use.

    The database still checks each family's ordinary access rules. This hint
    grants no access, persists only in this transaction and is restored for
    subsequent reads, including nested uses.
    """
    previous = await (
        await conn.execute("select current_setting('ats.candidate_read_ids', true) as ids")
    ).fetchone()
    assert previous is not None
    await conn.execute(
        "select set_config('ats.candidate_read_ids', %s, true)",
        ("{" + ",".join(str(candidate) for candidate in candidate_ids) + "}",),
    )
    failed = False
    try:
        yield
    except psycopg.Error:
        failed = True
        raise
    finally:
        # An aborted transaction cannot execute SQL. Its rollback also removes
        # this LOCAL setting; preserve the original database exception.
        if not failed:
            await conn.execute(
                "select set_config('ats.candidate_read_ids', %s, true)",
                (previous["ids"] or "",),
            )


@dataclass(frozen=True, slots=True)
class Principal:
    """Who is making the request, and on whose behalf."""

    org_id: uuid.UUID
    user_id: uuid.UUID


class TenantContextError(RuntimeError):
    """Raised when the connection cannot be put into a safe state."""


async def _configure(conn: psycopg.AsyncConnection[object]) -> None:
    """Prepare a pooled connection before it is ever handed out.

    Dropping to the unprivileged role here rather than per request means a code
    path that forgets to do it does not exist.
    """
    conn.row_factory = dict_row
    conn.cursor_factory = TimedCursor
    role = settings().db_role
    try:
        await conn.execute(f'set role "{role}"')
        # The pool requires this callback to hand back an idle connection, and
        # psycopg opens a transaction implicitly. Committing both satisfies that
        # and makes the role stick for the session, where a rollback would
        # silently undo it.
        await conn.commit()
    except psycopg.Error as exc:
        raise TenantContextError(
            f"Could not assume role {role!r}. Grant the connecting user membership "
            f'in it: GRANT "{role}" TO <login user>.'
        ) from exc


def _check_event_loop() -> None:
    """Fail clearly if the loop cannot carry async psycopg.

    Without this the pool retries forever and the only symptom is a repeating
    connection error that never names the real cause. See ats/__main__.py.
    """
    if sys.platform != "win32":
        return
    loop = asyncio.get_running_loop()
    if type(loop).__name__ == "ProactorEventLoop":
        raise TenantContextError(
            "psycopg cannot run async on Windows' ProactorEventLoop. Start the "
            "server with `python -m ats`, which sets the selector policy before "
            "the loop is created, rather than invoking uvicorn directly."
        )


async def open_pool() -> AsyncConnectionPool:
    global _pool, _auth_pool
    if _pool is None:
        _check_event_loop()
        cfg = settings()
        reserved = min(cfg.db_auth_pool_max, cfg.db_pool_max - 1)
        _pool = AsyncConnectionPool(
            cfg.database_url,
            min_size=min(cfg.db_pool_min, cfg.db_pool_max - reserved),
            max_size=cfg.db_pool_max - reserved,
            timeout=cfg.db_pool_timeout_seconds,
            max_waiting=cfg.db_pool_max_waiting,
            configure=_configure,
            open=False,
        )
        try:
            await _pool.open(wait=True)
            if reserved:
                _auth_pool = AsyncConnectionPool(
                    cfg.database_url,
                    min_size=min(1, cfg.db_pool_min),
                    max_size=reserved,
                    timeout=cfg.db_pool_timeout_seconds,
                    max_waiting=cfg.db_pool_max_waiting,
                    configure=_configure,
                    open=False,
                )
                await _auth_pool.open(wait=True)
        except BaseException:
            await close_pool()
            raise
    return _pool


# Present in a checkout, absent from an installed package; the check below
# only runs where the files are there to compare against.
MIGRATIONS = Path(__file__).resolve().parents[2] / "db" / "migrations"


async def pending_migrations() -> list[str] | None:
    """Migration files the database has not applied, or None when unknowable.

    Asked as the login user, before any `set role`, because the tracking table
    belongs to whoever ran db/migrate.py and the application role cannot read it.
    A database behind its migrations fails later and far from the cause: a page
    answers 500 because a table does not exist yet.
    """
    folder = Path(settings().migrations_dir) if settings().migrations_dir else MIGRATIONS
    if not folder.is_dir():
        return None
    files = sorted(path.name for path in folder.glob("*.sql"))
    try:
        async with await psycopg.AsyncConnection.connect(settings().database_url) as conn:
            found = await conn.execute("select to_regclass('schema_migration')")
            tracked = await found.fetchone()
            if tracked is None or tracked[0] is None:
                return files
            rows = await (await conn.execute("select filename from schema_migration")).fetchall()
    except psycopg.Error:
        return None
    applied = {row[0] for row in rows}
    return [name for name in files if name not in applied]


async def close_pool() -> None:
    global _pool, _auth_pool
    if _auth_pool is not None:
        await _auth_pool.close()
        _auth_pool = None
    if _pool is not None:
        await _pool.close()
        _pool = None


def pool() -> AsyncConnectionPool:
    if _pool is None:
        raise TenantContextError("Connection pool is not open.")
    return _pool


@asynccontextmanager
async def tenant_tx(principal: Principal) -> AsyncIterator[Conn]:
    """A transaction scoped to one organization and one user.

    `set local` ties the settings to the transaction, so they are discarded on
    commit or rollback and cannot leak to the next request that borrows this
    pooled connection.
    """
    async with _pooled_connection(pool(), "pool") as conn:
        async with conn.transaction():
            await conn.execute(
                "select set_config('ats.org_id', %s, true),"
                "       set_config('ats.user_id', %s, true)",
                (str(principal.org_id), str(principal.user_id)),
            )
            yield conn


@asynccontextmanager
async def public_tx(org_id: uuid.UUID) -> AsyncIterator[Conn]:
    """A transaction for an unauthenticated visitor to one organization.

    The careers site has no user, but it does have a tenant: the organization
    whose slug is in the URL. Setting the org and leaving the user unset means
    every ordinary row-level policy still applies, and the ones that additionally
    require membership, EEO answers in particular, return nothing. That is a
    better default than exposing each public table through its own function.
    """
    async with _pooled_connection(pool(), "pool") as conn:
        async with conn.transaction():
            await conn.execute(
                "select set_config('ats.org_id', %s, true),"
                "       set_config('ats.user_id', '', true)",
                (str(org_id),),
            )
            yield conn


@asynccontextmanager
async def unscoped_tx(*, authentication: bool = False) -> AsyncIterator[Conn]:
    """A transaction with no tenant context.

    Only for work that legitimately precedes knowing the organization, such as
    resolving a session. Row-level security still applies, so anything
    org-scoped returns nothing here.
    """
    selected = _auth_pool if authentication and _auth_pool is not None else pool()
    async with _pooled_connection(selected, "auth_pool" if authentication else "pool") as conn:
        async with conn.transaction():
            yield conn


@asynccontextmanager
async def _pooled_connection(
    selected: AsyncConnectionPool,
    name: str,
) -> AsyncIterator[Conn]:
    async with AsyncExitStack() as stack:
        with phase(name):
            conn = await stack.enter_async_context(selected.connection())
        yield cast(Conn, conn)
