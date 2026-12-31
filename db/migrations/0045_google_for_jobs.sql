-- 0045_google_for_jobs.sql
-- What Google for Jobs needs from us: where each job is, and word when a
-- careers posting goes up, changes or comes down.
--
-- The location table has had city, region and country since the foundation
-- migration, but nothing wrote to it, so no job had a place. Google refuses a
-- posting without a country: an address for work done somewhere, or the
-- countries a remote hire may live in.
--
-- Google also recommends its Indexing API over waiting for a crawl, because a
-- job listing that outlives the job wastes applicants' time. Changes are queued
-- here, in the transaction that made them, and the worker sends them.

-- ---------------------------------------------------------------------------
-- The notification queue
-- ---------------------------------------------------------------------------

create type search_notification_status as enum ('pending', 'sending', 'sent', 'failed', 'skipped');

create table search_notification (
  id               uuid primary key default uuid_generate_v7(),
  -- Neither is a foreign key. A job or organization that is deleted still needs
  -- Google told that its page is gone, and a cascade must not be blocked by, or
  -- take with it, the notification saying so.
  org_id           uuid not null,
  job_id           uuid not null,
  -- The careers page path, fixed when queued. The worker adds PUBLIC_BASE_URL.
  url_path         text not null,
  kind             text not null check (kind in ('URL_UPDATED', 'URL_DELETED')),
  status           search_notification_status not null default 'pending',
  attempts         integer not null default 0,
  next_attempt_at  timestamptz not null default now(),
  last_attempt_at  timestamptz,
  last_status_code integer,
  last_error       text,
  sent_at          timestamptz,
  created_at       timestamptz not null default now()
);

-- One waiting notification per job. Google's default quota is 200 a day, so
-- several edits before the worker runs become one request about the latest state.
create unique index search_notification_one_pending on search_notification (job_id)
  where status = 'pending';
create index on search_notification (next_attempt_at) where status in ('pending', 'sending');

alter table search_notification enable row level security;
alter table search_notification force row level security;
create policy tenant_isolation on search_notification
  using (org_id = current_org_id()) with check (org_id = current_org_id());
create policy search_notification_admin on search_notification as restrictive
  using (is_org_admin()) with check (is_org_admin());
grant select on search_notification to ats_app;

create function search_notify(p_org uuid, p_job uuid, p_kind text) returns void
language sql security definer set search_path = public, pg_temp as $$
  insert into search_notification (org_id, job_id, url_path, kind)
  select p_org, p_job, '/careers/' || o.slug || '/jobs/' || p_job, p_kind
    from organization o where o.id = p_org
  on conflict (job_id) where status = 'pending'
  do update set kind = excluded.kind, url_path = excluded.url_path;
$$;
revoke all on function search_notify(uuid, uuid, text) from public;

-- Whether a job's careers page is live, by the same rule the careers API uses.
-- is_public_job (0024) answers only inside the job's own tenant context; the
-- triggers below also run from the worker and administrative sessions.
create function careers_job_live(p_job uuid) returns boolean
language sql stable security definer set search_path = public, pg_temp as $$
  select exists (
    select 1 from job j
      join job_posting p on p.job_id = j.id
      join posting_channel ch on ch.id = p.channel_id
     where j.id = p_job and j.status = 'open' and not j.is_confidential
       and p.status = 'published' and ch.kind = 'careers_site' and ch.is_active
  );
$$;
revoke all on function careers_job_live(uuid) from public;

-- A posting published, edited, unpublished or removed.
create function search_notify_posting() returns trigger
language plpgsql security definer set search_path = public, pg_temp as $$
declare
  v_row       job_posting := case when tg_op = 'DELETE' then old else new end;
  v_was_live  boolean := false;
  v_live      boolean := careers_job_live(v_row.job_id);
begin
  if tg_op <> 'INSERT' then
    -- The job itself has not changed in this statement, so only the posting's
    -- own side of the rule needs its old values.
    select old.status = 'published' and ch.kind = 'careers_site' and ch.is_active
           and j.status = 'open' and not j.is_confidential
      into v_was_live
      from job j, posting_channel ch
     where j.id = old.job_id and ch.id = old.channel_id;
    v_was_live := coalesce(v_was_live, false);
  end if;

  if v_live then
    perform search_notify(v_row.org_id, v_row.job_id, 'URL_UPDATED');
  elsif v_was_live then
    perform search_notify(v_row.org_id, v_row.job_id, 'URL_DELETED');
  end if;
  return null;
end $$;

create trigger job_posting_search_notify
  after insert or delete on job_posting
  for each row execute function search_notify_posting();
create trigger job_posting_search_notify_update
  after update on job_posting
  for each row
  when ((old.status, old.title, old.body_md, old.published_at, old.channel_id)
        is distinct from (new.status, new.title, new.body_md, new.published_at, new.channel_id))
  execute function search_notify_posting();

-- A job opened, closed, made confidential, or changed in a way its markup shows.
create function search_notify_job() returns trigger
language plpgsql security definer set search_path = public, pg_temp as $$
begin
  if careers_job_live(new.id) then
    perform search_notify(new.org_id, new.id, 'URL_UPDATED');
  elsif old.status = 'open' and not old.is_confidential and exists (
    select 1 from job_posting p join posting_channel ch on ch.id = p.channel_id
     where p.job_id = new.id and p.status = 'published'
       and ch.kind = 'careers_site' and ch.is_active
  ) then
    perform search_notify(new.org_id, new.id, 'URL_DELETED');
  end if;
  return null;
end $$;

