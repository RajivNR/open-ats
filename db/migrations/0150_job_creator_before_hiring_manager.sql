-- 0150_job_creator_before_hiring_manager.sql
-- A job's own creator comes before its hiring manager for the work its
-- candidates send in.
--
-- A candidate's message, a withdrawal and a referral each leave a follow-up on
-- the job's "responsible member" (0062, 0086, 0100): the first recruiter on
-- the hiring team, then the hiring manager, then whoever created the job. A
-- recruiter who creates a job is not on its team by being its creator, so the
-- workflow walk of 7 November had all three land with the hiring manager for
-- a job the recruiter had created and was running.
--
-- Everything else that looks for "the job's recruiter" -- who an unanswered
-- reply waits on (0097), automation follow-ups (0131), the applicant digest
-- (0114) -- already falls back to the creator before anyone else; this was
-- the one place that did not.
--
-- The creator is not put on the team instead. A team seat is an access grant
-- of its own, and it would outlive a demotion: an administrator who created
-- jobs and was later made a limited member would keep seeing those jobs'
-- candidates. Being the creator grants nothing beyond what the account role
-- already does, which is the property this keeps.

create or replace function portal_responsible_member(p_job uuid) returns uuid
language sql stable security definer set search_path = public, pg_temp as $$
  select u from unnest(array[
      (select t.user_id from job_team_member t
        where t.job_id = p_job and t.role = 'recruiter' order by t.created_at, t.user_id limit 1),
      (select j.created_by from job j where j.id = p_job),
      (select j.hiring_manager_id from job j where j.id = p_job)
    ]) as u
   where u is not null
     and exists (select 1 from membership m
                  join job j on j.id = p_job
                 where m.user_id = u and m.org_id = j.org_id and m.is_active)
   limit 1;
$$;
