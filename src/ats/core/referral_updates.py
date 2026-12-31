"""Telling referrers how their referrals are going (0104).

Runs in the worker's once-a-minute pass. Each referral is emailed about at
most once per step (started on, hired, not going ahead), in the same broad
terms the Referrals page uses, and links back to that page, so the site's
address is needed.
"""

from __future__ import annotations

import logging

from ats.core.email_config import site_address
from ats.db import unscoped_tx

log = logging.getLogger("ats.worker")


async def send_referral_updates() -> None:
    base = site_address()
    if not base:
        return
    async with unscoped_tx() as conn:
        row = await (
            await conn.execute("select referral_updates(%s, 200) as n", (base,))
        ).fetchone()
    if row and row["n"]:
        log.info("Told %s referrers how their referral is going.", row["n"])
