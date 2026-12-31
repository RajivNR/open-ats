-- 0046_self_scheduling.sql
-- Candidates choose their own interview time from a link.
--
-- A scheduling request is a link attached to an interview that has no time yet.
-- The times it offers are either picked by the recruiter, or worked out from the
-- weekly hours interviewers set for themselves, less what they are already busy
-- with. Booking gives the interview its time, and from there it is an ordinary
-- interview: the same invitations, rescheduling and cancellation.
--
-- Nobody signs in to book. The link carries the authority of the member who
-- issued it, and stops working when that member can no longer manage the job,
-- in the same way a session stops working when someone is removed.

-- ---------------------------------------------------------------------------
-- Interviewer working hours
-- ---------------------------------------------------------------------------

create table interviewer_availability (
  id          uuid primary key default uuid_generate_v7(),
  org_id      uuid not null references organization(id) on delete cascade,
  user_id     uuid not null references app_user(id) on delete cascade,
  -- ISO weekday: Monday is 1.
  weekday     smallint not null check (weekday between 1 and 7),
  -- Wall-clock time in `timezone`, so 09:00 stays 09:00 across daylight saving.
  start_time  time not null,
  end_time    time not null,
  timezone    text not null check (length(timezone) between 1 and 100),
  created_at  timestamptz not null default now(),
  constraint interviewer_availability_window check (end_time > start_time)
);
create index on interviewer_availability (org_id, user_id);

alter table interviewer_availability enable row level security;
alter table interviewer_availability force row level security;
create policy tenant_isolation on interviewer_availability
  using (org_id = current_org_id()) with check (org_id = current_org_id());
-- Colleagues can see when each other works, which is what scheduling needs; a
-- visitor with only an organization in context sees nothing.
create policy availability_read on interviewer_availability as restrictive for select using (
  exists (select 1 from membership m where m.org_id = current_org_id()
           and m.user_id = current_user_id() and m.is_active)
);
create policy availability_insert on interviewer_availability as restrictive for insert with check (
  user_id = current_user_id() or is_org_admin()
);
create policy availability_delete on interviewer_availability as restrictive for delete using (
  user_id = current_user_id() or is_org_admin()
);
grant select, insert, delete on interviewer_availability to ats_app;

-- ---------------------------------------------------------------------------
-- Scheduling requests
-- ---------------------------------------------------------------------------

create type scheduling_mode as enum ('offered_times', 'availability');
create type scheduling_status as enum ('open', 'cancelled');

create table scheduling_request (
  id                 uuid primary key default uuid_generate_v7(),
  org_id             uuid not null references organization(id) on delete cascade,
  interview_id       uuid not null unique references interview(id) on delete cascade,
  mode               scheduling_mode not null,
  -- SHA-256 of the link token. The token itself is shown once and emailed;
  -- a database dump yields no link anyone can book with.
  token_hash         text not null unique,
  duration_minutes   integer not null check (duration_minutes between 15 and 480),
  -- Availability mode offers times inside this window.
  window_start       timestamptz,
  window_end         timestamptz,
  -- Nothing sooner than this can be booked, moved or cancelled from the link.
  min_notice_minutes integer not null default 240 check (min_notice_minutes between 0 and 20160),
  -- Clear time kept either side of an interviewer's other interviews.
  buffer_minutes     integer not null default 0 check (buffer_minutes between 0 and 120),
  -- Where the recruiter reads times; the candidate's page uses their own zone.
  timezone           text not null check (length(timezone) between 1 and 100),
  status             scheduling_status not null default 'open',
  expires_at         timestamptz not null,
  booked_at          timestamptz,
  candidate_changes  integer not null default 0 check (candidate_changes >= 0),
  -- Whose authority the link acts with. Issuing a new link moves it.
  created_by         uuid references app_user(id) on delete set null,
  created_at         timestamptz not null default now(),
  updated_at         timestamptz not null default now(),
  constraint scheduling_request_window check (
    mode <> 'availability' or (window_start is not null and window_end > window_start)
  )
);

create table scheduling_offered_time (
  id          uuid primary key default uuid_generate_v7(),
  org_id      uuid not null references organization(id) on delete cascade,
  request_id  uuid not null references scheduling_request(id) on delete cascade,
  starts_at   timestamptz not null,
  ends_at     timestamptz not null,
  unique (request_id, starts_at),
  constraint scheduling_offered_time_window check (ends_at > starts_at)
);

create trigger scheduling_request_updated_at before update on scheduling_request
  for each row execute function set_updated_at();

alter table scheduling_request enable row level security;
alter table scheduling_request force row level security;
create policy tenant_isolation on scheduling_request
  using (org_id = current_org_id()) with check (org_id = current_org_id());
