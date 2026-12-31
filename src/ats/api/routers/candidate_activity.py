"""Everything that happened to one person, newest first.

The profile's tabs each hold one kind of thing: applications, interviews,
messages, notes. Answering "what happened with Ada last month?" meant opening
all of them and putting the dates together by eye. This reads them into one
list instead.

It adds nothing to what the caller may see. Every source table keeps its own
row-level policy, so a colleague's private note, correspondence on a job the
caller has no part in, or a talent pool they do not manage simply never
appears. Offers are the exception that is checked here, because their policy
is only the organization's: they show only to people who manage the job, as
on the Applications tab. Feedback shows who sent it and when, never the
recommendation, so the list cannot tell an interviewer who still owes a
scorecard what the others thought.
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel

from ats.api.deps import Caller, Tx
from ats.api.routers.candidates import _require_view

router = APIRouter(prefix="/candidates", tags=["candidates"])

ActivityKind = Literal[
    "application", "email", "note", "interview", "feedback", "document", "offer",
    "consent", "tag", "pool", "referral", "outreach", "merge",
]
KINDS: tuple[str, ...] = ActivityKind.__args__  # type: ignore[attr-defined]


class ActivityEvent(BaseModel):
    kind: ActivityKind
    at: dt.datetime
    title: str
    detail: str | None
    actor: str | None
    job_title: str | None
    application_id: uuid.UUID | None
    # The profile tab where the whole of it is.
    tab: str


class Activity(BaseModel):
    events: list[ActivityEvent]
    # Pass as `before` for the next, older page; none when there is no more.
    next_before: dt.datetime | None
    # How many of each kind there are, for the filter.
    counts: dict[str, int]


# Each source in the same columns. `fam` is the person's whole merge family,
# so activity recorded against an earlier duplicate record still shows.
EVENTS = """
with fam as (select unnest(candidate_family(%(candidate)s)) as id),
apps as (
  select a.id, a.job_id, j.title as job_title
    from application a join job j on j.id = a.job_id
   where a.candidate_id in (select id from fam)
),
events as (
  select 'application' as kind, d.occurred_at as at,
         case d.decision_type
           when 'apply' then 'Applied'
           when 'advance' then 'Moved to ' || coalesce(ts.name, 'the next stage')
           when 'reject' then 'Rejected'
           when 'hold' then 'Put on hold'
           when 'resume' then 'Taken off hold'
           when 'withdraw' then 'Withdrew'
           when 'offer_extend' then 'Offer extended'
           when 'offer_accept' then 'Offer accepted'
           when 'offer_decline' then 'Offer declined'
           when 'hire' then 'Hired'
           when 'reopen' then 'Application reopened'
         end
         || case when d.supersedes_id is not null then ' (correction)' else '' end as title,
         nullif(concat_ws(' · ', rc.label, d.note, d.correction_note), '') as detail,
         case when d.is_automated then 'Automation' else u.full_name end as actor,
         a.job_title, a.id as application_id, 'applications' as tab
    from decision d
    join apps a on a.id = d.application_id
    left join job_stage ts on ts.id = d.to_stage_id
    left join reason_code rc on rc.id = d.reason_code_id
    left join app_user u on u.id = d.actor_user_id
  union all
  select 'email', coalesce(m.sent_at, m.created_at),
         case when m.direction = 'inbound' then 'Email received'
              when m.status in ('failed', 'bounced') then 'Email not delivered'
              when m.status = 'queued' then 'Email waiting to send'
              else 'Email sent' end,
         coalesce(nullif(m.subject, ''), left(m.body_text, 120)),
         case when m.direction = 'inbound' then null else u.full_name end,
         a.job_title, c.application_id, 'messages'
    from message m
    join conversation c on c.id = m.conversation_id
    left join apps a on a.id = c.application_id
    left join app_user u on u.id = m.sent_by
   where c.candidate_id in (select id from fam)
  union all
  select 'email', su.sent_at, 'Told their application is still with us',
         'Automatic update after longer than usual at ' || s.name, null,
         a.job_title, su.application_id, 'applications'
    from candidate_status_update su
    join apps a on a.id = su.application_id
    join application_stage_entry e on e.id = su.stage_entry_id
    join job_stage s on s.id = e.job_stage_id
  union all
  select 'note', n.created_at,
         case n.visibility when 'private' then 'Private note'
                           when 'restricted' then 'Note to the people mentioned'
                           else 'Note' end,
         left(n.body_md, 200), u.full_name, a.job_title, n.application_id, 'notes'
    from note n
    left join apps a on a.id = n.application_id
    left join app_user u on u.id = n.author_id
   where n.candidate_id in (select id from fam)
  union all
  select 'interview', coalesce(i.scheduled_start, i.created_at),
         case i.status when 'cancelled' then 'Interview cancelled'
                       when 'no_show' then 'Did not attend an interview'
                       when 'unscheduled' then 'Interview to schedule'
                       when 'completed' then 'Interview held'
                       else case when i.scheduled_start < now() then 'Interview held'
                                 else 'Interview booked' end end,
         i.title, u.full_name, a.job_title, i.application_id, 'interviews'
    from interview i
    join apps a on a.id = i.application_id
    left join app_user u on u.id = i.created_by
  union all
  select 'feedback', s.submitted_at, 'Feedback sent',
         i.title, u.full_name, a.job_title, s.application_id, 'interviews'
    from scorecard s
    join apps a on a.id = s.application_id
    left join interview i on i.id = s.interview_id
    left join app_user u on u.id = s.submitted_by
   where s.submitted_at is not null
  union all
  select 'document', doc.created_at,
         case when doc.from_candidate then 'Sent a document' else 'Document added' end,
         doc.filename || ' (' || replace(doc.kind::text, '_', ' ') || ')',
         case when doc.from_candidate then null else u.full_name end,
         a.job_title, doc.application_id, 'overview'
    from document doc
    left join apps a on a.id = doc.application_id
    left join app_user u on u.id = doc.uploaded_by
   where doc.candidate_id in (select id from fam)
  union all
  select 'offer', coalesce(o.decided_at, o.extended_at, o.created_at),
         'Offer ' || replace(o.status::text, '_', ' '),
         nullif(concat_ws(' ', o.currency, to_char(o.base_salary, 'FM999,999,999'),
                          'per ' || o.pay_interval::text), ''),
         u.full_name, a.job_title, o.application_id, 'applications'
    from offer o
    join apps a on a.id = o.application_id
    left join app_user u on u.id = o.created_by
   where can_manage_job(a.job_id)
  union all
  select 'consent', cr.occurred_at,
         (case when cr.granted then 'Agreed to ' else 'Withdrew agreement to ' end)
         || case cr.purpose
              when 'application_processing' then 'their application being processed'
              when 'talent_pool' then 'being kept on file'
              when 'marketing' then 'marketing'
              when 'background_check' then 'a background check'
              when 'ai_assisted_screening' then 'AI-assisted screening'
              when 'interview_recording' then 'interviews being recorded'
              else replace(cr.purpose::text, '_', ' ') end,
         replace(cr.captured_via, '_', ' '), null, null, null, 'privacy'
    from consent_record cr
   where cr.candidate_id in (select id from fam)
  union all
  select 'tag', ct.created_at, 'Tagged ' || t.name::text, null, u.full_name,
         null, null, 'overview'
    from candidate_tag ct
    join tag t on t.id = ct.tag_id
    left join app_user u on u.id = ct.tagged_by
   where ct.candidate_id in (select id from fam)
  union all
  select 'pool', pm.added_at, 'Added to the talent pool ' || p.name, pm.note, u.full_name,
         null, null, 'overview'
    from talent_pool_member pm
    join talent_pool p on p.id = pm.pool_id
    left join app_user u on u.id = pm.added_by
   where pm.candidate_id in (select id from fam)
  union all
  select 'referral', r.created_at, 'Referred', r.relationship, u.full_name,
         j.title, r.application_id, 'applications'
    from referral r
    left join job j on j.id = r.job_id
    left join app_user u on u.id = r.referred_by
   where r.candidate_id in (select id from fam)
  union all
  select 'outreach', e.started_at, 'Outreach started: ' || s.name,
         case when e.ended_at is not null
              then 'Stopped' || coalesce(': ' || replace(e.stop_reason, '_', ' '), '') end,
         u.full_name, j.title, null, 'overview'
    from outreach_enrollment e
    join outreach_sequence s on s.id = e.sequence_id
    left join job j on j.id = e.job_id
    left join app_user u on u.id = e.sender_id
   where e.candidate_id in (select id from fam)
  union all
  select 'merge', cm.merged_at, 'A duplicate record was merged in', null, u.full_name,
         null, null, 'overview'
    from candidate_merge cm
    left join app_user u on u.id = cm.merged_by
   where cm.winner_id in (select id from fam)
)
"""


@router.get("/{candidate_id}/activity", response_model=Activity)
async def candidate_activity(
    candidate_id: uuid.UUID,
    conn: Tx,
    caller: Caller,
    kind: list[ActivityKind] = Query(default=[]),  # noqa: B008 - FastAPI's own idiom
    before: dt.datetime | None = None,
    limit: int = 50,
) -> Activity:
    await _require_view(conn, candidate_id)
    limit = max(1, min(limit, 200))
    kinds: list[str] = list(kind) or list(KINDS)
    params = {"candidate": candidate_id, "kinds": kinds, "before": before,
              "limit": limit + 1}
    rows = await (
        await conn.execute(
            EVENTS
            + """
            select * from events
             where at is not null and kind = any(%(kinds)s)
               and (%(before)s::timestamptz is null or at < %(before)s::timestamptz)
             order by at desc, kind
             limit %(limit)s
            """,  # noqa: S608 - constants
            params,
        )
    ).fetchall()
    counted = await (
        await conn.execute(
            EVENTS + " select kind, count(*)::int as n from events where at is not null"
            " group by kind",
            params,
        )
    ).fetchall()
    more = len(rows) > limit
    rows = rows[:limit]
    return Activity(
        events=[ActivityEvent(**row) for row in rows],
        next_before=rows[-1]["at"] if more and rows else None,
        counts={row["kind"]: row["n"] for row in counted},
    )
