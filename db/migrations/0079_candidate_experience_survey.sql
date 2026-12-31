-- 0079_candidate_experience_survey.sql
-- Asking candidates how the process was, without knowing who said what.
--
-- When an organization switches it on, a candidate who is not taken forward,
-- or is hired, is emailed one short survey a day or so later: how likely they
-- are to recommend applying, three statements about the process, and one
-- thing to do better. Each application is asked once at most.
--
-- The answers are anonymous. A response keeps the job, whether they were
-- hired or not taken forward, whether they reached an interview, and the
-- week it came in: never the application, the person or the time. The
-- invitation remembers only that it was answered, so a link works once.
-- Nobody reads responses directly; the report function returns totals, and
-- holds back any group of fewer than five so that no one stands out.

create table experience_survey_setting (
  org_id                        uuid primary key references organization(id) on delete cascade,
  enabled                       boolean not null default false,
  on_rejection                  boolean not null default true,
  on_hire                       boolean not null default true,
  -- Not taken forward before an interview: often too little process to rate.
  rejected_after_interview_only boolean not null default true,
  delay_days                    integer not null default 1 check (delay_days between 0 and 14),
  -- Only applications closed after this are asked, so switching it on does
  -- not survey everyone already turned down.
  enabled_at                    timestamptz,
  updated_by                    uuid references app_user(id) on delete set null,
  updated_at                    timestamptz not null default now(),
  constraint experience_survey_enabled_at check (not enabled or enabled_at is not null)
);

create table experience_survey_invite (
  id             uuid primary key default uuid_generate_v7(),
  org_id         uuid not null references organization(id) on delete cascade,
  application_id uuid not null,
  moment         text not null check (moment in ('rejected', 'hired')),
  token_hash     char(64) not null unique,
  email_id       uuid references system_email(id) on delete set null,
  expires_at     timestamptz not null,
  -- Whether it was answered, and deliberately not when.
  answered       boolean not null default false,
  created_at     timestamptz not null default now(),
  foreign key (org_id, application_id) references application (org_id, id) on delete cascade,
  unique (application_id)
);

create table experience_survey_response (
  id                uuid primary key default uuid_generate_v7(),
  org_id            uuid not null references organization(id) on delete cascade,
  job_id            uuid references job(id) on delete set null,
  moment            text not null check (moment in ('rejected', 'hired')),
  reached_interview boolean not null,
  -- The Monday of the week it arrived.
  submitted_week    date not null,
  recommend         integer not null check (recommend between 0 and 10),
  kept_informed     integer check (kept_informed between 1 and 5),
  treated_well      integer check (treated_well between 1 and 5),
  reasonable_time   integer check (reasonable_time between 1 and 5),
  better            text check (better is null or length(better) <= 2000)
);
create index on experience_survey_response (org_id, submitted_week);

do $$ declare t text; begin
  foreach t in array array['experience_survey_setting', 'experience_survey_invite',
                           'experience_survey_response'] loop
    execute format('alter table %I enable row level security', t);
    execute format('alter table %I force row level security', t);
    execute format('create policy tenant_isolation on %I using (org_id = current_org_id())'
                   ' with check (org_id = current_org_id())', t);
  end loop;
end $$;

-- Every member reads the setting; administrators change it.
create policy experience_survey_admin_insert on experience_survey_setting as restrictive
  for insert with check (is_org_admin());
create policy experience_survey_admin_update on experience_survey_setting as restrictive
  for update using (is_org_admin()) with check (is_org_admin());
grant select, insert, update on experience_survey_setting to ats_app;
-- Invitations and responses are reached only through the functions below.

create trigger product_audit after insert or update on experience_survey_setting
  for each row execute function audit_product_change();

-- ---------------------------------------------------------------------------
-- Sending (the worker)
-- ---------------------------------------------------------------------------

-- Applications owed a survey now, with what the email needs.
create function experience_surveys_due(p_limit integer)
returns table (application_id uuid, org_id uuid, moment text, to_address text,
               first_name text, org_name text, job_title text)
language sql stable security definer
set search_path = public, pg_temp
as $$
  select a.id, a.org_id, case a.status when 'hired' then 'hired' else 'rejected' end,
         e.email::text, coalesce(c.preferred_name, c.first_name), o.name, j.title
    from application a
    join experience_survey_setting s on s.org_id = a.org_id and s.enabled
    join organization o on o.id = a.org_id
    join job j on j.id = a.job_id
    join candidate c on c.id = a.candidate_id
    join lateral (select x.email from candidate_email x
                   where x.candidate_id = a.candidate_id
                   order by x.is_primary desc, x.email limit 1) e on true
   where a.closed_at is not null
     and a.closed_at >= s.enabled_at
     and a.closed_at <= now() - make_interval(days => s.delay_days)
     -- Old news is not asked about: a fortnight after the delay at most.
     and a.closed_at > now() - make_interval(days => s.delay_days + 14)
     and ((a.status = 'rejected' and s.on_rejection
           and (not s.rejected_after_interview_only or exists (
                 select 1 from interview i where i.application_id = a.id
                    and i.status in ('scheduled', 'rescheduled', 'completed')
                    and i.scheduled_start < a.closed_at)))
          or (a.status = 'hired' and s.on_hire))
     and c.redacted_at is null
     and not a.is_prospect
     and not exists (select 1 from experience_survey_invite v where v.application_id = a.id)
   order by a.closed_at
   limit p_limit;
