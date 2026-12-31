-- 0140_interview_lifecycle.sql
-- An interview's status was declared in 0005 and then never fully written.
--
-- Nothing in the application ever set 'completed' or 'no_show': the only
-- status anything wrote was 'cancelled'. The other states were read in a dozen
-- places as filters, so every reader that needed "did this interview happen?"
-- guessed from the clock instead, and each guessed separately:
--
--   0115  can_submit_interview_feedback: status='completed' or start <= now()
--   0042, 0066, 0072, 0076  coalesce(scheduled_end, scheduled_start + 1 hour)
--   web/src/components/Interviews.tsx  "past its time but never marked
--                                       completed: it happened, so say so"
--
-- Three answers to one question, which agree today by luck rather than by
-- construction. This migration gives the question one answer:
--
--   * interview_ends_at()    when an interview finished, in one place
--   * interview_counts()     whether it is one that took place at all
--   * interview_has_started()  whether feedback on it is owed yet
--   * a trigger that refuses an impossible move between states
--   * complete_due_interviews(), run by the worker, so the stored status
--     becomes true instead of being inferred by each reader
--
-- Authorization deliberately does NOT depend on the sweep having run: the
-- helpers still answer from the clock, so an outage of the worker cannot stop
-- an interviewer submitting feedback. The sweep exists so that reporting, the
-- interview list and anything reading the column see the truth.

-- ---------------------------------------------------------------------------
-- The three questions, each answered once
-- ---------------------------------------------------------------------------

-- When an interview finished. An interview with no end time is assumed to last
-- an hour, which is what 0042, 0066, 0072 and 0076 each assumed separately.
-- Stable rather than immutable: adding an interval to a timestamptz depends on
-- the session's time zone, so Postgres will not accept it as immutable.
create function interview_ends_at(p_start timestamptz, p_end timestamptz) returns timestamptz
language sql stable set search_path = public, pg_temp as $$
  select coalesce(p_end, p_start + interval '1 hour');
$$;

-- Whether an interview is one that took place, or is still going to. Cancelled
-- and no-show interviews count for nothing: no feedback, no load, no debrief.
--
-- These two are plpgsql rather than sql because can_submit_interview_feedback
-- reaches them from the scorecard policy, which calls it for every row it
-- filters. A sql function given its own search_path can be neither inlined nor
-- keep its plan, so it is parsed again per row; see db/test/test_policy_helpers.
create function interview_counts(p_status interview_status) returns boolean
language plpgsql immutable set search_path = public, pg_temp as $$
begin
  return p_status not in ('cancelled', 'no_show');
end $$;

-- Whether it has begun, so feedback on it can be owed. 'completed' is enough
-- on its own; before the sweep runs, a start time in the past is too.
create function interview_has_started(p_status interview_status, p_start timestamptz)
returns boolean
language plpgsql stable set search_path = public, pg_temp as $$
begin
  return p_status = 'completed'
      or (p_status in ('scheduled', 'rescheduled') and p_start is not null and p_start <= now());
end $$;

do $$ declare f text; begin
  foreach f in array array[
    'interview_ends_at(timestamptz, timestamptz)',
    'interview_counts(interview_status)',
    'interview_has_started(interview_status, timestamptz)'
  ] loop
    execute format('revoke all on function %s from public', f);
    execute format('grant execute on function %s to ats_app', f);
  end loop;
end $$;

-- ---------------------------------------------------------------------------
-- Which moves are allowed
-- ---------------------------------------------------------------------------

-- The application's own status has had a transition guard since 0024. The
-- interview's had none, so any write could put it in any state. These are the
-- moves the product actually makes; anything else is a mistake worth refusing
-- rather than storing.
--
--   unscheduled  -> scheduled, cancelled
--   scheduled    -> rescheduled, completed, no_show, cancelled
--   rescheduled  -> scheduled, rescheduled, completed, no_show, cancelled
--   completed    <-> no_show            (correcting what was recorded)
--   cancelled    -> nothing             (a cancelled interview is over)
--
-- An update that leaves the status alone is always allowed, so ordinary edits
-- (a new time, a video link) never meet this rule.
create function validate_interview_transition() returns trigger
language plpgsql set search_path = public, pg_temp as $$
declare v_allowed interview_status[];
begin
  if new.status = old.status then
    return new;
  end if;
  v_allowed := case old.status
    when 'unscheduled' then array['scheduled', 'cancelled']::interview_status[]
    when 'scheduled'   then array['rescheduled', 'completed', 'no_show', 'cancelled']::interview_status[]
    when 'rescheduled' then array['scheduled', 'completed', 'no_show', 'cancelled']::interview_status[]
    when 'completed'   then array['no_show']::interview_status[]
    when 'no_show'     then array['completed']::interview_status[]
    when 'cancelled'   then array[]::interview_status[]
  end;
  if not (new.status = any(v_allowed)) then
    raise exception 'interview_transition: An interview cannot go from % to %',
      old.status, new.status using errcode = 'restrict_violation';
  end if;
  return new;
end $$;

create trigger interview_transition before update on interview
  for each row execute function validate_interview_transition();

-- ---------------------------------------------------------------------------
-- Making the column true
-- ---------------------------------------------------------------------------

-- An interview whose window has passed, and which nobody cancelled or marked
-- as missed, took place. The worker calls this; until it does, readers get the
-- same answer from the helpers above, so nothing waits on it.
create function complete_due_interviews(p_limit integer default 500) returns integer
language plpgsql security definer set search_path = public, pg_temp as $$
declare v_done integer;
begin
  with due as (
    select i.id from interview i
     where i.status in ('scheduled', 'rescheduled')
       and i.scheduled_start is not null
       and interview_ends_at(i.scheduled_start, i.scheduled_end) <= now()
     order by i.scheduled_start
     limit greatest(1, least(p_limit, 5000))
  )
  update interview set status = 'completed', updated_at = now()
   where id in (select id from due);
  get diagnostics v_done = row_count;
  return v_done;
end $$;
revoke all on function complete_due_interviews(integer) from public;
grant execute on function complete_due_interviews(integer) to ats_app;

-- Everything already past, in one pass, so the column is true from today
-- rather than only for interviews held after this migration.
select complete_due_interviews(1000000);

-- ---------------------------------------------------------------------------
-- The reader that guessed
-- ---------------------------------------------------------------------------

-- Same rule as 0115, written once instead of spelled out inline.
create or replace function can_submit_interview_feedback(p_interview uuid) returns boolean
language plpgsql stable security definer set search_path = public, pg_temp as $$
begin
  return exists (
    select 1 from interview i
    join interview_participant p on p.interview_id = i.id
    join membership m on m.org_id = i.org_id and m.user_id = p.user_id
    where i.id = p_interview and i.org_id = current_org_id()
      and p.user_id = current_user_id() and m.is_active
      and p.role in ('interviewer', 'shadow')
      and interview_counts(i.status)
      and interview_has_started(i.status, i.scheduled_start)
  );
end $$;
