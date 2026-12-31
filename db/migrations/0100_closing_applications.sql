-- When an application closes, its interviews close with it.
--
-- Rejecting someone, or a candidate withdrawing in the portal, left their
-- booked interviews scheduled: the candidate kept an invitation to an
-- interview for a job they had been turned down for, and the panel kept it in
-- their calendars. Now an application that is rejected or withdrawn, by any
-- route, cancels its interviews still to come and stops any scheduling link
-- still waiting for a time. Connected calendars follow through their existing
-- trigger; the emailed invitations are cancelled by the worker, which acts as
-- whoever the application's work falls to.
--
-- And a candidate who withdraws in the portal leaves the recruiter a
-- follow-up, as a message or an upload there already does; until now nobody
-- was told.

create function application_closed_cancels_interviews() returns trigger
language plpgsql security definer set search_path = public, pg_temp as $$
begin
  update interview
     set status = 'cancelled',
         cancelled_reason = case new.status
           when 'withdrawn' then 'The candidate withdrew their application.'
           else 'The application was closed.' end,
         updated_at = now()
   where application_id = new.id
     and status in ('unscheduled', 'scheduled', 'rescheduled')
     and (scheduled_start is null or scheduled_start > now());
  update scheduling_request r set status = 'cancelled', updated_at = now()
    from interview i
   where i.id = r.interview_id and i.application_id = new.id
     and i.status = 'cancelled' and r.status = 'open';
  return null;
end $$;

create trigger application_closed_cancels_interviews
  after update of status on application
  for each row
  when (new.status in ('rejected', 'withdrawn') and old.status in ('active', 'on_hold'))
  execute function application_closed_cancels_interviews();

-- Cancelled interviews whose emailed invitations still stand, and the member
-- the worker acts as to cancel them: the one the application's work falls to,
-- else an owner or administrator.
create function interview_cancellations_owed(p_limit integer)
returns table (interview_id uuid, org_id uuid, user_id uuid)
language sql stable security definer set search_path = public, pg_temp as $$
  select i.id, i.org_id,
         coalesce(portal_responsible_member(a.job_id),
                  (select m.user_id from membership m
                    where m.org_id = i.org_id and m.is_active and m.role in ('owner', 'admin')
                    order by (m.role = 'owner') desc, m.user_id limit 1))
    from interview i
    join application a on a.id = i.application_id
   where i.status = 'cancelled' and i.send_invites
     and i.updated_at > now() - interval '7 days'
     and exists (
       select 1 from interview_invite v
        where v.interview_id = i.id and v.method = 'request'
          and not exists (select 1 from interview_invite w
                           where w.interview_id = i.id and lower(w.email) = lower(v.email)
                             and w.created_at > v.created_at))
   order by i.updated_at
   limit p_limit;
$$;
revoke all on function interview_cancellations_owed(integer) from public;
grant execute on function interview_cancellations_owed(integer) to ats_app;

-- 0054's withdrawal, now with a follow-up for the recruiter.
create or replace function portal_withdraw(p_session_hash text, p_application uuid, p_reason uuid, p_note text)
returns void language plpgsql security definer set search_path = public, pg_temp as $$
declare s record; v_app application; v_reason reason_code; v_name text; v_job text;
begin
  select * into s from portal_session_for(p_session_hash);
  select * into v_app from application
   where id = p_application and candidate_id = any(s.candidates) for update;
  if not found then
    raise exception 'No such application' using errcode = 'no_data_found';
  end if;
  if v_app.status not in ('active', 'on_hold') then
    raise exception 'This application is already closed' using errcode = 'restrict_violation';
  end if;
  select * into v_reason from reason_code
   where id = p_reason and org_id = s.org_id and category = 'withdrawal' and is_active
     and code <> 'unresponsive';
  if not found then
    raise exception 'Choose a reason' using errcode = 'check_violation';
  end if;
  if v_reason.requires_note and nullif(trim(p_note), '') is null then
    raise exception 'Tell us a little more about that reason' using errcode = 'check_violation';
  end if;
  insert into decision (org_id, application_id, decision_type, reason_code_id, note, actor_kind)
  values (s.org_id, v_app.id, 'withdraw', v_reason.id,
          coalesce(nullif(trim(p_note), ''), 'Withdrawn by the candidate in the portal.'), 'candidate');
  update offer_letter l set status = 'void', voided_at = now(),
         void_reason = 'The candidate withdrew their application'
    from offer o
   where o.id = l.offer_id and o.application_id = v_app.id and l.status in ('draft', 'sent');
  insert into audit_log (org_id, actor_kind, action, entity_type, entity_id, after)
  values (s.org_id, 'candidate', 'portal_withdraw', 'application', v_app.id,
          jsonb_build_object('reason', v_reason.label));
  select nullif(btrim(concat_ws(' ', coalesce(c.preferred_name, c.first_name), c.last_name)), ''),
         j.title
    into v_name, v_job
    from candidate c, job j
   where c.id = v_app.candidate_id and j.id = v_app.job_id;
  perform portal_follow_up(v_app.id, coalesce(v_name, 'A candidate') || ' withdrew from '
    || v_job || ' (' || v_reason.label || ')');
end $$;
