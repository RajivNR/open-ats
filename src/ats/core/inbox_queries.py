"""Shared inbox read projection; callers supply their tenant-scoped transaction."""

THREADS = """
with threads as (
  select c.id as conversation_id, c.candidate_id, c.handled_at, c.handled_by,
         c.assignee_id is not null as assigned,
         coalesce(c.assignee_id, conversation_owner(c.candidate_id)) as owner_id,
         m.subject, m.body_text, m.direction, m.created_at as last_at,
         (select count(*)::int from message x where x.conversation_id = c.id) as messages,
         (select min(x.created_at) from message x
           where x.conversation_id = c.id and x.direction = 'inbound'
             and x.created_at > coalesce(c.handled_at, '-infinity')
             and not exists (select 1 from message y where y.conversation_id = c.id
                              and y.direction = 'outbound' and y.cancelled_at is null
                              and y.created_at > x.created_at))
           as first_unanswered
    from conversation c
    -- A cancelled message never went, so it neither answers nor shows.
    join lateral (select * from message x where x.conversation_id = c.id
                     and x.cancelled_at is null
                   order by x.created_at desc limit 1) m on true
)
select t.conversation_id, t.candidate_id,
       nullif(btrim(concat_ws(' ', coalesce(p.preferred_name, p.first_name), p.last_name)), '')
         as candidate_name,
       (select j.title from application a join job j on j.id = a.job_id
         where a.candidate_id = any(candidate_family(t.candidate_id))
         order by (a.status in ('active', 'on_hold')) desc, a.applied_at desc limit 1)
         as job_title,
       t.subject, left(regexp_replace(coalesce(t.body_text, ''), '\\s+', ' ', 'g'), 200)
         as preview,
       t.direction = 'inbound' as from_candidate, t.last_at,
       case when t.direction = 'inbound'
             and (t.handled_at is null or t.handled_at < t.last_at)
            then coalesce(t.first_unanswered, t.last_at) end as waiting_since,
       t.messages, t.owner_id as assignee_id, u.full_name as assignee_name, t.assigned,
       t.handled_at, h.full_name as handled_by_name
  from threads t
  join candidate p on p.id = t.candidate_id and p.redacted_at is null
  left join app_user u on u.id = t.owner_id
  left join app_user h on h.id = t.handled_by
"""
