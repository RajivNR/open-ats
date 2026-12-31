-- Handoffs found by walking every workflow end to end (2026-10-24).
--
-- A job's hiring manager lived in two places that never met: job.hiring_manager_id,
-- which access checks, offer approval chains, the close-out email and the reports
-- read, and a 'hiring_manager' row on the hiring team, which the Hiring team panel
-- writes. Nothing in the app set the column, so for a job made in the app the
-- "Hiring manager" step of an offer approval chain was silently skipped. The team
-- row is now the source and the column follows it; a job that arrives with the
-- column set (a template, a copy, an import) gets its team row.
--
-- A candidate who signs or declines an offer is told the hiring team knows; until
-- now nobody was told. Whoever drafted the offer and the job's hiring manager now
-- are, once, by email.
--
-- And feedback is no longer chased for an application that has closed, which the
-- Overview and the late-feedback escalation already respected.

-- ---------------------------------------------------------------------------
-- One hiring manager, kept in step
-- ---------------------------------------------------------------------------

-- The earliest hiring manager on the team is the job's hiring manager.
create function job_hiring_manager_follows_team() returns trigger
language plpgsql security definer set search_path = public, pg_temp as $$
declare
  v_job uuid;
  v_who uuid;
begin
  if (tg_op <> 'DELETE' and new.role = 'hiring_manager')
     or (tg_op <> 'INSERT' and old.role = 'hiring_manager') then
    v_job := case when tg_op = 'DELETE' then old.job_id else new.job_id end;
    select t.user_id into v_who from job_team_member t
     where t.job_id = v_job and t.role = 'hiring_manager'
     order by t.created_at, t.id limit 1;
    update job set hiring_manager_id = v_who
     where id = v_job and hiring_manager_id is distinct from v_who;
  end if;
  return null;
end $$;

create trigger job_hiring_manager_follows_team
  after insert or delete or update of role, user_id on job_team_member
  for each row execute function job_hiring_manager_follows_team();

-- A hiring manager set on the job itself joins its team.
create function job_hiring_manager_on_team() returns trigger
language plpgsql security definer set search_path = public, pg_temp as $$
begin
  if new.hiring_manager_id is not null
     and (tg_op = 'INSERT' or new.hiring_manager_id is distinct from old.hiring_manager_id) then
    insert into job_team_member (org_id, job_id, user_id, role)
    values (new.org_id, new.id, new.hiring_manager_id, 'hiring_manager')
    on conflict (job_id, user_id, role) do nothing;
  end if;
  return null;
end $$;

create trigger job_hiring_manager_on_team
  after insert or update of hiring_manager_id on job
  for each row execute function job_hiring_manager_on_team();

-- Bring existing jobs into step: a column without a team row gains the row, and
-- the column then follows the team.
insert into job_team_member (org_id, job_id, user_id, role)
select j.org_id, j.id, j.hiring_manager_id, 'hiring_manager'
  from job j
 where j.hiring_manager_id is not null
on conflict (job_id, user_id, role) do nothing;

update job j set hiring_manager_id = t.user_id
  from (select distinct on (job_id) job_id, user_id from job_team_member
         where role = 'hiring_manager' order by job_id, created_at, id) t
 where t.job_id = j.id and j.hiring_manager_id is distinct from t.user_id;

-- ---------------------------------------------------------------------------
-- Team notices: offers answered, and no feedback chased once an application closes
-- ---------------------------------------------------------------------------

alter table team_notice drop constraint team_notice_kind_check;
alter table team_notice add constraint team_notice_kind_check
  check (kind in ('follow_up', 'requisition_approval', 'offer_approval', 'feedback_owed', 'mention',
                  'requisition_decided', 'offer_approved', 'data_request', 'offer_step',
                  'offer_step_reminder', 'offer_answered'));