create trigger job_search_notify
  after update on job
  for each row
  when ((old.status, old.is_confidential, old.title, old.employment_type, old.is_remote,
         old.salary_min, old.salary_max, old.salary_currency, old.salary_interval)
        is distinct from
        (new.status, new.is_confidential, new.title, new.employment_type, new.is_remote,
         new.salary_min, new.salary_max, new.salary_currency, new.salary_interval))
  execute function search_notify_job();

-- The worker's side, as for webhooks (0044).
create function claim_search_notifications(p_limit integer default 50)
returns table (id uuid, url_path text, kind text, attempts integer)
language sql security definer set search_path = public, pg_temp as $$
  update search_notification n
     set status = 'sending', attempts = n.attempts + 1, last_attempt_at = now()
   where n.id in (
     select x.id from search_notification x
      where (x.status = 'pending' and x.next_attempt_at <= now())
         or (x.status = 'sending' and x.last_attempt_at < now() - interval '5 minutes')
      order by x.next_attempt_at, x.id
      limit greatest(1, least(p_limit, 200))
      for update skip locked)
  returning n.id, n.url_path, n.kind, n.attempts;
$$;

create function finish_search_notification(p_id uuid, p_ok boolean, p_status integer, p_error text)
returns void language sql security definer set search_path = public, pg_temp as $$
  update search_notification
     set status = case when p_ok then 'sent'::search_notification_status
                       when attempts >= 8 then 'failed'::search_notification_status
                       else 'pending'::search_notification_status end,
         sent_at = case when p_ok then now() end,
         last_status_code = p_status,
         last_error = case when p_ok then null else left(p_error, 500) end,
         next_attempt_at = case when p_ok or attempts >= 8 then next_attempt_at
           else now() + (array[interval '1 minute', interval '5 minutes', interval '30 minutes',
                               interval '2 hours', interval '6 hours', interval '12 hours',
                               interval '24 hours'])[least(attempts, 7)] end
   where id = p_id and status = 'sending';
$$;

-- With no Google credentials configured there is nobody to tell. Waiting rows
-- are closed rather than kept, so enabling the integration later starts from
-- then instead of replaying months of old edits against the daily quota.
create function skip_search_notifications() returns integer
language plpgsql security definer set search_path = public, pg_temp as $$
declare n integer;
begin
  update search_notification set status = 'skipped' where status = 'pending';
  get diagnostics n = row_count;
  return n;
end $$;

revoke all on function claim_search_notifications(integer),
  finish_search_notification(uuid, boolean, integer, text), skip_search_notifications() from public;
grant execute on function claim_search_notifications(integer),
  finish_search_notification(uuid, boolean, integer, text), skip_search_notifications() to ats_app;

-- ---------------------------------------------------------------------------
-- Job locations
-- ---------------------------------------------------------------------------

-- Locations stay administrator-configured (migration 0031). A recruiter saying
-- where their own job is should not need an administrator, though, so this one
-- function lets anyone who can manage the job attach places to it, reusing the
-- organization's existing entry when there is one and adding it otherwise. It
-- never edits or removes a place, so other jobs are unaffected.
create function set_job_locations(p_job uuid, p_locations jsonb)
returns void
language plpgsql security definer set search_path = public, pg_temp as $$
declare
  v_org      uuid := current_org_id();
  v_before   uuid[];
  v_after    uuid[];
  v_item     jsonb;
  v_city     text;
  v_region   text;
  v_country  text;
  v_name     text;
  v_location uuid;
begin
  if not can_manage_job(p_job) then
    raise exception 'You cannot manage this requisition' using errcode = 'insufficient_privilege';
  end if;
  if jsonb_typeof(p_locations) is distinct from 'array' then
    raise exception 'Locations must be a list' using errcode = 'invalid_parameter_value';
  end if;

  select coalesce(array_agg(location_id order by location_id), '{}') into v_before
    from job_location where job_id = p_job;

  -- The list is the whole answer, so a place left out is a place removed.
  delete from job_location where job_id = p_job;

  for v_item in select value from jsonb_array_elements(p_locations) loop
    v_city    := nullif(btrim(v_item->>'city'), '');
    v_region  := nullif(btrim(v_item->>'region'), '');
    v_country := upper(btrim(v_item->>'country_code'));
    if v_country is null or v_country !~ '^[A-Z]{2}$' then
      raise exception 'A location needs a two-letter country code'
        using errcode = 'check_violation';
    end if;

    select l.id into v_location
      from location l
     where l.org_id = v_org and l.country_code = v_country
       and l.city is not distinct from v_city and l.region is not distinct from v_region
     order by l.is_active desc, l.created_at
     limit 1;

    if v_location is null then
      v_name := concat_ws(', ', v_city, v_region, v_country);
      insert into location (org_id, name, city, region, country_code)
      values (v_org, v_name, v_city, v_region, v_country)
      on conflict (org_id, name) do nothing
      returning id into v_location;
      -- The name is taken by an entry whose fields differ, most likely one an
      -- administrator typed by hand. Fail loudly rather than attach a job to a
      -- place that is not the one asked for.
      if v_location is null then
        raise exception 'A different location is already called %', v_name
          using errcode = 'unique_violation';
      end if;
    end if;

    insert into job_location (org_id, job_id, location_id)
    values (v_org, p_job, v_location)
    on conflict do nothing;
  end loop;

  select coalesce(array_agg(location_id order by location_id), '{}') into v_after
    from job_location where job_id = p_job;
  -- Where the job is appears in its markup, so a live page has changed.
  if v_after is distinct from v_before and careers_job_live(p_job) then
    perform search_notify(v_org, p_job, 'URL_UPDATED');
  end if;
end $$;

revoke all on function set_job_locations(uuid, jsonb) from public;
grant execute on function set_job_locations(uuid, jsonb) to ats_app;
