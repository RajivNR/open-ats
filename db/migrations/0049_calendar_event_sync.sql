-- 0049_calendar_event_sync.sql
-- Write scheduled interviews into each opted-in participant's own calendar.
--
-- Changes enqueue durable work in the same transaction as the interview.  The
-- worker performs provider calls after commit, and retries a row without ever
-- inventing a second provider event.

alter table calendar_connection add column last_write_at timestamptz;
grant select (last_write_at) on calendar_connection to ats_app;

create type calendar_event_action as enum ('upsert', 'delete');
create type calendar_event_sync_status as enum ('pending', 'syncing', 'synced', 'failed');

create table calendar_event_sync (
  id                uuid primary key default uuid_generate_v7(),
  org_id            uuid not null references organization(id) on delete cascade,
  interview_id      uuid not null references interview(id) on delete cascade,
  connection_id     uuid not null references calendar_connection(id) on delete cascade,
  action            calendar_event_action not null default 'upsert',
  status            calendar_event_sync_status not null default 'pending',
  remote_event_id   text,
  attempts          integer not null default 0,
  next_attempt_at   timestamptz not null default now(),
  last_attempt_at   timestamptz,
  last_error        text,
  synced_at         timestamptz,
  created_at        timestamptz not null default now(),
  updated_at        timestamptz not null default now(),
  unique (interview_id, connection_id)
);
create index on calendar_event_sync (next_attempt_at)
  where status in ('pending', 'syncing');
create index on calendar_event_sync (connection_id, updated_at desc);
create trigger calendar_event_sync_updated_at before update on calendar_event_sync
  for each row execute function set_updated_at();

alter table calendar_event_sync enable row level security;
alter table calendar_event_sync force row level security;
create policy tenant_isolation on calendar_event_sync
  using (org_id = current_org_id()) with check (org_id = current_org_id());
create policy calendar_event_sync_read on calendar_event_sync as restrictive for select using (
  exists (
    select 1 from calendar_connection c
    where c.id = calendar_event_sync.connection_id and c.user_id = current_user_id()
  ) or exists (
    select 1 from interview i
    join application a on a.id = i.application_id
    where i.id = calendar_event_sync.interview_id and can_view_job(a.job_id)
  )
);
grant select on calendar_event_sync to ats_app;

-- Reconcile one interview with its current opted-in panel. Removed panel
-- members retain a delete job until any in-flight create has settled.
create function calendar_event_enqueue(p_interview uuid) returns void
language plpgsql security definer set search_path = public, pg_temp as $$
declare v_interview interview;
begin
  select * into v_interview from interview where id = p_interview;
  if not found then return; end if;

  -- Existing work that is no longer wanted becomes a delete. Even a row with
  -- no remote id is retained: an in-flight create may return that id after this
  -- transaction, and the finisher will attach it to this delete job.
  update calendar_event_sync s
     set action = 'delete', status = 'pending', attempts = 0,
         next_attempt_at = now(), last_error = null, synced_at = null
   where s.interview_id = p_interview
     and (v_interview.status in ('unscheduled', 'cancelled')
       or not exists (
         select 1 from interview_participant p
         join calendar_connection c on c.org_id = p.org_id and c.user_id = p.user_id
        where p.interview_id = p_interview and c.id = s.connection_id
          and c.can_write and c.status <> 'revoked'));

  if v_interview.scheduled_start is not null
     and v_interview.status not in ('unscheduled', 'cancelled') then
    insert into calendar_event_sync (org_id, interview_id, connection_id)
    select v_interview.org_id, p_interview, c.id
      from interview_participant p
      join calendar_connection c on c.org_id = p.org_id and c.user_id = p.user_id
     where p.interview_id = p_interview and c.can_write and c.status <> 'revoked'
    on conflict (interview_id, connection_id) do update set
      action = 'upsert', status = 'pending', attempts = 0,
      next_attempt_at = now(), last_error = null, synced_at = null;
  end if;
end $$;
revoke all on function calendar_event_enqueue(uuid) from public;

create function calendar_event_interview_changed() returns trigger
language plpgsql security definer set search_path = public, pg_temp as $$
begin
  perform calendar_event_enqueue(new.id);
  return null;
end $$;
create trigger interview_calendar_event after insert or update of title, status, scheduled_start,
  scheduled_end, timezone, location_text, video_url on interview
  for each row execute function calendar_event_interview_changed();

create function calendar_event_participant_changed() returns trigger
language plpgsql security definer set search_path = public, pg_temp as $$
begin
  perform calendar_event_enqueue(coalesce(new.interview_id, old.interview_id));
  return null;
end $$;
create trigger participant_calendar_event after insert or delete on interview_participant
  for each row execute function calendar_event_participant_changed();

-- Enabling writes backfills only current/future scheduled interviews.  Turning
-- writes off queues deletion for events that ATS previously created.
create function calendar_event_connection_changed() returns trigger
language plpgsql security definer set search_path = public, pg_temp as $$
declare x record;
begin
  if tg_op = 'UPDATE' and new.can_write = old.can_write
     and not (old.status = 'revoked' and new.status <> 'revoked') then
    return null;
  end if;
  if new.can_write and new.status <> 'revoked' then
    for x in
      select i.id from interview i
      join interview_participant p on p.interview_id = i.id
      where p.org_id = new.org_id and p.user_id = new.user_id
        and i.status in ('scheduled', 'rescheduled')
        and coalesce(i.scheduled_end, i.scheduled_start) >= now() - interval '1 day'
    loop perform calendar_event_enqueue(x.id); end loop;
  elsif tg_op = 'UPDATE' and old.can_write and not new.can_write then
    update calendar_event_sync set action = 'delete', status = 'pending', attempts = 0,
      next_attempt_at = now(), last_error = null, synced_at = null
      where connection_id = new.id;
  end if;
  return null;
