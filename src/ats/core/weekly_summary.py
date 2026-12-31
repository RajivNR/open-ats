"""The Monday summary email (migration 0098).

Written for one person at a time, inside a transaction as them, so every
count is of what they can see: their jobs' new applicants, who moved, the
interviews held and coming, offers and hires, and what waits on them. A week
with nothing in it sends nothing.
"""

from __future__ import annotations

import logging
from typing import Any

from ats.core.email_config import site_address
from ats.db import Conn, Principal, tenant_tx, unscoped_tx

log = logging.getLogger("ats.worker")

_COUNTS = """
with mine as (select j.id, j.title from job j where j.status = 'open' and can_view_job(j.id))
select
  (select count(*) from application a join mine on mine.id = a.job_id
    where not a.is_prospect and a.applied_at > now() - interval '7 days')::int as new_applicants,
  (select count(*) from decision d join application a on a.id = d.application_id
     join mine on mine.id = a.job_id
    where d.decision_type = 'advance' and d.occurred_at > now() - interval '7 days')::int
    as moved,
  (select count(*) from interview i join application a on a.id = i.application_id
     join mine on mine.id = a.job_id
    where i.status in ('scheduled', 'rescheduled', 'completed')
      and i.scheduled_start between now() - interval '7 days' and now())::int as interviews_held,
  (select count(*) from interview i join application a on a.id = i.application_id
     join mine on mine.id = a.job_id
    where i.status in ('scheduled', 'rescheduled')
      and i.scheduled_start between now() and now() + interval '7 days')::int
    as interviews_coming,
  (select count(*) from offer o join application a on a.id = o.application_id
     join mine on mine.id = a.job_id
    where o.extended_at > now() - interval '7 days')::int as offers_made,
  (select count(*) from decision d join application a on a.id = d.application_id
     join mine on mine.id = a.job_id
    where d.decision_type = 'hire' and d.occurred_at > now() - interval '7 days')::int as hires,
  (select count(*) from application a join mine on mine.id = a.job_id
     join application_stage_entry e on e.application_id = a.id and e.exited_at is null
     join job_stage s on s.id = e.job_stage_id and not s.is_terminal
     cross join job_health_setting(current_org_id()) hs
    where a.status = 'active'
      and e.entered_at < now() - make_interval(days => hs.stuck_days))::int as stuck,
  (select count(*) from interview i
     join interview_participant p on p.interview_id = i.id and p.role = 'interviewer'
    where p.user_id = current_user_id()
      and i.status in ('scheduled', 'rescheduled', 'completed')
      and coalesce(i.scheduled_end, i.scheduled_start) < now()
      and coalesce(i.scheduled_end, i.scheduled_start) > now() - interval '30 days'
      and not exists (select 1 from scorecard s where s.interview_id = i.id
                       and s.submitted_by = p.user_id and s.submitted_at is not null))::int
    as feedback_owed
"""

_BY_JOB = """
select j.title, count(a.id)::int as n
  from job j join application a on a.job_id = j.id
 where j.status = 'open' and can_view_job(j.id) and not a.is_prospect
   and a.applied_at > now() - interval '7 days'
 group by j.id, j.title order by 2 desc, 1 limit 5
"""


def _plural(n: int, one: str, many: str | None = None) -> str:
    return f"{n} {one if n == 1 else (many or one + 's')}"


async def summary_for(conn: Conn, first_name: str | None) -> tuple[str, str] | None:
    """The subject and body of the caller's summary, or None for an empty week."""
    from ats.core.inbox_queries import THREADS as _THREADS

    counts: dict[str, Any] = dict(await (await conn.execute(_COUNTS, ())).fetchone() or {})
    replies = await (
        await conn.execute(
            f"select count(*)::int as n from ({_THREADS}) t"
            " where t.waiting_since is not null and t.assignee_id = current_user_id()",
            (),
        )
    ).fetchone()
    counts["replies"] = replies["n"] if replies else 0
    if not any(counts.values()):
        return None
    by_job = await (await conn.execute(_BY_JOB, ())).fetchall()
    base = site_address()

    lines = [
        f"Hello {first_name or 'there'},",
        "",
        "Your hiring week, across the jobs you can see:",
        "",
    ]
    week = [
        (counts["new_applicants"], _plural(counts["new_applicants"], "new applicant")),
        (counts["moved"], f"{_plural(counts['moved'], 'person', 'people')} moved forward"),
        (counts["interviews_held"], f"{_plural(counts['interviews_held'], 'interview')} held"),
        (counts["offers_made"], _plural(counts["offers_made"], "offer") + " made"),
        (counts["hires"], _plural(counts["hires"], "hire")),
    ]
    lines += [f"- {text}" for n, text in week if n] or ["- A quiet week: nothing new."]
    if by_job:
        lines += ["", "Where applicants came in:"]
        lines += [f"- {row['title']}: {row['n']}" for row in by_job]
    ahead = [
        (
            counts["interviews_coming"],
            f"{_plural(counts['interviews_coming'], 'interview')} booked for the week ahead",
        ),
    ]
    waiting = [
        (
            counts["replies"],
            f"{_plural(counts['replies'], 'candidate reply', 'candidate replies')} waiting on you"
            + (f": {base}/inbox" if base else ""),
        ),
        (counts["feedback_owed"], f"{_plural(counts['feedback_owed'], 'scorecard')} you still owe"),
        (
            counts["stuck"],
            f"{_plural(counts['stuck'], 'person', 'people')} in one stage"
            " longer than they should be",
        ),
    ]
    if any(n for n, _ in ahead):
        lines += ["", "Coming up:"] + [f"- {text}" for n, text in ahead if n]
    if any(n for n, _ in waiting):
        lines += ["", "Waiting:"] + [f"- {text}" for n, text in waiting if n]
    if base:
        lines += ["", f"The full picture is in Reports: {base}/reports"]
    lines += [
        "",
        "You get this because you asked for it under Reports. Stop it there any time.",
    ]
    # The first two things that happened, so the subject is never "0 of" something.
    happened = [text for n, text in week if n]
    if counts["replies"]:
        happened.append(f"{_plural(counts['replies'], 'reply', 'replies')} waiting on you")
    subject = "Your hiring week" + (f": {', '.join(happened[:2])}" if happened else "")
    return subject, "\n".join(lines)


async def send_weekly_summaries() -> None:
    if not site_address():
        return
    async with unscoped_tx() as conn:
        due = await (await conn.execute("select * from weekly_summaries_due(200)")).fetchall()
    sent = 0
    for row in due:
        principal = Principal(row["org_id"], row["user_id"])
        async with tenant_tx(principal) as conn:
            first = (row["full_name"] or "").split()
            summary = await summary_for(conn, first[0] if first else None)
        async with unscoped_tx() as conn:
            await conn.execute(
                "select weekly_summary_sent(%s, %s, %s, %s)",
                (
                    row["org_id"],
                    row["user_id"],
                    summary[0] if summary else None,
                    summary[1] if summary else None,
                ),
            )
        sent += summary is not None
    if sent:
        log.info("Sent %s weekly summaries.", sent)
