-- 0114_new_applicant_digest.sql
-- A morning email to a job's hiring team listing who applied the day before.
--
-- Nobody on the hiring team was told when someone applied. New applicants
-- showed on the Overview and in the Monday summary for those who asked for
-- it, so a recruiter who did not open the workspace found out days later. Now
-- each person on an open job's hiring team gets one email per job each
-- morning that had new applicants: from 08:00 in their own time zone (else
-- the organization's), covering everyone who applied in the 24 hours before.
--
-- The hiring team here is the job's recruiters, coordinators and hiring
-- managers, and the person who created the job while it has no recruiter.
-- Interviewers, approvers and observers are not told: they are brought in for
-- one part of the work. Nobody is told about an application they added
-- themselves, or about prospects, who have not applied.
--
-- The worker writes each email as its reader, so it only ever lists what they
-- can see. Each person can turn the digest off under Account, Security, apart
-- from the other emails.

alter table app_user add column applicant_digest boolean not null default true;

-- How far each person's digest for each job has got.
create table applicant_digest (
  org_id         uuid not null references organization(id) on delete cascade,
  job_id         uuid not null references job(id) on delete cascade,
  user_id        uuid not null references app_user(id) on delete cascade,
  covered_until  timestamptz not null,
  primary key (job_id, user_id)
);
-- The worker asks every minute whether anyone applied to each job in a window.
create index application_job_applied on application (job_id, applied_at) where not is_prospect;

alter table applicant_digest enable row level security;
alter table applicant_digest force row level security;
create policy tenant_isolation on applicant_digest
  using (org_id = current_org_id()) with check (org_id = current_org_id());

-- A person's own switch, and only their own.
create function set_applicant_digest(p_on boolean) returns boolean
language plpgsql security definer
set search_path = public, pg_temp
as $$
begin
  if current_user_id() is null then
    raise exception 'Sign in first' using errcode = 'insufficient_privilege';
  end if;
  update app_user set applicant_digest = p_on where id = current_user_id();
  return p_on;
end;
$$;

-- Whose digest for which job is due, and the window it covers: from where the
-- last one stopped (at most a week back, a day for the first) up to 08:00
-- today in their time zone. Only windows someone applied in are returned.
create function applicant_digests_due(p_limit integer)
returns table (
  org_id uuid, job_id uuid, user_id uuid, full_name text,
  since timestamptz, until timestamptz
)
language sql stable security definer
set search_path = public, pg_temp
as $$
  with team as (
    select t.org_id, t.job_id, t.user_id
      from job_team_member t
      join job j on j.id = t.job_id and j.status = 'open'
     where t.role in ('recruiter', 'coordinator', 'hiring_manager')
    union
    select j.org_id, j.id, j.created_by
      from job j
     where j.status = 'open' and j.created_by is not null
       and not exists (select 1 from job_team_member t
                        where t.job_id = j.id and t.role = 'recruiter')
  ), windows as (
    select team.org_id, team.job_id, team.user_id, u.full_name, d.covered_until, w.cutoff
      from team
      join app_user u on u.id = team.user_id
       and u.is_active and not u.is_service and u.email_notifications and u.applicant_digest
      join membership m on m.org_id = team.org_id and m.user_id = team.user_id and m.is_active
      join organization o on o.id = team.org_id
      left join applicant_digest d on d.job_id = team.job_id and d.user_id = team.user_id
      cross join lateral (
        select coalesce((select t.name from pg_timezone_names t
                          where t.name = coalesce(nullif(u.timezone, ''), o.primary_timezone)),
                        'UTC') as tz) z
      cross join lateral (
        select (((now() at time zone z.tz)::date + time '08:00') at time zone z.tz) as cutoff) w
     where now() >= w.cutoff
       and (d.covered_until is null or d.covered_until < w.cutoff)
  )
  select w.org_id, w.job_id, w.user_id, w.full_name,
         greatest(coalesce(w.covered_until, w.cutoff - interval '1 day'),
                  w.cutoff - interval '7 days'),
         w.cutoff
    from windows w
   where exists (
     select 1 from application a
      where a.job_id = w.job_id and not a.is_prospect
        and a.created_by is distinct from w.user_id
        and a.applied_at > greatest(coalesce(w.covered_until, w.cutoff - interval '1 day'),
                                    w.cutoff - interval '7 days')
        and a.applied_at <= w.cutoff)
   order by w.covered_until nulls first
   limit p_limit;
$$;

-- The digest goes, or, when its reader can no longer see any of it, is marked
-- done unsent, so the window is not looked at again.
create function applicant_digest_sent(
  p_org uuid, p_job uuid, p_user uuid, p_until timestamptz, p_subject text, p_body text
) returns void
language plpgsql security definer
set search_path = public, pg_temp
as $$
begin
  if not exists (select 1 from job where id = p_job and org_id = p_org) then
    return;
  end if;
  insert into applicant_digest (org_id, job_id, user_id, covered_until)
  values (p_org, p_job, p_user, p_until)
  on conflict (job_id, user_id) do update set covered_until = excluded.covered_until;
  if p_body is not null then
    insert into system_email (org_id, purpose, to_address, subject, body_text, send_before)
    select p_org, 'applicant_digest', u.email, left(p_subject, 300), left(p_body, 20000),
           now() + interval '1 day'
      from app_user u where u.id = p_user;
  end if;
end;
$$;

revoke all on function set_applicant_digest(boolean) from public;
revoke all on function applicant_digests_due(integer) from public;
revoke all on function applicant_digest_sent(uuid, uuid, uuid, timestamptz, text, text) from public;
grant execute on function set_applicant_digest(boolean) to ats_app;
grant execute on function applicant_digests_due(integer) to ats_app;
grant execute on function applicant_digest_sent(uuid, uuid, uuid, timestamptz, text, text)
  to ats_app;
