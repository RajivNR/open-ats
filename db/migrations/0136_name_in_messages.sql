-- 0136_name_in_messages.sql
-- The product is called openATS. Four functions still said "ATS" in a message
-- a person reads: the webhook test event, the site address check, the reason a
-- video link cannot be made, and the note on a signing request that ends when
-- its letter is answered here. Each is redefined exactly as it stood, with only
-- that wording changed; grants and triggers carry over. Notes already stored on
-- past signing requests keep the wording they were written with.

-- From 0044_integrations.sql.
create or replace function webhook_ping(p_endpoint uuid) returns integer
language plpgsql security definer set search_path = public, pg_temp as $$
begin
  if not is_org_admin() then
    raise exception 'Only an owner or administrator can test webhooks'
      using errcode = 'insufficient_privilege';
  end if;
  if not exists (select 1 from webhook_endpoint where id = p_endpoint and org_id = current_org_id()) then
    raise exception 'webhook endpoint % does not exist', p_endpoint using errcode = 'no_data_found';
  end if;
  return webhook_emit(current_org_id(), 'ping', jsonb_build_object('message', 'Test event from openATS'),
                      now(), p_endpoint);
end $$;

-- From 0081_email_setup_in_app.sql.
create or replace function set_site_address(p_url text) returns text
language plpgsql security definer
set search_path = public, pg_temp
as $$
declare
  v_url text := rtrim(btrim(coalesce(p_url, '')), '/');
begin
  if not is_org_admin() then
    raise exception 'Only owners and administrators set the site address'
      using errcode = 'insufficient_privilege';
  end if;
  if exists (select 1 from organization where id <> current_org_id()) then
    raise exception 'This server hosts more than one organization, so whoever runs it sets its address (PUBLIC_BASE_URL)'
      using errcode = 'insufficient_privilege';
  end if;
  if v_url !~ '^https?://[A-Za-z0-9.-]+(:[0-9]{1,5})?(/[^\s]*)?$' or length(v_url) > 300 then
    raise exception 'Enter the address people reach openATS at, such as https://ats.example.com'
      using errcode = 'check_violation';
  end if;
  insert into installation_setting (key, value, updated_by) values ('site_address', v_url, current_user_id())
  on conflict (key) do update set value = excluded.value, updated_by = excluded.updated_by,
                                  updated_at = now();
  return v_url;
end;
$$;

-- From 0117_zoom_jitsi_meetings.sql.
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
      when 'google_meet' then 'Nobody on the panel has connected a Google calendar that openATS may add events to, so a Google Meet link cannot be made. Connect one under Integrations → Calendar, or paste a link instead.'
      else 'Nobody on the panel has connected a Microsoft 365 calendar that openATS may add events to, so a Teams link cannot be made. Connect one under Integrations → Calendar, or paste a link instead.'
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

-- From 0123_docuseal_signing.sql.
create or replace function offer_esign_settled() returns trigger
language plpgsql security definer set search_path = public, pg_temp as $$
begin
  update offer_letter_esign set status = 'failed', error = 'The letter was answered or withdrawn in openATS.'
   where letter_id = new.id and status = 'pending' and new.status in ('void', 'declined');
  return null;
end $$;
