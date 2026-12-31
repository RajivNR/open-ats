-- 0142_published_only_while_open.sql
-- A job and its postings are two state machines, and the rule tying them
-- together lived in one of the several places that can move the first.
--
-- "A closed role must not stay on the careers page" was enforced in the
-- requisition PATCH route (jobs.py) and nowhere else. Every other path that
-- changes a job's status -- the approval chain's withdraw (0052), anything
-- added later, anything run by hand -- left published postings exactly where
-- they were. A withdrawn requisition could keep collecting applications.
--
-- The rule belongs next to the data. The route keeps its explicit Unpublish
-- action, which is a decision rather than a consequence; this is only the
-- consequence, applied however the job got there.
--
-- Deliberately unchanged: a job on hold, or sent back to draft while it was
-- never published, keeps whatever its postings had. Only the three statuses
-- the product already treated as the end of a role unpublish.

create function unpublish_postings_of_closed_job() returns trigger
language plpgsql set search_path = public, pg_temp as $$
begin
  if new.status in ('closed', 'filled', 'cancelled') and old.status is distinct from new.status then
    update job_posting
       set status = 'unpublished', unpublished_at = now(), updated_at = now()
     where job_id = new.id and status = 'published';
  end if;
  return null;
end $$;

-- The name decides when this runs. Postgres fires a table's AFTER triggers in
-- alphabetical order, and `job_search_notify` (0045) recognises a role leaving
-- the careers site by looking for a posting that is still published. Unpublish
-- before it looks and Google is never told the page has gone. `zz_` keeps this
-- last, the way `decision_00_validate` keeps that one first.
create trigger job_zz_unpublishes_postings after update of status on job
  for each row execute function unpublish_postings_of_closed_job();

-- The other direction: nothing may be published for a role that has ended.
-- The publish route already refuses it; this refuses it for every other way in.
create function posting_needs_a_live_job() returns trigger
language plpgsql set search_path = public, pg_temp as $$
declare v_status job_status;
begin
  if new.status <> 'published' then
    return new;
  end if;
  select status into v_status from job where id = new.job_id;
  if v_status in ('closed', 'filled', 'cancelled') then
    raise exception 'posting_closed_job: a % role cannot be published', v_status
      using errcode = 'restrict_violation';
  end if;
  return new;
end $$;

create trigger job_posting_needs_a_live_job before insert or update on job_posting
  for each row execute function posting_needs_a_live_job();

-- Anything already published for a role that has ended, from before this rule.
update job_posting p
   set status = 'unpublished', unpublished_at = now(), updated_at = now()
  from job j
 where j.id = p.job_id and p.status = 'published'
   and j.status in ('closed', 'filled', 'cancelled');
