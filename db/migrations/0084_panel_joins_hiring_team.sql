-- Being asked to interview someone is part of seeing them.
--
-- Interviewers and hiring managers see a job, and the people who applied to it,
-- only through the job's hiring team (can_view_job). Nothing put a panel member
-- on that team, so someone booked to interview for a job they were not already on
-- had an invitation and no way to open the interview, the candidate or the
-- scorecard in the app. Approvers join the team when a job is sent to them (0052);
-- panel members now join it the same way, as interviewers, when they are booked.
-- Someone already on the team in any role keeps the role they have.

create or replace function interview_panel_joins_team()
returns trigger
language plpgsql security definer
set search_path = public, pg_temp
as $$
begin
  if new.role = 'organizer' then
    return new;
  end if;
  insert into job_team_member (org_id, job_id, user_id, role)
  select a.org_id, a.job_id, new.user_id, 'interviewer'
    from interview i
    join application a on a.id = i.application_id
   where i.id = new.interview_id
     and not exists (select 1 from job_team_member t
                      where t.job_id = a.job_id and t.user_id = new.user_id)
  on conflict (job_id, user_id, role) do nothing;
  return new;
end;
$$;

revoke all on function interview_panel_joins_team() from public;

create trigger interview_panel_joins_team
  after insert on interview_participant
  for each row execute function interview_panel_joins_team();

-- Panels booked before this, so their interviewers can hand in what they owe.
insert into job_team_member (org_id, job_id, user_id, role)
select distinct a.org_id, a.job_id, p.user_id, 'interviewer'::job_team_role
  from interview_participant p
  join interview i on i.id = p.interview_id
  join application a on a.id = i.application_id
 where p.role <> 'organizer'
   and not exists (select 1 from job_team_member t
                    where t.job_id = a.job_id and t.user_id = p.user_id)
on conflict (job_id, user_id, role) do nothing;