create or replace view team_notices_owed as
    select 'follow_up'::text as kind, t.id as ref_id, t.org_id, t.assignee_id as user_id,
           t.title as about, a.candidate_id, a.job_id, t.due_at
      from follow_up_task t
      join application a on a.id = t.application_id
     where t.completed_at is null and t.created_at > now() - interval '2 days'
    union all
    select 'requisition_approval', s.id, s.org_id, s.approver_id, null, null, r.job_id, null
      from requisition_approval s
      join requisition_approval_round r on r.id = s.round_id and r.outcome = 'pending'
     where s.status = 'pending'
       and s.position = (select min(x.position) from requisition_approval x
                          where x.round_id = r.id and x.status = 'pending')
    union all
    -- An offer with no approval chain: every owner and administrator but its author.
    select 'offer_approval', o.id, o.org_id, m.user_id, null, a.candidate_id, a.job_id, null
      from offer o
      join application a on a.id = o.application_id
      join membership m on m.org_id = o.org_id and m.is_active and m.role in ('owner', 'admin')
     where o.status = 'pending_approval' and m.user_id is distinct from o.created_by
       and not exists (select 1 from offer_approval_step s
                        where s.offer_id = o.id and s.status = 'pending')
    union all
    -- Only while the application is still open: nobody needs a scorecard for
    -- someone already turned down, hired or withdrawn (0099).
    select 'feedback_owed', p.id, p.org_id, p.user_id, i.title, a.candidate_id, a.job_id, null
      from interview_participant p
      join interview i on i.id = p.interview_id
      join application a on a.id = i.application_id
     where p.role = 'interviewer'
       and i.status in ('scheduled', 'rescheduled', 'completed')
       and a.status in ('active', 'on_hold')
       and coalesce(i.scheduled_end, i.scheduled_start + interval '1 hour')
           between now() - interval '3 days' and now() - interval '1 hour'
       and not exists (select 1 from scorecard sc
                        where sc.interview_id = i.id and sc.submitted_by = p.user_id
                          and sc.submitted_at is not null)
    union all
    select 'mention', nm.note_id, nm.org_id, nm.user_id,
           coalesce(nullif(au.full_name, ''), 'A colleague'), n.candidate_id, null, null
      from note_mention nm
      join note n on n.id = nm.note_id
      left join app_user au on au.id = n.author_id
     where nm.created_at > now() - interval '2 days' and n.candidate_id is not null
    union all
    select 'requisition_decided', r.id, r.org_id, r.submitted_by, r.outcome::text, null, r.job_id, null
      from requisition_approval_round r
     where r.outcome in ('approved', 'rejected') and r.submitted_by is not null
       and r.decided_at > now() - interval '2 days'
    union all
    select 'offer_approved', o.id, o.org_id, o.created_by, null, a.candidate_id, a.job_id, null
      from offer o
      join application a on a.id = o.application_id
     where o.status = 'approved' and o.created_by is not null
       and o.approved_by is distinct from o.created_by
       and o.updated_at > now() - interval '2 days'
    union all
    select 'data_request', r.id, r.org_id, m.user_id, r.kind::text, r.candidate_id, null, r.due_at
      from dsr_request r
      join membership m on m.org_id = r.org_id and m.is_active and m.role in ('owner', 'admin')
     where r.status = 'received' and r.created_at > now() - interval '2 days'
    union all
    -- The approver whose turn it is in an offer's chain (0095).
    select 'offer_step', s.id, s.org_id, s.approver_id, s.label, a.candidate_id, a.job_id, null
      from offer_approval_step s
      join offer o on o.id = s.offer_id and o.status = 'pending_approval'
      join application a on a.id = o.application_id
     where s.status = 'pending' and s.turn_started_at is not null
       and s.position = (select min(x.position) from offer_approval_step x
                          where x.offer_id = s.offer_id and x.round = s.round
                            and x.status = 'pending')
    union all
    -- And once more, a day later, if it still waits on them.
    select 'offer_step_reminder', s.id, s.org_id, s.approver_id, s.label, a.candidate_id,
           a.job_id, null
      from offer_approval_step s
      join offer o on o.id = s.offer_id and o.status = 'pending_approval'
      join application a on a.id = o.application_id
     where s.status = 'pending' and s.turn_started_at < now() - interval '1 day'
       and s.position = (select min(x.position) from offer_approval_step x
                          where x.offer_id = s.offer_id and x.round = s.round
                            and x.status = 'pending')
    union all
    -- The candidate answered an offer themselves, by signing or declining the
    -- letter (an event with no member behind it): whoever drafted the offer and
    -- the job's hiring manager (0099). An answer recorded by a member is theirs
    -- to pass on.
    select 'offer_answered', e.id, e.org_id, w.user_id, e.kind, a.candidate_id, a.job_id, null
      from offer_event e
      join offer o on o.id = e.offer_id
      join application a on a.id = o.application_id
      join job j on j.id = a.job_id
      cross join lateral (select o.created_by union select j.hiring_manager_id) w(user_id)
     where e.kind in ('accepted', 'declined') and e.actor_id is null
       and e.at > now() - interval '2 days' and w.user_id is not null;

create or replace function team_notice_queue(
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
  select m.org_id, u.email into v_org, v_email
    from app_user u
    join membership m on m.user_id = u.id and m.is_active
   where u.id = p_user and u.is_active and not u.is_service and u.email_notifications
     and m.org_id = case p_kind
       when 'follow_up' then (select t.org_id from follow_up_task t where t.id = p_ref)
       when 'requisition_approval' then (select s.org_id from requisition_approval s where s.id = p_ref)
       when 'offer_approval' then (select o.org_id from offer o where o.id = p_ref)
       when 'feedback_owed' then (select p.org_id from interview_participant p where p.id = p_ref)
       when 'requisition_decided' then (select r.org_id from requisition_approval_round r where r.id = p_ref)
       when 'offer_approved' then (select o.org_id from offer o where o.id = p_ref)
       when 'data_request' then (select r.org_id from dsr_request r where r.id = p_ref)
       when 'mention' then (select nm.org_id from note_mention nm
                             where nm.note_id = p_ref and nm.user_id = p_user)
       when 'offer_step' then (select s.org_id from offer_approval_step s where s.id = p_ref)
       when 'offer_step_reminder' then (select s.org_id from offer_approval_step s where s.id = p_ref)
       when 'offer_answered' then (select e.org_id from offer_event e where e.id = p_ref)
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
