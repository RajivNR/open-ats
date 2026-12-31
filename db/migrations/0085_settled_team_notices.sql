-- A team notice is about something waiting on someone: an offer to approve, a
-- requisition whose turn it is, feedback owed, a follow-up. Its email waits in
-- the outbox while mail cannot leave (no email set up yet, or the worker not
-- running), and until now it went out once mail could, even if the offer had
-- been approved or the follow-up done in the meantime. The rules for what is
-- owed now live in one view, the worker's list of notices to write reads it, and
-- a queued notice whose reason has gone is expired just before mail is sent.
--
-- Three notices close loops that were open: whoever submitted a job is told when
-- it is approved or sent back, whoever drafted an offer when it is approved, and
-- owners and administrators when a candidate asks for a copy of their data or for
-- it to be deleted, which the law gives a month to answer.

alter table team_notice drop constraint team_notice_kind_check;
alter table team_notice add constraint team_notice_kind_check
  check (kind in ('follow_up', 'requisition_approval', 'offer_approval', 'feedback_owed', 'mention',
                  'requisition_decided', 'offer_approved', 'data_request'));

create view team_notices_owed as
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
    union all
    -- Someone mentioned in a note about a candidate, by the note's author.
    select 'mention', nm.note_id, nm.org_id, nm.user_id,
           coalesce(nullif(au.full_name, ''), 'A colleague'), n.candidate_id, null, null
      from note_mention nm
      join note n on n.id = nm.note_id
      left join app_user au on au.id = n.author_id
     where nm.created_at > now() - interval '2 days' and n.candidate_id is not null
    union all
    -- A job's submitter, once its approvers have decided.
    select 'requisition_decided', r.id, r.org_id, r.submitted_by, r.outcome::text, null, r.job_id, null
      from requisition_approval_round r
     where r.outcome in ('approved', 'rejected') and r.submitted_by is not null
       and r.decided_at > now() - interval '2 days'
    union all
    -- An offer's author, once someone else has approved it.
    select 'offer_approved', o.id, o.org_id, o.created_by, null, a.candidate_id, a.job_id, null
      from offer o
      join application a on a.id = o.application_id
     where o.status = 'approved' and o.created_by is not null
       and o.approved_by is distinct from o.created_by
       and o.updated_at > now() - interval '2 days'
    union all
    -- A data request still to be picked up: every owner and administrator.
    select 'data_request', r.id, r.org_id, m.user_id, r.kind::text, r.candidate_id, null, r.due_at
      from dsr_request r
      join membership m on m.org_id = r.org_id and m.is_active and m.role in ('owner', 'admin')
     where r.status = 'received' and r.created_at > now() - interval '2 days';

revoke all on team_notices_owed from public;

create or replace function team_notices_due(p_limit integer)
returns table(
  kind text, ref_id uuid, org_id uuid, user_id uuid, to_address text, first_name text,
  org_name text, about text, candidate_id uuid, candidate_name text, job_id uuid,
  job_title text, due_at timestamptz
)
language sql stable security definer
set search_path = public, pg_temp
as $$
  with notices as (select * from team_notices_owed)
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

create function expire_settled_team_notices()
returns integer
language plpgsql security definer
set search_path = public, pg_temp
as $$
declare
  v_count integer;
begin
  update system_email e set status = 'expired', body_text = null
    from team_notice tn
   where tn.email_id = e.id and e.status = 'queued'
     and not exists (select 1 from team_notices_owed w
                      where w.kind = tn.kind and w.ref_id = tn.ref_id and w.user_id = tn.user_id);
  get diagnostics v_count = row_count;
  return v_count;
end;
$$;

revoke all on function expire_settled_team_notices() from public;
grant execute on function expire_settled_team_notices() to ats_app;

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
       when 'requisition_decided' then (select r.org_id from requisition_approval_round r where r.id = p_ref)
       when 'offer_approved' then (select o.org_id from offer o where o.id = p_ref)
       when 'data_request' then (select r.org_id from dsr_request r where r.id = p_ref)
       when 'mention' then (select nm.org_id from note_mention nm
                             where nm.note_id = p_ref and nm.user_id = p_user)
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
