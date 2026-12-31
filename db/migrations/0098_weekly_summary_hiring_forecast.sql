-- Reporting, continued: a weekly summary by email for whoever asks for it,
-- and the organization's own history to forecast open jobs from.

-- ---------------------------------------------------------------------------
-- Weekly summary emails
-- ---------------------------------------------------------------------------

-- Someone who asked for the Monday summary. Each person subscribes only
-- themselves, and the summary only ever counts what they can see.
create table report_subscription (
  org_id        uuid not null references organization(id) on delete cascade,
  user_id       uuid not null references app_user(id) on delete cascade,
  created_at    timestamptz not null default now(),
  last_sent_at  timestamptz,
  primary key (org_id, user_id)
);
alter table report_subscription enable row level security;
alter table report_subscription force row level security;
create policy tenant_isolation on report_subscription
  using (org_id = current_org_id()) with check (org_id = current_org_id());
create policy report_subscription_own on report_subscription as restrictive
  using (user_id = current_user_id()) with check (user_id = current_user_id());
grant select, insert, delete on report_subscription to ats_app;

-- Whose summary is due: on a Monday from 07:00 in their own timezone (else
-- the organization's), once a week, while they are an active member.
create function weekly_summaries_due(p_limit integer)
returns table (org_id uuid, user_id uuid, email text, full_name text, timezone text)
language sql stable security definer set search_path = public, pg_temp as $$
  select s.org_id, s.user_id, u.email::text, u.full_name, z.tz
    from report_subscription s
    join app_user u on u.id = s.user_id and u.is_active and not u.is_service
    join membership m on m.org_id = s.org_id and m.user_id = s.user_id and m.is_active
    join organization o on o.id = s.org_id
    cross join lateral (
      select coalesce((select t.name from pg_timezone_names t
                        where t.name = coalesce(nullif(u.timezone, ''), o.primary_timezone)),
                      'UTC') as tz) z
   where extract(isodow from now() at time zone z.tz) = 1
     and extract(hour from now() at time zone z.tz) >= 7
     and (s.last_sent_at is null or s.last_sent_at < now() - interval '6 days')
   order by s.last_sent_at nulls first
   limit p_limit
$$;
revoke all on function weekly_summaries_due(integer) from public;
grant execute on function weekly_summaries_due(integer) to ats_app;

-- The summary goes, or, in a week with nothing in it, is marked done unsent.
create function weekly_summary_sent(p_org uuid, p_user uuid, p_subject text, p_body text)
returns void
language plpgsql security definer set search_path = public, pg_temp as $$
begin
  update report_subscription set last_sent_at = now()
   where org_id = p_org and user_id = p_user;
  if p_body is not null then
    insert into system_email (org_id, purpose, to_address, subject, body_text, send_before)
    select p_org, 'weekly_summary', u.email, left(p_subject, 300), left(p_body, 20000),
           now() + interval '1 day'
      from app_user u where u.id = p_user;
  end if;
end $$;
revoke all on function weekly_summary_sent(uuid, uuid, text, text) from public;
grant execute on function weekly_summary_sent(uuid, uuid, text, text) to ats_app;

-- ---------------------------------------------------------------------------
-- What the organization's own hiring history says
-- ---------------------------------------------------------------------------

-- For the forecast: across every hire in the past year, the middle number of
-- days from a job opening to a hire (as 'opened'), and from first reaching
-- each kind of stage to the hire. Counts and medians only, for the whole
-- organization, so a forecast is not limited to the jobs one person sees and
-- nobody's record is exposed.
create function hiring_benchmarks()
returns table (step text, median_days numeric, samples integer)
language plpgsql stable security definer set search_path = public, pg_temp as $$
begin
  return query
    with hires as (
      select a.id as application_id, j.opened_at, min(d.occurred_at) as hired_at
        from decision d
        join application a on a.id = d.application_id
        join job j on j.id = a.job_id
       where d.org_id = current_org_id() and d.decision_type = 'hire'
         and d.occurred_at > now() - interval '365 days'
       group by a.id, j.opened_at
    ), steps as (
      select 'opened'::text as step,
             extract(epoch from h.hired_at - h.opened_at) / 86400 as days
        from hires h where h.opened_at is not null and h.opened_at < h.hired_at
      union all
      select s.kind::text,
             extract(epoch from h.hired_at - min(e.entered_at)) / 86400
        from hires h
        join application_stage_entry e on e.application_id = h.application_id
        join job_stage s on s.id = e.job_stage_id
       where e.entered_at <= h.hired_at and s.kind not in ('hired', 'archived')
       group by h.application_id, h.hired_at, s.kind
    )
    select x.step,
           round((percentile_cont(0.5) within group (order by x.days))::numeric, 1),
           count(*)::integer
      from steps x
     group by x.step;
end $$;
revoke all on function hiring_benchmarks() from public;
grant execute on function hiring_benchmarks() to ats_app;

-- Time to fill by department, the same way, for comparing like with like.
create function hiring_benchmarks_by_department()
returns table (department_id uuid, median_days numeric, samples integer)
language plpgsql stable security definer set search_path = public, pg_temp as $$
begin
  return query
    with hires as (
      select j.department_id, j.opened_at, min(d.occurred_at) as hired_at
        from decision d
        join application a on a.id = d.application_id
        join job j on j.id = a.job_id
       where d.org_id = current_org_id() and d.decision_type = 'hire'
         and d.occurred_at > now() - interval '365 days'
         and j.opened_at is not null and j.department_id is not null
       group by a.id, j.department_id, j.opened_at
    )
    select h.department_id,
           round((percentile_cont(0.5) within group (
                    order by extract(epoch from h.hired_at - h.opened_at) / 86400))::numeric, 1),
           count(*)::integer
      from hires h where h.opened_at < h.hired_at
     group by h.department_id;
end $$;
revoke all on function hiring_benchmarks_by_department() from public;
grant execute on function hiring_benchmarks_by_department() to ats_app;
