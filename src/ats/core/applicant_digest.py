"""The morning email of who applied to a job the day before (migration 0114).

One email per job per person on its hiring team, written inside a transaction
as that person, so it lists only applicants they can see. A day nobody applied
sends nothing.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from uuid import UUID

from ats.core.email_config import site_address
from ats.db import Conn, Principal, tenant_tx, unscoped_tx

BATCH = 200
SHOWN = 10
_ONE_DAY = timedelta(days=1)
log = logging.getLogger("ats.worker")

_APPLICANTS = """
select a.candidate_id,
       case when c.redacted_at is not null then 'A candidate'
            else coalesce(nullif(trim(concat_ws(' ', coalesce(c.preferred_name, c.first_name),
                                                c.last_name)), ''), 'A candidate')
       end as name,
       src.name as source
  from application a
  join job j on j.id = a.job_id and can_view_job(j.id)
  join candidate c on c.id = a.candidate_id
  left join candidate_source src on src.id = a.source_id
 where a.job_id = %s and not a.is_prospect
   and a.created_by is distinct from current_user_id()
   and a.applied_at > %s and a.applied_at <= %s
 order by a.applied_at
"""

# Everyone still at the job's first stage, new or not: what is waiting for a look.
_WAITING = """
select count(*)::int as n, min(s.name) as stage
  from application a
  join job_stage s on s.id = a.current_stage_id and s.kind = 'applied'
 where a.job_id = %s and a.status = 'active' and not a.is_prospect
"""


def _plural(n: int, one: str, many: str | None = None) -> str:
    return f"{n} {one if n == 1 else (many or one + 's')}"


async def digest_for(
    conn: Conn, job_id: UUID, since: datetime, until: datetime, first_name: str | None
) -> tuple[str, str] | None:
    """The subject and body of the caller's digest for one job, or None if it lists nobody."""
    job = await (
        await conn.execute("select title from job where id = %s and can_view_job(id)", (job_id,))
    ).fetchone()
    if job is None:
        return None
    applicants = await (await conn.execute(_APPLICANTS, (job_id, since, until))).fetchall()
    if not applicants:
        return None
    waiting = await (await conn.execute(_WAITING, (job_id,))).fetchone()
    base = site_address()
    title = job["title"]
    count = len(applicants)

    lines = [
        f"Hello {first_name or 'there'},",
        "",
        f"{_plural(count, 'person', 'people')} applied for {title} in the last day:"
        if until - since <= _ONE_DAY
        else f"{_plural(count, 'person', 'people')} applied for {title} since your last digest:",
        "",
    ]
    for row in applicants[:SHOWN]:
        lines.append(
            f"- {row['name']}" + (f", from {row['source']}" if row["source"] else "")
            + f": {base}/candidates/{row['candidate_id']}"
        )
    if count > SHOWN:
        lines.append(f"- and {count - SHOWN} more")
    if waiting and waiting["n"]:
        lines += [
            "",
            f"{_plural(waiting['n'], 'person', 'people')} in {waiting['stage']}"
            f" {'is' if waiting['n'] == 1 else 'are'} waiting for a first look.",
        ]
    lines += [
        "",
        f"Review them: {base}/jobs/{job_id}",
        "",
        f"You get this because you are on the hiring team for {title}."
        " Turn it off under Account, Security.",
    ]
    subject = f"{_plural(count, 'new applicant')}: {title}"
    return subject, "\n".join(lines)


async def send_applicant_digests() -> int:
    if not site_address():
        return 0
    async with unscoped_tx() as conn:
        due = await (
            await conn.execute("select * from applicant_digests_due(%s)", (BATCH,))
        ).fetchall()
    sent = 0
    for row in due:
        async with tenant_tx(Principal(row["org_id"], row["user_id"])) as conn:
            first = (row["full_name"] or "").split()
            digest = await digest_for(
                conn, row["job_id"], row["since"], row["until"], first[0] if first else None
            )
        async with unscoped_tx() as conn:
            await conn.execute(
                "select applicant_digest_sent(%s, %s, %s, %s, %s, %s)",
                (
                    row["org_id"],
                    row["job_id"],
                    row["user_id"],
                    row["until"],
                    digest[0] if digest else None,
                    digest[1] if digest else None,
                ),
            )
        sent += digest is not None
    if sent:
        log.info("Sent %s new applicant digests.", sent)
    return sent
