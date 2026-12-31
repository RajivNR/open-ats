-- Zoom and Jitsi meeting links, beside Google Meet and Teams (0107).
--
-- Jitsi needs no account. Asking for one makes a room with a name nobody can
-- guess on the organization's Jitsi server (meet.jit.si unless it runs its
-- own), and the link is the interview's video_url at once.
--
-- Zoom needs a Server-to-Server OAuth app in the organization's Zoom account.
-- An administrator saves its account ID, client ID and client secret; the
-- application seals the secret before storing it, as it does mail passwords.
-- The worker makes the meeting once the interview has a time, moves it when
-- the time or title changes, and deletes it when the interview is cancelled
-- or stops using Zoom. Invitations wait for the link as they do for Meet.

create table video_meeting_setting (
  org_id            uuid primary key references organization(id) on delete cascade,
  jitsi_base_url    text not null default 'https://meet.jit.si'
                    check (jitsi_base_url ~ '^https://[^/?#\s]+(/[^?#\s]*)?$'
                           and length(jitsi_base_url) <= 200),
  zoom_account_id   text check (zoom_account_id is null or length(zoom_account_id) between 1 and 100),
  zoom_client_id    text check (zoom_client_id is null or length(zoom_client_id) between 1 and 100),
  zoom_secret_sealed text,
  zoom_status       text not null default 'unset' check (zoom_status in ('unset', 'ok', 'error')),
  zoom_last_error   text check (zoom_last_error is null or length(zoom_last_error) <= 300),
  updated_by        uuid references app_user(id) on delete set null,
  updated_at        timestamptz not null default now(),
  check ((zoom_account_id is null) = (zoom_client_id is null)
     and (zoom_client_id is null) = (zoom_secret_sealed is null))
);
create trigger video_meeting_setting_updated_at before update on video_meeting_setting
  for each row execute function set_updated_at();
alter table video_meeting_setting enable row level security;
alter table video_meeting_setting force row level security;
create policy tenant_isolation on video_meeting_setting
  using (org_id = current_org_id()) with check (org_id = current_org_id());
create policy video_meeting_admin on video_meeting_setting as restrictive
  using (is_org_admin()) with check (is_org_admin());
grant select, insert, update, delete on video_meeting_setting to ats_app;

alter table interview drop constraint interview_meeting_provider_check;
alter table interview add constraint interview_meeting_provider_check
  check (meeting_provider in ('google_meet', 'teams', 'zoom', 'jitsi'));
alter table interview
  add column zoom_meeting_id text check (zoom_meeting_id is null or length(zoom_meeting_id) <= 40),
  -- The join link Zoom gave, so it is cleared with its meeting and a link
  -- someone pasted in its place is not.
  add column zoom_join_url text,
  -- What the Zoom meeting was last given, so a change is noticed and sent.
  add column zoom_synced_start timestamptz,
  add column zoom_synced_end timestamptz,
  add column zoom_synced_title text,
  add column zoom_attempts integer not null default 0,
  add column zoom_next_attempt_at timestamptz;

-- Zoom meetings to delete: the interview was cancelled, deleted, or moved to
-- another kind of meeting. Kept apart from the interview so a deleted
-- interview still has its meeting removed.
create table zoom_meeting_removal (
  id              uuid primary key default uuid_generate_v7(),
  org_id          uuid not null references organization(id) on delete cascade,
  meeting_id      text not null check (length(meeting_id) <= 40),
  attempts        integer not null default 0,
  next_attempt_at timestamptz not null default now(),
  last_error      text,
  created_at      timestamptz not null default now()
);
create index on zoom_meeting_removal (next_attempt_at);
alter table zoom_meeting_removal enable row level security;
alter table zoom_meeting_removal force row level security;
create policy tenant_isolation on zoom_meeting_removal
  using (org_id = current_org_id()) with check (org_id = current_org_id());

create function interview_zoom_released() returns trigger
language plpgsql security definer set search_path = public, pg_temp as $$
begin
  if tg_op = 'DELETE' then
    if old.zoom_meeting_id is not null then
      insert into zoom_meeting_removal (org_id, meeting_id) values (old.org_id, old.zoom_meeting_id);
    end if;
    return old;
  end if;
  if old.zoom_meeting_id is not null
     and (new.meeting_provider is distinct from 'zoom' or new.status = 'cancelled') then
    insert into zoom_meeting_removal (org_id, meeting_id) values (old.org_id, old.zoom_meeting_id);
    if new.video_url is not distinct from old.zoom_join_url then
      new.video_url := null;
    end if;
    new.zoom_meeting_id := null;
    new.zoom_join_url := null;
    new.zoom_synced_start := null;
    new.zoom_synced_end := null;
    new.zoom_synced_title := null;
  end if;
  return new;
