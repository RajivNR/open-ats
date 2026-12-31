-- Jobs, continued: how each job is doing, closing one properly, and starting
-- new ones from saved templates.
--
-- Health: a job gets a date it should be filled by, and the jobs list flags
-- the ones that need someone's attention. What counts as "needs attention" is
-- each organization's own setting: how long without a new applicant, how long
-- someone may sit in one stage, and how long interview feedback may wait.
--
-- Closing: the team is told when a job they work on closes (the rest of the
-- close-out, rejecting and keeping people on file, uses what already exists).
--
-- Templates: a job saved as a starting point, with its pipeline, scorecards,
-- interview kits, application questions, places, team and posting wording.

-- ---------------------------------------------------------------------------
-- Health
-- ---------------------------------------------------------------------------

-- When the job should be filled by. target_start_date (0002) is when a hire
-- starts work, which is a different date.
alter table job add column target_filled_by date;

create table job_health_setting (
  org_id        uuid primary key references organization(id) on delete cascade,
  -- An open job with no new applicant for this many days needs attention.
  quiet_days    integer not null default 14 check (quiet_days between 1 and 365),
  -- Someone in one stage this long is stuck.
  stuck_days    integer not null default 14 check (stuck_days between 1 and 365),
  -- Interview feedback this many days after the interview is overdue.
  feedback_days integer not null default 2 check (feedback_days between 1 and 60),
  updated_by    uuid references app_user(id) on delete set null,
  updated_at    timestamptz not null default now()
);
alter table job_health_setting enable row level security;
alter table job_health_setting force row level security;
create policy tenant_isolation on job_health_setting
  using (org_id = current_org_id()) with check (org_id = current_org_id());
-- Every member reads the setting; administrators change it.
create policy job_health_setting_admin_insert on job_health_setting
  as restrictive for insert with check (is_org_admin());
create policy job_health_setting_admin_update on job_health_setting
  as restrictive for update using (is_org_admin()) with check (is_org_admin());
grant select, insert, update on job_health_setting to ats_app;
create trigger product_audit after insert or update on job_health_setting
  for each row execute function audit_product_change();

-- The setting in force, with the defaults when an organization never saved one.
create function job_health_setting(p_org uuid)
returns table (quiet_days integer, stuck_days integer, feedback_days integer)
language plpgsql stable security definer set search_path = public, pg_temp as $$
begin
  return query
    select coalesce(s.quiet_days, 14), coalesce(s.stuck_days, 14), coalesce(s.feedback_days, 2)
      from (select 1) one
      left join job_health_setting s on s.org_id = p_org;
end $$;
revoke all on function job_health_setting(uuid) from public;
grant execute on function job_health_setting(uuid) to ats_app;

-- ---------------------------------------------------------------------------
-- Telling the team a job closed
-- ---------------------------------------------------------------------------

-- Everyone who works the job, its creator and its hiring manager, but not
-- whoever closed it, and only those who take email notifications. Called by
-- someone who manages the job, after closing it. Returns how many were told.
create function notify_job_closed(p_job uuid, p_subject text, p_body text) returns integer
language plpgsql security definer set search_path = public, pg_temp as $$
declare
  v_org uuid;
  n     integer;
begin
  select j.org_id into v_org from job j
   where j.id = p_job and j.org_id = current_org_id() and can_manage_job(j.id);
  if v_org is null then
    raise exception 'job % is not one you manage', p_job using errcode = 'insufficient_privilege';
  end if;
  insert into system_email (org_id, purpose, to_address, subject, body_text, send_before)
  select v_org, 'job_closed', u.email, left(p_subject, 300), left(p_body, 20000),
         now() + interval '2 days'
    from app_user u
    join membership m on m.user_id = u.id and m.org_id = v_org and m.is_active
   where u.is_active and not u.is_service and u.email_notifications
     and u.id is distinct from current_user_id()
     and u.id in (
       select t.user_id from job_team_member t where t.job_id = p_job
       union select j.created_by from job j where j.id = p_job
       union select j.hiring_manager_id from job j where j.id = p_job);
  get diagnostics n = row_count;
  return n;
