-- 0072_team_notifications.sql
-- Email the person something is waiting on.
--
-- Everything that needs a member of the team was already in the workspace: a
-- follow-up on their Overview when a candidate writes, sends a document, asks
-- to move an interview or signs an offer that needs signing back; a
-- requisition waiting for their approval; an offer waiting for an owner or
-- administrator; feedback owed after an interview. None of it reached anyone
-- who had not opened the workspace. Now each is also one email, to the one
-- person it waits on, once.
--
-- The worker writes the emails, because only it knows the site's address for
-- the link in them; these functions decide who is owed what and remember who
-- was told, so nobody is told twice. Each person can turn the emails off.
-- Follow-ups and owed feedback count only while they are recent, so turning
-- this on does not announce a backlog; waiting approvals are announced once.

alter table app_user add column email_notifications boolean not null default true;

create table team_notice (
  org_id     uuid not null references organization(id) on delete cascade,
  kind       text not null check (kind in ('follow_up', 'requisition_approval', 'offer_approval', 'feedback_owed')),
  ref_id     uuid not null,
  user_id    uuid not null references app_user(id) on delete cascade,
  email_id   uuid references system_email(id) on delete set null,
  created_at timestamptz not null default now(),
  primary key (kind, ref_id, user_id)
);
alter table team_notice enable row level security;
alter table team_notice force row level security;
create policy tenant_isolation on team_notice
  using (org_id = current_org_id()) with check (org_id = current_org_id());

-- A person's own switch, and only their own.
create function set_email_notifications(p_on boolean) returns boolean
language plpgsql security definer
set search_path = public, pg_temp
as $$
begin
  if current_user_id() is null then
    raise exception 'Sign in first' using errcode = 'insufficient_privilege';
  end if;
  update app_user set email_notifications = p_on where id = current_user_id();
  return p_on;
end;
$$;

-- What is owed to whom and not yet sent, with what the email needs to say.
create function team_notices_due(p_limit integer)
returns table(
  kind text, ref_id uuid, org_id uuid, user_id uuid, to_address text, first_name text,
  org_name text, about text, candidate_id uuid, candidate_name text, job_id uuid,
  job_title text, due_at timestamptz
)
language sql stable security definer
set search_path = public, pg_temp
as $$
  with notices as (
    -- A follow-up assigned to someone: a candidate's message, upload or ask to
    -- move an interview, an offer to sign back, or an automation rule.
    select 'follow_up'::text as kind, t.id as ref_id, t.org_id, t.assignee_id as user_id,
           t.title as about, a.candidate_id, a.job_id, t.due_at
      from follow_up_task t
      join application a on a.id = t.application_id
     where t.completed_at is null and t.created_at > now() - interval '2 days'
    union all
    -- The approver whose turn it is on a requisition.
    select 'requisition_approval', s.id, s.org_id, s.approver_id, null, null, r.job_id, null
      from requisition_approval s
      join requisition_approval_round r on r.id = s.round_id and r.outcome = 'pending'
     where s.status = 'pending'
       and s.position = (select min(x.position) from requisition_approval x
                          where x.round_id = r.id and x.status = 'pending')
    union all
    -- An offer waiting for approval: every owner and administrator but its author.
    select 'offer_approval', o.id, o.org_id, m.user_id, null, a.candidate_id, a.job_id, null
      from offer o
      join application a on a.id = o.application_id
      join membership m on m.org_id = o.org_id and m.is_active and m.role in ('owner', 'admin')
     where o.status = 'pending_approval' and m.user_id is distinct from o.created_by
    union all
    -- Feedback owed: an interviewer on an interview that has ended, with no
    -- scorecard in, told an hour after it ends and not after three days.
    select 'feedback_owed', p.id, p.org_id, p.user_id, i.title, a.candidate_id, a.job_id, null
      from interview_participant p
      join interview i on i.id = p.interview_id
      join application a on a.id = i.application_id
     where p.role = 'interviewer'
       and i.status in ('scheduled', 'rescheduled', 'completed')
       and coalesce(i.scheduled_end, i.scheduled_start + interval '1 hour')
           between now() - interval '3 days' and now() - interval '1 hour'
       and not exists (select 1 from scorecard sc
                        where sc.interview_id = i.id and sc.submitted_by = p.user_id
                          and sc.submitted_at is not null)
  )
  select n.kind, n.ref_id, n.org_id, n.user_id, u.email::text,
         nullif(split_part(coalesce(u.full_name, ''), ' ', 1), ''), o.name, n.about,
         n.candidate_id,
         case when c.redacted_at is not null then 'a candidate'
              else nullif(trim(concat_ws(' ', coalesce(c.preferred_name, c.first_name), c.last_name)), '')
         end,
         n.job_id, j.title, n.due_at
    from notices n
    join app_user u on u.id = n.user_id
     and u.is_active and not u.is_service and u.email_notifications
    join membership m on m.org_id = n.org_id and m.user_id = n.user_id and m.is_active
    join organization o on o.id = n.org_id
    left join candidate c on c.id = n.candidate_id
    left join job j on j.id = n.job_id
   where not exists (select 1 from team_notice tn
                      where tn.kind = n.kind and tn.ref_id = n.ref_id and tn.user_id = n.user_id)
   limit p_limit;
$$;

-- Queue one notice, once. Returns false when it had already been sent.
create function team_notice_queue(
  p_kind text, p_ref uuid, p_user uuid, p_subject text, p_body text
) returns boolean
language plpgsql security definer
set search_path = public, pg_temp
as $$
declare
  v_org   uuid;
  v_email citext;
  v_mail  uuid;
begin
  -- The worker passes back a row team_notices_due gave it; this checks only
  -- that the person can still be written to about something in that org.
  select m.org_id, u.email into v_org, v_email
    from app_user u
    join membership m on m.user_id = u.id and m.is_active
   where u.id = p_user and u.is_active and not u.is_service and u.email_notifications
     and m.org_id = case p_kind
       when 'follow_up' then (select t.org_id from follow_up_task t where t.id = p_ref)
       when 'requisition_approval' then (select s.org_id from requisition_approval s where s.id = p_ref)
       when 'offer_approval' then (select o.org_id from offer o where o.id = p_ref)
       when 'feedback_owed' then (select p.org_id from interview_participant p where p.id = p_ref)
     end;
  if v_org is null then
    return false;
  end if;
  insert into team_notice (org_id, kind, ref_id, user_id) values (v_org, p_kind, p_ref, p_user)
  on conflict do nothing;
  if not found then
    return false;
  end if;
  insert into system_email (org_id, purpose, to_address, subject, body_text, send_before)
  values (v_org, 'team_notice', v_email, p_subject, p_body, now() + interval '1 day')
  returning id into v_mail;
  update team_notice set email_id = v_mail
   where kind = p_kind and ref_id = p_ref and user_id = p_user;
  return true;
end;
$$;

revoke all on function set_email_notifications(boolean) from public;
revoke all on function team_notices_due(integer) from public;
revoke all on function team_notice_queue(text, uuid, uuid, text, text) from public;
grant execute on function set_email_notifications(boolean) to ats_app;
grant execute on function team_notices_due(integer) to ats_app;
grant execute on function team_notice_queue(text, uuid, uuid, text, text) to ats_app;