end $$;
create trigger interview_zoom_released before update of meeting_provider, status on interview
  for each row execute function interview_zoom_released();
create trigger interview_zoom_deleted before delete on interview
  for each row execute function interview_zoom_released();

-- Ask for a meeting on an interview, or with null stop asking (as 0107, plus
-- Zoom and Jitsi). Meet and Teams pick a host from the panel; Zoom needs the
-- organization's Zoom app; Jitsi needs nothing.
create or replace function request_interview_meeting(p_interview uuid, p_provider text, p_prefer uuid)
returns void language plpgsql security definer set search_path = public, pg_temp as $$
declare
  v interview;
  v_connection uuid;
  v_calendar calendar_provider;
  v_setting video_meeting_setting;
  v_room text;
begin
  select * into v from interview where id = p_interview and org_id = current_org_id() for update;
  if not found then
    raise exception 'interview % does not exist', p_interview using errcode = 'no_data_found';
  end if;
  if p_provider is null then
    update interview set meeting_provider = null, meeting_connection_id = null,
      meeting_requested_at = null, meeting_error = null
     where id = p_interview;
    return;
  end if;
  if p_provider not in ('google_meet', 'teams', 'zoom', 'jitsi') then
    raise exception 'Unknown meeting provider %', p_provider using errcode = 'check_violation';
  end if;
  -- Asking again for the same kind of meeting keeps the one already made.
  if v.meeting_provider = p_provider and p_provider in ('zoom', 'jitsi') then
    return;
  end if;
  select * into v_setting from video_meeting_setting where org_id = v.org_id;

  if p_provider = 'jitsi' then
    -- 122 random bits: a room nobody can guess or stumble into.
    v_room := 'interview-' || replace(gen_random_uuid()::text, '-', '');
    update interview set meeting_provider = 'jitsi', meeting_connection_id = null,
      meeting_requested_at = now(), meeting_error = null,
      video_url = rtrim(coalesce(v_setting.jitsi_base_url, 'https://meet.jit.si'), '/') || '/' || v_room
     where id = p_interview;
    return;
  end if;

  if p_provider = 'zoom' then
    if v_setting.zoom_client_id is null then
      raise exception 'Zoom is not set up for this organization, so a Zoom link cannot be made. An administrator can add it under Integrations → Video meetings, or paste a link instead.'
        using errcode = 'check_violation';
    end if;
    update interview set meeting_provider = 'zoom', meeting_connection_id = null,
      meeting_requested_at = now(), meeting_error = null, video_url = null,
      zoom_attempts = 0, zoom_next_attempt_at = now()
     where id = p_interview;
    return;
  end if;

  v_calendar := case p_provider when 'google_meet' then 'google' else 'microsoft' end::calendar_provider;
  select c.id into v_connection
    from interview_participant p
    join calendar_connection c on c.org_id = p.org_id and c.user_id = p.user_id
   where p.interview_id = p_interview and c.provider = v_calendar
     and c.can_write and c.status <> 'revoked'
   order by (p.user_id = p_prefer) desc, p.user_id
   limit 1;
  if v_connection is null then
    raise exception '%', case p_provider
      when 'google_meet' then 'Nobody on the panel has connected a Google calendar that ATS may add events to, so a Google Meet link cannot be made. Connect one under Integrations → Calendar, or paste a link instead.'
      else 'Nobody on the panel has connected a Microsoft 365 calendar that ATS may add events to, so a Teams link cannot be made. Connect one under Integrations → Calendar, or paste a link instead.'
    end using errcode = 'check_violation';
  end if;
  if v.meeting_provider = p_provider and v.meeting_connection_id = v_connection then
    return;
  end if;
  update interview set meeting_provider = p_provider, meeting_connection_id = v_connection,
    meeting_requested_at = now(), meeting_error = null,
    video_url = case when v.meeting_provider is not null then null else video_url end
   where id = p_interview;
  perform calendar_event_enqueue(p_interview);
end $$;