end $$;
revoke all on function notify_job_closed(uuid, text, text) from public;
grant execute on function notify_job_closed(uuid, text, text) to ats_app;

-- The active rule, by name, that already emails people rejected from this job,
-- so closing it does not email them twice. Rules are administrators' to see
-- (0042); this name is all anyone else learns of them.
create function rejection_email_rule(p_job uuid) returns text
language sql stable security definer set search_path = public, pg_temp as $$
  select r.name from automation_rule r
   where r.org_id = current_org_id() and r.is_active
     and r.trigger = 'application_rejected' and r.action = 'email_candidate'
     and (r.job_id is null or r.job_id = p_job)
   order by r.created_at limit 1
$$;
revoke all on function rejection_email_rule(uuid) from public;
grant execute on function rejection_email_rule(uuid) to ats_app;

-- ---------------------------------------------------------------------------
-- Templates
-- ---------------------------------------------------------------------------

-- Who keeps templates: the people who create jobs.
create function can_manage_job_templates() returns boolean
language plpgsql stable security definer set search_path = public, pg_temp as $$
begin
  return exists (
    select 1 from membership m
     where m.org_id = current_org_id() and m.user_id = current_user_id() and m.is_active
       and m.role in ('owner', 'admin', 'recruiter'));
end $$;
revoke all on function can_manage_job_templates() from public;
grant execute on function can_manage_job_templates() to ats_app;

create table job_template (
  id                   uuid primary key default uuid_generate_v7(),
  org_id               uuid not null references organization(id) on delete cascade,
  name                 text not null check (length(btrim(name)) between 1 and 120),
  -- What it is for, shown when choosing one.
  summary              text check (length(summary) <= 500),
  title                text not null check (length(btrim(title)) between 1 and 200),
  employment_type      employment_type not null default 'full_time',
  openings             integer not null default 1 check (openings between 1 and 999),
  is_remote            boolean not null default false,
  is_confidential      boolean not null default false,
  department_id        uuid references department(id) on delete set null,
  pipeline_template_id uuid references pipeline_template(id) on delete set null,
  description_md       text,
  requirements_md      text,
  salary_min           numeric(12,2),
  salary_max           numeric(12,2),
  salary_currency      char(3),
  salary_interval      pay_interval,
  -- The job's own stages as saved, each with the scorecard templates and
  -- interview kits it used: [{name, kind, position, is_terminal,
  -- scorecard_template_ids, question_set_ids}].
  stages               jsonb not null default '[]' check (jsonb_typeof(stages) = 'array'),
  -- Application questions, as job_question rows without their job.
  questions            jsonb not null default '[]' check (jsonb_typeof(questions) = 'array'),
  -- [{user_id, role}]: the hiring team, approvers aside.
  team                 jsonb not null default '[]' check (jsonb_typeof(team) = 'array'),
  hiring_manager_id    uuid references app_user(id) on delete set null,
  location_ids         uuid[] not null default '{}',
  posting_title        text,
  posting_body_md      text,
  source_job_id        uuid references job(id) on delete set null,
  created_by           uuid references app_user(id) on delete set null,
  created_at           timestamptz not null default now(),
  updated_by           uuid references app_user(id) on delete set null,
  updated_at           timestamptz not null default now(),
  constraint job_template_salary_range check (
    salary_min is null or salary_max is null or salary_max >= salary_min),
  constraint job_template_salary_complete check (
    (salary_min is null and salary_max is null)
    or (salary_currency is not null and salary_interval is not null))
);
create unique index job_template_name on job_template (org_id, lower(btrim(name)));

alter table job_template enable row level security;
alter table job_template force row level security;
create policy tenant_isolation on job_template
  using (org_id = current_org_id()) with check (org_id = current_org_id());
-- A template carries pay and wording not yet public: only those who create jobs see them.
create policy job_template_managers on job_template as restrictive
  for all using (can_manage_job_templates()) with check (can_manage_job_templates());
grant select, insert, update, delete on job_template to ats_app;
create trigger product_audit after insert or update or delete on job_template
  for each row execute function audit_product_change();

-- Which template a job was started from, while the template exists.
alter table job add column template_id uuid references job_template(id) on delete set null;
