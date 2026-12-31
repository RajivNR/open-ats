"""Retryable storage cleanup shared by HTTP erasure and background retention."""

from __future__ import annotations

import logging

from ats.core.storage import get_storage
from ats.db import unscoped_tx

log = logging.getLogger("ats.privacy")


async def purge_files() -> None:
    """Delete stored files no document refers to any more.

    Runs in its own transaction, after the erasure that queued the files has
    committed. Rows not yet committed are invisible here, so nothing is deleted
    early, and the worker retries whatever this misses.
    """
    storage = get_storage()
    try:
        async with unscoped_tx() as conn:
            rows = await (
                await conn.execute("select * from pending_storage_purges(200)")
            ).fetchall()
            for row in rows:
                await storage.delete(row["storage_key"])
                await conn.execute("select complete_storage_purge(%s)", (row["id"],))
    except Exception:  # The worker retries; a failed purge must not surface as a failed erasure.
        log.exception("Stored file purge failed.")
