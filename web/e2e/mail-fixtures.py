"""Read synthetic queued email links, without delivering mail to a provider."""

import asyncio
import os
import re
import sys

import psycopg
from psycopg.conninfo import conninfo_to_dict

url = os.environ["DATABASE_URL"]
database = conninfo_to_dict(url).get("dbname", "")
if database != "ats_e2e" and not database.startswith("ats_test_browser_"):
    raise SystemExit("Mail browser fixtures require the disposable browser-test database")

if sys.argv[1] == "surveys":
    from ats.core.experience_survey import send_experience_surveys
    from ats.db import close_pool, open_pool

    async def queue_surveys():
        await open_pool()
        try:
            await send_experience_surveys()
        finally:
            await close_pool()

    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    asyncio.run(queue_surveys())
else:
    address, purpose = sys.argv[1:3]
    if not address.endswith("@example.test"):
        raise SystemExit("Only synthetic test mail may be read")
    with psycopg.connect(url, connect_timeout=5) as db:
        row = db.execute(
            "select body_text from system_email where to_address=%s and purpose=%s "
            "order by created_at desc limit 1", (address, purpose),
        ).fetchone()
    if not row:
        raise SystemExit("Expected queued test email was not found")
    link = re.search(r"https?://[^\s<>]+/(?:reference|survey)/[^\s<>]+", row[0])
    if not link:
        raise SystemExit("Expected reference/survey link was not found")
    print(link.group())