$$;

create function experience_survey_queue(
  p_application uuid, p_moment text, p_token_hash text, p_subject text, p_body text,
  p_expires timestamptz
) returns boolean
language plpgsql security definer
set search_path = public, pg_temp
as $$
declare
  v_org   uuid;
  v_email citext;
  v_mail  uuid;
begin
  select a.org_id, e.email into v_org, v_email
    from application a
    join candidate c on c.id = a.candidate_id and c.redacted_at is null
    join lateral (select x.email from candidate_email x where x.candidate_id = a.candidate_id
                   order by x.is_primary desc, x.email limit 1) e on true
   where a.id = p_application;
  if v_org is null then
    return false;
  end if;
  insert into experience_survey_invite (org_id, application_id, moment, token_hash, expires_at)
  values (v_org, p_application, p_moment, p_token_hash, p_expires)
  on conflict (application_id) do nothing;
  if not found then
    return false;
  end if;
  insert into system_email (org_id, purpose, to_address, subject, body_text, send_before)
  values (v_org, 'experience_survey', v_email, p_subject, p_body, p_expires)
  returning id into v_mail;
  update experience_survey_invite set email_id = v_mail where application_id = p_application;
  return true;
end;
$$;

-- ---------------------------------------------------------------------------
-- Answering (the candidate's page)
-- ---------------------------------------------------------------------------

create function experience_survey_form(p_token_hash text) returns jsonb
language plpgsql stable security definer
set search_path = public, pg_temp
as $$
declare
  v experience_survey_invite;
begin
  select * into v from experience_survey_invite where token_hash = p_token_hash;
  if v.id is null then
    raise exception 'No such survey link' using errcode = 'no_data_found';
  end if;
  return (select jsonb_build_object(
            'state', case when v.answered then 'answered'
                          when v.expires_at <= now() then 'expired' else 'open' end,
            'organization', o.name, 'job_title', j.title)
            from application a join job j on j.id = a.job_id join organization o on o.id = a.org_id
           where a.id = v.application_id);
end;
$$;

create function experience_survey_submit(
  p_token_hash text, p_recommend integer, p_kept_informed integer, p_treated_well integer,
  p_reasonable_time integer, p_better text
) returns void
language plpgsql security definer
set search_path = public, pg_temp
as $$
declare
  v experience_survey_invite;
  v_job uuid;
  v_interviewed boolean;
begin
  select * into v from experience_survey_invite where token_hash = p_token_hash for update;
  if v.id is null then
    raise exception 'No such survey link' using errcode = 'no_data_found';
  end if;
  if v.answered or v.expires_at <= now() then
    raise exception 'This survey has been answered or has closed' using errcode = 'restrict_violation';
  end if;
  if p_recommend is null or p_recommend not between 0 and 10 then
    raise exception 'Choose a number from 0 to 10' using errcode = 'check_violation';
  end if;
  select a.job_id,
         exists (select 1 from interview i where i.application_id = a.id
                  and i.status in ('scheduled', 'rescheduled', 'completed')
                  and i.scheduled_start < coalesce(a.closed_at, now()))
    into v_job, v_interviewed
    from application a where a.id = v.application_id;
  insert into experience_survey_response (org_id, job_id, moment, reached_interview,
    submitted_week, recommend, kept_informed, treated_well, reasonable_time, better)
  values (v.org_id, v_job, v.moment, v_interviewed, date_trunc('week', now())::date,
          p_recommend, p_kept_informed, p_treated_well, p_reasonable_time,
          nullif(btrim(left(p_better, 2000)), ''));
  update experience_survey_invite set answered = true where id = v.id;
end;
$$;

-- ---------------------------------------------------------------------------
-- Reading (totals only)
-- ---------------------------------------------------------------------------

-- Totals for the caller's organization since a date, optionally for one job.
-- A group of fewer than five responses is reported as held back, never as
-- numbers; comments appear only when at least five responses are in.
-- Volatile: comments come back in a random order, so their order says nothing
-- about when each arrived.
create function experience_survey_report(p_since date, p_job uuid) returns jsonb
language plpgsql security definer
set search_path = public, pg_temp
as $$
declare
  v_org uuid := current_org_id();
  minimum constant integer := 5;
begin
  if not exists (select 1 from membership m where m.org_id = v_org
                  and m.user_id = current_user_id() and m.is_active
                  and m.role in ('owner', 'admin', 'recruiter')) then
    raise exception 'Only owners, administrators and recruiters read survey results'
      using errcode = 'insufficient_privilege';
  end if;
  return (
    with picked as (
      select * from experience_survey_response r
       where r.org_id = v_org and r.submitted_week >= date_trunc('week', p_since)::date
         and (p_job is null or r.job_id = p_job)
    ),
    -- Invitations sent in the period, and how many of those were answered,
    -- whenever the answer came: the rate never counts an answer twice.
    sent as (
      select count(*) as invited, count(*) filter (where v.answered) as answered
        from experience_survey_invite v
        join application a on a.id = v.application_id
       where v.org_id = v_org and v.created_at >= p_since and (p_job is null or a.job_id = p_job)
    ),
    groups as (
      select g.label, count(*) as n,
             round(100.0 * (count(*) filter (where recommend >= 9) - count(*) filter (where recommend <= 6))
                   / nullif(count(*), 0)) as nps,
             round(avg(kept_informed), 1) as kept_informed,
             round(avg(treated_well), 1) as treated_well,
             round(avg(reasonable_time), 1) as reasonable_time
        from picked
        cross join lateral (values ('all'), (moment),
                                   (case when reached_interview then 'interviewed'
                                         else 'not_interviewed' end)) as g(label)
       group by g.label
    )
    select jsonb_build_object(
      'minimum', minimum,
      'invited', (select invited from sent),
      'answered', (select answered from sent),
      'responses', (select count(*) from picked),
      'groups', coalesce((select jsonb_agg(jsonb_build_object(
          'group', label, 'responses', n,
          'held_back', n < minimum,
          'nps', case when n >= minimum then nps end,
          'kept_informed', case when n >= minimum then kept_informed end,
          'treated_well', case when n >= minimum then treated_well end,
          'reasonable_time', case when n >= minimum then reasonable_time end)
          order by array_position(array['all', 'rejected', 'hired', 'interviewed', 'not_interviewed'], label))
        from groups), '[]'::jsonb),
      'comments', case when (select count(*) from picked) >= minimum then coalesce((
          select jsonb_agg(better order by random()) from (
            select better from picked where better is not null limit 50) c), '[]'::jsonb)
        else '[]'::jsonb end)
  );
end;
$$;

do $$ declare f text; begin
  foreach f in array array[
    'experience_surveys_due(integer)',
    'experience_survey_queue(uuid, text, text, text, text, timestamptz)',
    'experience_survey_form(text)',
    'experience_survey_submit(text, integer, integer, integer, integer, text)',
    'experience_survey_report(date, uuid)'] loop
    execute format('revoke all on function %s from public', f);
    execute format('grant execute on function %s to ats_app', f);
  end loop;
end $$;

-- ---------------------------------------------------------------------------
-- What goes with the candidate
-- ---------------------------------------------------------------------------

-- The invitation is held about the candidate, so an access request lists it.
-- What they answered is not theirs to be found by: it was never linked to them.
alter function candidate_export(uuid) rename to candidate_export_before_surveys;
revoke all on function candidate_export_before_surveys(uuid) from public, ats_app;

create function candidate_export(p_candidate uuid) returns jsonb
language plpgsql stable security definer
set search_path = public, pg_temp
as $$
declare
  v_base jsonb := candidate_export_before_surveys(p_candidate);
begin
  return v_base || jsonb_build_object('experience_surveys', coalesce((
    select jsonb_agg(jsonb_build_object('job_title', j.title, 'sent_at', v.created_at,
                                        'answered', v.answered) order by v.created_at)
      from experience_survey_invite v
      join application a on a.id = v.application_id
      join job j on j.id = a.job_id
     where a.candidate_id = any(candidate_family(p_candidate))), '[]'::jsonb));
end;
$$;
revoke all on function candidate_export(uuid) from public;
grant execute on function candidate_export(uuid) to ats_app;

alter function erase_candidate_internal(uuid, text, uuid, uuid)
  rename to erase_candidate_before_surveys;
revoke all on function erase_candidate_before_surveys(uuid, text, uuid, uuid) from public, ats_app;

create function erase_candidate_internal(
  p_candidate uuid, p_reason text, p_dsr uuid, p_actor uuid
) returns integer
language plpgsql security definer
set search_path = public, pg_temp
as $$
declare
  v_family uuid[];
  v_erased integer;
begin
  v_family := candidate_family(p_candidate);
  v_erased := erase_candidate_before_surveys(p_candidate, p_reason, p_dsr, p_actor);
  if v_erased > 0 then
    update system_email set status = 'expired', body_text = null
     where status = 'queued' and id in (
       select v.email_id from experience_survey_invite v
         join application a on a.id = v.application_id where a.candidate_id = any(v_family));
    delete from experience_survey_invite v using application a
     where a.id = v.application_id and a.candidate_id = any(v_family);
  end if;
  return v_erased;
end;
$$;
revoke all on function erase_candidate_internal(uuid, text, uuid, uuid) from public;
