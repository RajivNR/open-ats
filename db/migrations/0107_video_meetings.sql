-- Video meeting links made for an interview: Google Meet or Microsoft Teams.
--
-- Whoever schedules an interview can ask for a meeting instead of pasting a
-- link. One person on the panel whose connected calendar can write events
-- (0049) hosts it: the scheduler when they are on the panel, otherwise the
-- first panel member with the right kind of calendar. Their private calendar
-- event is written with a meeting attached, and the join link the provider
-- returns becomes the interview's video_url, which the invitations, the
-- candidate portal and everyone's calendar events already show.
--
-- Invitations wait for the link, for up to 15 minutes, so the candidate's first
-- email has it. After that they go without it, and the interview says what
-- went wrong.

alter table interview
  add column meeting_provider text check (meeting_provider in ('google_meet', 'teams')),
  add column meeting_connection_id uuid references calendar_connection(id) on delete set null,
  add column meeting_requested_at timestamptz,
  add column meeting_error text check (meeting_error is null or length(meeting_error) <= 300);

-- Ask for a meeting on an interview, or with null stop asking. Picks the host
-- from the panel; refuses when nobody on it can host this kind of meeting.
create function request_interview_meeting(p_interview uuid, p_provider text, p_prefer uuid)
returns void language plpgsql security definer set search_path = public, pg_temp as $$
declare
  v interview;
  v_connection uuid;
  v_calendar calendar_provider;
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
  if p_provider not in ('google_meet', 'teams') then
    raise exception 'Unknown meeting provider %', p_provider using errcode = 'check_violation';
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
  -- Same provider and host: the meeting already made stays.
  if v.meeting_provider = p_provider and v.meeting_connection_id = v_connection then
    return;
  end if;
  update interview set meeting_provider = p_provider, meeting_connection_id = v_connection,
    meeting_requested_at = now(), meeting_error = null,
    -- A link from another provider or host would be stale.
    video_url = case when v.meeting_provider is not null then null else video_url end
   where id = p_interview;
  perform calendar_event_enqueue(p_interview);
end $$;
revoke all on function request_interview_meeting(uuid, text, uuid) from public;
grant execute on function request_interview_meeting(uuid, text, uuid) to ats_app;

-- The worker's snapshot now says whether this event hosts the meeting.
drop function claim_calendar_event_sync(integer);
create function claim_calendar_event_sync(p_limit integer default 50)
returns table (
  sync_id uuid, org_id uuid, user_id uuid, connection_id uuid, provider text,
  account_email text, can_write boolean, refresh_token_ct text, access_token_ct text,
  access_expires_at timestamptz, action text, remote_event_id text, interview_id uuid,
  title text, candidate_name text, job_title text, scheduled_start timestamptz,
  scheduled_end timestamptz, timezone text, location_text text, video_url text,
  meeting text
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
    i.scheduled_start, i.scheduled_end, i.timezone, i.location_text, i.video_url,
    case when i.meeting_provider is not null and i.meeting_connection_id = s.connection_id
         then i.meeting_provider end;
$$;

-- As before (0049), plus what the host's write brought back: the meeting's
-- join link, or why there is none.
drop function finish_calendar_event_sync(uuid, text, boolean, text, text, boolean);
create function finish_calendar_event_sync(
  p_sync uuid, p_action text, p_ok boolean, p_remote_event_id text, p_error text,
  p_revoked boolean, p_meeting_url text default null, p_meeting_error text default null
) returns void language plpgsql security definer set search_path = public, pg_temp as $$
declare s calendar_event_sync;
begin
  select * into s from calendar_event_sync where id = p_sync for update;
  if not found then return; end if;
  if p_meeting_url is not null or p_meeting_error is not null then
    update interview set
      video_url = coalesce(p_meeting_url, video_url),
      meeting_error = case when p_meeting_url is not null then null else left(p_meeting_error, 300) end
     where id = s.interview_id and meeting_connection_id = s.connection_id
       and (video_url is distinct from coalesce(p_meeting_url, video_url)
            or meeting_error is distinct from
               case when p_meeting_url is not null then null else left(p_meeting_error, 300) end);
  end if;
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
    -- The host's calendar failing means the meeting is not there yet either.
    update interview set meeting_error = left(p_error, 300)
     where id = s.interview_id and meeting_connection_id = s.connection_id and video_url is null;
  end if;
end $$;

revoke all on function claim_calendar_event_sync(integer),
  finish_calendar_event_sync(uuid, text, boolean, text, text, boolean, text, text) from public;
grant execute on function claim_calendar_event_sync(integer),
  finish_calendar_event_sync(uuid, text, boolean, text, text, boolean, text, text) to ats_app;

-- Invitations wait for a meeting link being made, for up to 15 minutes.
create or replace function sendable_interview_invites(p_server_account boolean, p_limit integer)
returns table (id uuid, org_id uuid)
language sql stable security definer
set search_path = public, pg_temp
as $$
  select i.id, i.org_id
    from interview_invite i
   where i.status = 'queued' and i.delivery_started_at is null
     and (p_server_account
          or exists (select 1 from email_setting s where s.org_id = i.org_id and s.enabled))
     and not exists (
       select 1 from interview v
        where v.id = i.interview_id and v.meeting_provider is not null
          and v.video_url is null and v.meeting_error is null
          and v.meeting_requested_at > now() - interval '15 minutes')
   order by i.created_at, i.id
   limit greatest(1, least(p_limit, 1000));
$$;

-- A self-scheduled interview asks for its meeting when the link is sent and
-- gets its time days later, when the candidate books. The wait for the link
-- counts from when the time is set, not from when it was asked for.
create function interview_meeting_timed() returns trigger
language plpgsql as $$
begin
  if new.meeting_provider is not null and new.video_url is null
     and new.scheduled_start is not null
     and new.scheduled_start is distinct from old.scheduled_start then
    new.meeting_requested_at := now();
    new.meeting_error := null;
  end if;
  return new;
end $$;
create trigger interview_meeting_timed before update of scheduled_start on interview
  for each row execute function interview_meeting_timed();