end $$;
create trigger connection_calendar_event after insert or update of can_write, status
  on calendar_connection for each row execute function calendar_event_connection_changed();

-- The worker claims a complete immutable snapshot.  Candidate data is used
-- only in the private calendar event and is never stored in the queue row.
create function claim_calendar_event_sync(p_limit integer default 50)
returns table (
  sync_id uuid, org_id uuid, user_id uuid, connection_id uuid, provider text,
  account_email text, can_write boolean, refresh_token_ct text, access_token_ct text,
  access_expires_at timestamptz, action text, remote_event_id text, interview_id uuid,
  title text, candidate_name text, job_title text, scheduled_start timestamptz,
  scheduled_end timestamptz, timezone text, location_text text, video_url text
)
language sql security definer set search_path = public, pg_temp as $$
  update calendar_event_sync s
     set status = 'syncing', attempts = s.attempts + 1, last_attempt_at = now()
    from calendar_connection c, interview i, application a, candidate k, job j
   where c.id = s.connection_id and i.id = s.interview_id
     and a.id = i.application_id and k.id = canonical_candidate(a.candidate_id)
     and j.id = a.job_id and c.status <> 'revoked'
     and (s.action = 'delete' or c.can_write)
     and s.id in (
       select q.id from calendar_event_sync q
       join calendar_connection qc on qc.id = q.connection_id and qc.status <> 'revoked'
       where ((q.status = 'pending' and q.next_attempt_at <= now())
          or (q.status = 'syncing' and q.last_attempt_at < now() - interval '5 minutes'))
         and (q.action = 'delete' or qc.can_write)
       order by q.next_attempt_at, q.id
       limit greatest(1, least(p_limit, 500))
       for update of q skip locked)
  returning s.id, s.org_id, c.user_id, c.id, c.provider::text, c.account_email,
    c.can_write, c.refresh_token_ct, c.access_token_ct, c.access_expires_at,
    s.action::text, s.remote_event_id, i.id, i.title,
    nullif(trim(concat_ws(' ', k.first_name, k.last_name)), ''), j.title,
    i.scheduled_start, i.scheduled_end, i.timezone, i.location_text, i.video_url;
$$;

create function finish_calendar_event_sync(
  p_sync uuid, p_action text, p_ok boolean, p_remote_event_id text, p_error text,
  p_revoked boolean
) returns void language plpgsql security definer set search_path = public, pg_temp as $$
declare s calendar_event_sync;
begin
  select * into s from calendar_event_sync where id = p_sync for update;
  if not found then return; end if;
  -- An interview or panel edit can requeue this row while its provider call is
  -- in flight. Preserve the result, but leave the newer desired action pending.
  if s.status <> 'syncing' then
    if p_ok and p_action = 'upsert' and p_remote_event_id is not null then
      update calendar_event_sync set remote_event_id = p_remote_event_id where id = p_sync;
    elsif p_ok and p_action = 'delete' then
      update calendar_event_sync set remote_event_id = null where id = p_sync;
    end if;
    return;
  end if;
  if p_ok then
    update calendar_connection set last_write_at = now(), status = 'active',
      last_error = null, last_error_at = null where id = s.connection_id;
    if s.action = 'delete' then
      delete from calendar_event_sync where id = p_sync;
    else
      update calendar_event_sync set status = 'synced', remote_event_id = p_remote_event_id,
        synced_at = now(), last_error = null where id = p_sync;
    end if;
  else
    update calendar_event_sync set
      status = case when p_revoked or attempts >= 8 then 'failed'::calendar_event_sync_status
                    else 'pending'::calendar_event_sync_status end,
      last_error = left(p_error, 500),
      next_attempt_at = case when p_revoked or attempts >= 8 then next_attempt_at
        else now() + (array[interval '1 minute', interval '5 minutes', interval '30 minutes',
          interval '2 hours', interval '6 hours', interval '12 hours',
          interval '24 hours'])[least(attempts, 7)] end
      where id = p_sync;
    update calendar_connection set
      status = case when p_revoked then 'revoked'::calendar_connection_status
                    else 'error'::calendar_connection_status end,
      last_error = left(p_error, 300), last_error_at = now()
      where id = s.connection_id;
  end if;
end $$;

revoke all on function claim_calendar_event_sync(integer),
  finish_calendar_event_sync(uuid, text, boolean, text, text, boolean) from public;
grant execute on function claim_calendar_event_sync(integer),
  finish_calendar_event_sync(uuid, text, boolean, text, text, boolean) to ats_app;

-- The API already accepted can_write before the UI exposed it. Preserve those
-- early adopters when this migration is applied to an existing database.
do $$ declare x record; begin
  for x in
    select distinct i.id from interview i
    join interview_participant p on p.interview_id = i.id
    join calendar_connection c on c.org_id = p.org_id and c.user_id = p.user_id
    where c.can_write and c.status <> 'revoked'
      and i.status in ('scheduled', 'rescheduled')
      and coalesce(i.scheduled_end, i.scheduled_start) >= now() - interval '1 day'
  loop perform calendar_event_enqueue(x.id); end loop;
end $$;