create policy scheduling_request_read on scheduling_request as restrictive for select using (
  exists (select 1 from interview i join application a on a.id = i.application_id
           where i.id = interview_id and can_view_job(a.job_id))
);
create policy scheduling_request_insert on scheduling_request as restrictive for insert with check (
  created_by = current_user_id()
  and exists (select 1 from interview i join application a on a.id = i.application_id
               where i.id = interview_id and can_manage_job(a.job_id))
);
create policy scheduling_request_update on scheduling_request as restrictive for update using (
  exists (select 1 from interview i join application a on a.id = i.application_id
           where i.id = interview_id and can_manage_job(a.job_id))
) with check (
  exists (select 1 from interview i join application a on a.id = i.application_id
           where i.id = interview_id and can_manage_job(a.job_id))
);
grant select, insert, update on scheduling_request to ats_app;

alter table scheduling_offered_time enable row level security;
alter table scheduling_offered_time force row level security;
create policy tenant_isolation on scheduling_offered_time
  using (org_id = current_org_id()) with check (org_id = current_org_id());
create policy offered_time_read on scheduling_offered_time as restrictive for select using (
  exists (select 1 from scheduling_request r join interview i on i.id = r.interview_id
            join application a on a.id = i.application_id
           where r.id = request_id and can_view_job(a.job_id))
);
create policy offered_time_insert on scheduling_offered_time as restrictive for insert with check (
  exists (select 1 from scheduling_request r join interview i on i.id = r.interview_id
            join application a on a.id = i.application_id
           where r.id = request_id and can_manage_job(a.job_id))
);
grant select, insert on scheduling_offered_time to ats_app;

-- A candidate who cancels, or cannot make any offered time, leaves a follow-up
-- for the member whose link it was. A task raised this way is always the
-- member's own, never a rule's, and only on an application they can see.
create policy task_raise_own on follow_up_task as restrictive for insert with check (
  rule_id is null
  and assignee_id = current_user_id()
  and exists (select 1 from application a where a.id = application_id and can_view_job(a.job_id))
);
grant insert on follow_up_task to ats_app;

-- ---------------------------------------------------------------------------
-- The link, before anyone is known
-- ---------------------------------------------------------------------------

-- Resolving a link is what decides the organization and the acting member, so
-- it runs without tenant context, like resolving a session. It answers with
-- identifiers only; everything shown to the candidate is read afterwards under
-- ordinary row-level security as that member.
create function scheduling_link(p_token_hash text)
returns table (request_id uuid, org_id uuid, acting_user_id uuid)
language sql stable security definer set search_path = public, pg_temp as $$
  select r.id, r.org_id, r.created_by
    from scheduling_request r
   where r.token_hash = p_token_hash;
$$;
revoke all on function scheduling_link(text) from public;
grant execute on function scheduling_link(text) to ats_app;

-- ---------------------------------------------------------------------------
-- Busy time, without the details
-- ---------------------------------------------------------------------------

-- When each person is already interviewing, across every job in the
-- organization, including jobs the caller cannot see. Only the times leave:
-- not the candidate, the job or the interview. Anyone on the panel counts,
-- shadows included, since they are just as unavailable.
create function member_busy_intervals(
  p_users uuid[], p_from timestamptz, p_to timestamptz, p_ignore_interview uuid default null
) returns table (user_id uuid, busy_start timestamptz, busy_end timestamptz)
language sql stable security definer set search_path = public, pg_temp as $$
  select p.user_id, i.scheduled_start,
         coalesce(i.scheduled_end, i.scheduled_start + interval '30 minutes')
    from interview i
    join interview_participant p on p.interview_id = i.id
   where i.org_id = current_org_id()
     and exists (select 1 from membership m where m.org_id = current_org_id()
                  and m.user_id = current_user_id() and m.is_active)
     and p.user_id = any(p_users)
     and i.status in ('scheduled', 'rescheduled')
     and i.scheduled_start < p_to
     and coalesce(i.scheduled_end, i.scheduled_start + interval '30 minutes') > p_from
     and (p_ignore_interview is null or i.id <> p_ignore_interview)
   order by p.user_id, i.scheduled_start;
$$;
revoke all on function member_busy_intervals(uuid[], timestamptz, timestamptz, uuid) from public;
grant execute on function member_busy_intervals(uuid[], timestamptz, timestamptz, uuid) to ats_app;

-- ---------------------------------------------------------------------------
-- Erasure
-- ---------------------------------------------------------------------------

-- An erased candidate's links stop working.
create function forget_scheduling_links() returns trigger
language plpgsql security definer set search_path = public, pg_temp as $$
begin
  if new.redacted_at is not null and old.redacted_at is null then
    update scheduling_request r
       set status = 'cancelled'
      from interview i, application a
     where r.interview_id = i.id and i.application_id = a.id and a.candidate_id = new.id;
  end if;
  return new;
end $$;
revoke all on function forget_scheduling_links() from public;

create trigger candidate_forget_scheduling_links after update of redacted_at on candidate
  for each row execute function forget_scheduling_links();
