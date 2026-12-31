"""Whether background work is running (0081).

The worker, inside the API process or on its own, records each pass. Queued
email, reminders, surveys and outreach go only while it runs, so the screens
that queue them can say when it has stopped rather than leave email waiting
unexplained.
"""

from __future__ import annotations

import datetime as dt

from ats.db import Conn

# A pass starts every ten seconds; a slow mail server or webhook receiver can
# hold one up for a minute or two before it is fairly called stopped.
STOPPED_AFTER = dt.timedelta(minutes=3)


async def last_ran(conn: Conn) -> dt.datetime | None:
    """When a pass last started, on any process."""
    row = await (
        await conn.execute(
            "select updated_at from installation_setting where key = 'worker_seen_at'"
        )
    ).fetchone()
    return row["updated_at"] if row else None


def running(seen: dt.datetime | None) -> bool:
    return seen is not None and dt.datetime.now(dt.UTC) - seen < STOPPED_AFTER