-- Zoom work for the worker: meetings to make or move, and meetings to delete.
create function claim_zoom_work(p_limit integer default 50)
returns table (
  kind text, id uuid, org_id uuid, meeting_id text, title text,
  scheduled_start timestamptz, scheduled_end timestamptz, timezone text,
  account_id text, client_id text, secret_sealed text
)
language sql security definer set search_path = public, pg_temp as $$
  with due as (
    select i.id from interview i
     where i.meeting_provider = 'zoom' and i.status not in ('cancelled', 'completed', 'no_show')
       and i.scheduled_start is not null
       and coalesce(i.zoom_next_attempt_at, '-infinity') <= now()
       and (i.zoom_meeting_id is null and i.meeting_error is null
            or i.zoom_meeting_id is not null
               and (i.zoom_synced_start is distinct from i.scheduled_start
                    or i.zoom_synced_end is distinct from i.scheduled_end
                    or i.zoom_synced_title is distinct from i.title))
     order by i.zoom_next_attempt_at nulls first, i.id
     limit greatest(1, least(p_limit, 200))
     for update of i skip locked
  ), touched as (
    update interview i set zoom_attempts = i.zoom_attempts + 1,
      zoom_next_attempt_at = now() + interval '5 minutes'
      from due where i.id = due.id
    returning i.*
  )
  select 'upsert', t.id, t.org_id, t.zoom_meeting_id, t.title, t.scheduled_start,
         t.scheduled_end, t.timezone, s.zoom_account_id, s.zoom_client_id, s.zoom_secret_sealed
    from touched t join video_meeting_setting s on s.org_id = t.org_id
   where s.zoom_client_id is not null
  union all
  select 'delete', r.id, r.org_id, r.meeting_id, null, null, null, null,
         s.zoom_account_id, s.zoom_client_id, s.zoom_secret_sealed
    from zoom_meeting_removal r join video_meeting_setting s on s.org_id = r.org_id
   where r.next_attempt_at <= now() and s.zoom_client_id is not null
     and r.id in (select q.id from zoom_meeting_removal q where q.next_attempt_at <= now()
                   order by q.next_attempt_at limit greatest(1, least(p_limit, 200))
                   for update skip locked);
$$;

-- What the worker's call to Zoom brought back. A failure is retried with
-- growing gaps; after the eighth the interview says why there is no link.
create function finish_zoom_work(
  p_kind text, p_id uuid, p_ok boolean, p_meeting_id text, p_join_url text,
  p_error text, p_start timestamptz, p_end timestamptz, p_title text
) returns void language plpgsql security definer set search_path = public, pg_temp as $$
declare
  v_attempts integer;
  v_org uuid;
begin
  if p_kind = 'delete' then
    if p_ok then
      delete from zoom_meeting_removal where id = p_id;
    else
      update zoom_meeting_removal set attempts = attempts + 1, last_error = left(p_error, 300),
        next_attempt_at = now() + least(attempts + 1, 8) * interval '1 hour'
       where id = p_id;
      -- Eight tries is plenty; a meeting nobody can delete is not worth more.
      delete from zoom_meeting_removal where id = p_id and attempts >= 8;
    end if;
    return;
  end if;
  if p_ok then
    update interview set zoom_meeting_id = p_meeting_id,
      video_url = coalesce(p_join_url, video_url), zoom_join_url = coalesce(p_join_url, zoom_join_url),
      meeting_error = null,
      zoom_synced_start = p_start, zoom_synced_end = p_end, zoom_synced_title = p_title,
      zoom_attempts = 0, zoom_next_attempt_at = null
     where id = p_id and meeting_provider = 'zoom'
    returning org_id into v_org;
    if v_org is not null then
      update video_meeting_setting set zoom_status = 'ok', zoom_last_error = null
       where org_id = v_org and zoom_status <> 'ok';
    end if;
  else
    update interview set
      zoom_next_attempt_at = now() + (array[interval '1 minute', interval '5 minutes',
        interval '15 minutes', interval '1 hour', interval '3 hours', interval '6 hours',
        interval '12 hours', interval '24 hours'])[least(zoom_attempts, 8)],
      meeting_error = case when zoom_attempts >= 3 and video_url is null
                           then left(p_error, 300) else meeting_error end
     where id = p_id
    returning zoom_attempts, org_id into v_attempts, v_org;
    update video_meeting_setting set zoom_status = 'error', zoom_last_error = left(p_error, 300)
     where org_id = v_org;
  end if;
end $$;

revoke all on function claim_zoom_work(integer),
  finish_zoom_work(text, uuid, boolean, text, text, text, timestamptz, timestamptz, text)
  from public;
grant execute on function claim_zoom_work(integer),
  finish_zoom_work(text, uuid, boolean, text, text, text, timestamptz, timestamptz, text)
  to ats_app;

-- What anyone scheduling may choose from, without reading the settings row.
create function meeting_options()
returns table (zoom boolean, jitsi_base_url text)
language sql stable security definer set search_path = public, pg_temp as $$
  select coalesce((select s.zoom_client_id is not null from video_meeting_setting s
                    where s.org_id = current_org_id()), false),
         coalesce((select s.jitsi_base_url from video_meeting_setting s
                    where s.org_id = current_org_id()), 'https://meet.jit.si');
$$;
revoke all on function meeting_options() from public;
grant execute on function meeting_options() to ats_app;
