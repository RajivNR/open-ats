-- Written transcripts of interview recordings (0089, 0090).
--
-- A speech-to-text service turns a finished recording into timed lines of
-- text. An administrator chooses the service in the app (transcription_setting)
-- and approves it in the AI register before it runs, and every call is logged as
-- a model_run. The run records what was sent and how it went, never the
-- transcript itself: the log is kept for good, and the transcript must go
-- when its recording does.
--
-- A transcript is part of its recording. It is visible to whoever may play the
-- recording, and it is deleted with it, by expiry, by the author, by a
-- withdrawn consent or by erasing the candidate.
--
-- A recording of the interview is transcribed only when the candidate was
-- told about transcripts before they agreed: the consent log keeps whether the
-- words they agreed to mentioned it. Memos are the interviewer's own voice.

-- Used only by later transactions: the API writes it when an administrator
-- registers a transcription service.
alter type ai_purpose add value if not exists 'transcription';

alter table interview_recording_setting add column transcripts boolean not null default false;

-- The setting in force, now with transcripts. Callers are plpgsql, bound at run time.
drop function recording_setting(uuid);
create function recording_setting(p_org uuid)
returns table (mode text, retention_days integer, panel_sharing boolean, ask_in_invites boolean,
               transcripts boolean)
language plpgsql stable security definer set search_path = public, pg_temp as $$
begin
  return query
    select coalesce(s.mode, 'all'), coalesce(s.retention_days, 30),
           coalesce(s.panel_sharing, false), coalesce(s.ask_in_invites, false),
           coalesce(s.transcripts, false)
      from (select 1) one
      left join interview_recording_setting s on s.org_id = p_org;
end $$;
revoke all on function recording_setting(uuid) from public;
grant execute on function recording_setting(uuid) to ats_app;

-- ---------------------------------------------------------------------------
-- Consent now says whether the candidate was told about transcripts
-- ---------------------------------------------------------------------------

drop function record_interview_recording_consent(uuid, boolean, text, inet, text);
create function record_interview_recording_consent(
  p_interview uuid, p_granted boolean, p_statement text, p_ip inet, p_user_agent text,
  p_transcripts boolean
) returns uuid
language plpgsql security definer set search_path = public, pg_temp as $$
declare
  v_org       uuid;
  v_candidate uuid;
  v_id        uuid;
begin
  select i.org_id, a.candidate_id into v_org, v_candidate
    from interview i
    join application a on a.id = i.application_id
    join candidate c on c.id = a.candidate_id
    join interview_participant p on p.interview_id = i.id
   where i.id = p_interview and i.org_id = current_org_id()
     and p.user_id = current_user_id() and can_view_job(a.job_id)
     and c.redacted_at is null;
  if not found then
    raise exception 'interview % is not on your panel', p_interview using errcode = 'no_data_found';
  end if;
  if p_granted and (select mode from recording_setting(v_org)) <> 'all' then
    raise exception 'Your organization does not record interviews' using errcode = 'check_violation';
  end if;

  insert into consent_record (org_id, candidate_id, purpose, granted, captured_via,
                              ip_address, user_agent, evidence)
  values (v_org, v_candidate, 'interview_recording', p_granted, 'interviewer_attestation',
          p_ip, left(p_user_agent, 500),
          jsonb_build_object('interview_id', p_interview, 'recorded_by', current_user_id(),
                             'statement', left(coalesce(p_statement, ''), 2000),
                             'transcripts', p_granted and coalesce(p_transcripts, false)))
  returning id into v_id;

  if not p_granted then
    perform set_config('ats.erasure', 'on', true);
    delete from interview_recording where interview_id = p_interview and kind = 'interview';
    perform set_config('ats.erasure', '', true);
  end if;
  return v_id;
end $$;

drop function portal_recording_consent(text, uuid, boolean, text, inet, text);
create function portal_recording_consent(
  p_session_hash text, p_interview uuid, p_granted boolean, p_statement text,
  p_ip inet, p_user_agent text, p_transcripts boolean
) returns void
language plpgsql security definer set search_path = public, pg_temp as $$
declare
  s           record;
  v_org       uuid;
  v_candidate uuid;
begin
  select * into s from portal_session_for(p_session_hash);
  if not portal_admit('recording:' || s.org_id || ':' || lower(s.email::text), 20) then
    raise exception 'You have answered a lot just now. Try again shortly'
      using errcode = 'too_many_rows';
  end if;
  select i.org_id, a.candidate_id into v_org, v_candidate
    from interview i
    join application a on a.id = i.application_id
   where i.id = p_interview and a.candidate_id = any(s.candidates)
     and i.status in ('scheduled', 'rescheduled', 'completed');
  if not found then
    raise exception 'That interview is not one of yours' using errcode = 'no_data_found';
  end if;
  if p_granted and (select mode from recording_setting(v_org)) <> 'all' then
    raise exception 'This interview will not be recorded' using errcode = 'check_violation';
  end if;

  insert into consent_record (org_id, candidate_id, purpose, granted, captured_via,
                              ip_address, user_agent, evidence)
  values (v_org, v_candidate, 'interview_recording', p_granted, 'candidate_portal',
          p_ip, left(p_user_agent, 500),
          jsonb_build_object('interview_id', p_interview,
                             'statement', left(coalesce(p_statement, ''), 2000),
                             'transcripts', p_granted and coalesce(p_transcripts, false)));

  if not p_granted then
    perform set_config('ats.erasure', 'on', true);
    delete from interview_recording where interview_id = p_interview and kind = 'interview';
    perform set_config('ats.erasure', '', true);
  end if;
end $$;

drop function portal_recording_setting(text);
create function portal_recording_setting(p_session_hash text)
returns table (retention_days integer, panel_sharing boolean, transcripts boolean)
language plpgsql security definer set search_path = public, pg_temp as $$
declare s record;
begin
  select * into s from portal_session_for(p_session_hash);
  return query select r.retention_days, r.panel_sharing, r.transcripts
                 from recording_setting(s.org_id) r;
end $$;

revoke all on function record_interview_recording_consent(uuid, boolean, text, inet, text, boolean),
  portal_recording_consent(text, uuid, boolean, text, inet, text, boolean),
  portal_recording_setting(text) from public;
grant execute on function record_interview_recording_consent(uuid, boolean, text, inet, text, boolean),
  portal_recording_consent(text, uuid, boolean, text, inet, text, boolean),
  portal_recording_setting(text) to ats_app;

-- The portal shows the candidate whether transcripts are part of the question.
create or replace function portal_overview(p_session_hash text) returns jsonb
language plpgsql security definer set search_path = public, pg_temp as $$
declare
  v_base    jsonb;
  v_setting record;
begin
  v_base := portal_overview_before_recording(p_session_hash);
  select * into v_setting from recording_setting(current_org_id());
  return v_base || jsonb_build_object('interviews', coalesce((
    select jsonb_agg(item.value || jsonb_build_object('recording', (
             select case when answer.granted is null
                              and (v_setting.mode <> 'all'
                                   or not (v_setting.ask_in_invites or exists (
                                     select 1 from interview_recording_request q
                                      where q.interview_id = (item.value->>'interview_id')::uuid)))
                         then null
                         else jsonb_build_object(
                           'asked', v_setting.mode = 'all',
                           'granted', answer.granted,
                           'answered_at', answer.occurred_at,
                           'retention_days', v_setting.retention_days,
                           'panel_sharing', v_setting.panel_sharing,
                           'transcripts', v_setting.transcripts) end
               from (select (select r.granted from consent_record r
                              where r.purpose = 'interview_recording'
                                and r.evidence->>'interview_id' = item.value->>'interview_id'
                              order by r.occurred_at desc, r.id desc limit 1) as granted,
                            (select r.occurred_at from consent_record r
                              where r.purpose = 'interview_recording'
                                and r.evidence->>'interview_id' = item.value->>'interview_id'
                              order by r.occurred_at desc, r.id desc limit 1) as occurred_at
                    ) answer))
           order by item.ordinality)
      from jsonb_array_elements(v_base->'interviews') with ordinality item), '[]'::jsonb));
end $$;

-- ---------------------------------------------------------------------------
-- A small sound-only copy, for the transcript
-- ---------------------------------------------------------------------------

-- A video's pictures make it far larger than a speech-to-text service takes in
-- one request (25 MB at OpenAI: about three minutes of interview video). While
-- recording video, the browser also records the sound alone at a low bit rate,
-- about 14 MB an hour, as a second track of parts. That is what is
-- transcribed, so no server needs ffmpeg to take the sound out. It is never
-- played, counts toward no size shown, and goes with its recording.
alter table interview_recording
  add column sound_content_type text check (
    sound_content_type is null
    or (sound_content_type ~ '^audio/(webm|mp4|ogg)(;[ a-z0-9=.,"-]*)?$'
        and length(sound_content_type) <= 120)),
  -- Set when the recording finishes with every part of its sound copy uploaded.
  add column sound_complete boolean not null default false;

alter table interview_recording_part
  add column track text not null default 'media' check (track in ('media', 'sound'));
alter table interview_recording_part drop constraint interview_recording_part_pkey;
alter table interview_recording_part add primary key (recording_id, track, seq);

-- ---------------------------------------------------------------------------
-- The speech-to-text service an organization chose
-- ---------------------------------------------------------------------------

-- Set up by an administrator under Settings, Interview recording: OpenAI, or a
-- service of their own that answers the same request, a Whisper server on
-- their own machine say. The key is write-only, sealed before it arrives
-- (ats.core.transcription) and never read back. A server that names its own
-- service (TRANSCRIPTION_URL) uses that for every organization instead.
create table transcription_setting (
  org_id          uuid primary key references organization(id) on delete cascade,
  provider        text not null default 'openai' check (provider in ('openai', 'custom')),
  url             text check (url is null or (url ~ '^https?://[^\s]+$' and length(url) <= 300)),
  model           text not null default 'whisper-1'
                  check (model ~ '^[A-Za-z0-9][A-Za-z0-9._:/-]{0,99}$'),
  api_key_sealed  text,
  has_api_key     boolean generated always as (api_key_sealed is not null) stored,
  last_test_at    timestamptz,
  last_test_ok    boolean,
  last_test_error text check (last_test_error is null or length(last_test_error) <= 500),
  updated_by      uuid references app_user(id) on delete set null,
  updated_at      timestamptz not null default now(),
  constraint transcription_setting_url check (provider = 'openai' or url is not null)
);
alter table transcription_setting enable row level security;
alter table transcription_setting force row level security;
create policy tenant_isolation on transcription_setting
  using (org_id = current_org_id()) with check (org_id = current_org_id());
create policy transcription_setting_admin_insert on transcription_setting as restrictive for insert
  with check (is_org_admin());
create policy transcription_setting_admin_update on transcription_setting as restrictive for update
  using (is_org_admin()) with check (is_org_admin());
create policy transcription_setting_admin_delete on transcription_setting as restrictive for delete
  using (is_org_admin());
-- Everything but the key is readable, so any member's screen can say whether
-- transcripts can be made; the key is written, never read.
grant select (org_id, provider, url, model, has_api_key, last_test_at, last_test_ok,
              last_test_error, updated_by, updated_at)
  on transcription_setting to ats_app;
grant insert, update, delete on transcription_setting to ats_app;
create trigger product_audit after insert or update on transcription_setting
  for each row execute function audit_product_change();

-- What calling the service needs, key included, still sealed. For the worker,
-- which has no person behind it, or for an administrator of that organization.
create function transcription_service(p_org uuid)
returns table (provider text, url text, model text, api_key_sealed text)
language plpgsql stable security definer set search_path = public, pg_temp as $$
#variable_conflict use_column
begin
  if current_user_id() is not null and not (p_org = current_org_id() and is_org_admin()) then
    raise exception 'Only an administrator of that organization reads its transcription service'
      using errcode = 'insufficient_privilege';
  end if;
  return query
    select s.provider, s.url, s.model, s.api_key_sealed
      from transcription_setting s where s.org_id = p_org;
end $$;
revoke all on function transcription_service(uuid) from public;
grant execute on function transcription_service(uuid) to ats_app;

-- ---------------------------------------------------------------------------
-- Transcripts
-- ---------------------------------------------------------------------------

create table interview_recording_transcript (
  recording_id    uuid primary key references interview_recording(id) on delete cascade,
  org_id          uuid not null references organization(id) on delete cascade,
  -- queued: waiting for the worker. working: being transcribed. done, or
  -- failed with the reason; a failure worth retrying goes back to queued.
  status          text not null default 'queued'
                  check (status in ('queued', 'working', 'done', 'failed')),
  attempts        integer not null default 0,
  queued_at       timestamptz not null default now(),
  next_attempt_at timestamptz not null default now(),
  started_at      timestamptz,
  finished_at     timestamptz,
  language        text check (length(language) <= 40),
  -- [{"start": seconds, "end": seconds, "text": "..."}], in time order.
  segments        jsonb not null default '[]' check (jsonb_typeof(segments) = 'array'),
  error           text check (length(error) <= 1000),
  model_run_id    uuid references model_run(id) on delete set null
);
create index on interview_recording_transcript (status, next_attempt_at);

alter table interview_recording_transcript enable row level security;
alter table interview_recording_transcript force row level security;
create policy tenant_isolation on interview_recording_transcript
  using (org_id = current_org_id()) with check (org_id = current_org_id());
-- Visible exactly where its recording is: to the author, and to the panel once shared.
create policy interview_recording_transcript_read on interview_recording_transcript
  as restrictive for select
  using (exists (select 1 from interview_recording r where r.id = recording_id));
-- Written only by the functions below.
grant select on interview_recording_transcript to ats_app;

-- Whether a recording may be transcribed: the organization makes transcripts,
-- and for a recording of the interview, the candidate was told so.
create function recording_transcribable(p_recording uuid) returns text
language plpgsql stable security definer set search_path = public, pg_temp as $$
declare
  r       record;
begin
  select rec.org_id, rec.kind, c.evidence into r
    from interview_recording rec
    left join consent_record c on c.id = rec.consent_id
   where rec.id = p_recording and rec.org_id = current_org_id();
  if not found then
    return 'No such recording';
  end if;
  if not (select transcripts from recording_setting(r.org_id)) then
    return 'Your organization does not make transcripts';
  end if;
  if r.kind = 'interview' and coalesce((r.evidence->>'transcripts')::boolean, false) is not true then
    return 'The candidate agreed to this recording before being told about transcripts';
  end if;
  return null;
end $$;
revoke all on function recording_transcribable(uuid) from public;
grant execute on function recording_transcribable(uuid) to ats_app;

-- A recording that finishes is queued for a transcript when it may have one.
create function queue_recording_transcript() returns trigger
language plpgsql security definer set search_path = public, pg_temp as $$
begin
  if old.status = 'recording' and new.status = 'ready'
     and recording_transcribable(new.id) is null then
    insert into interview_recording_transcript (recording_id, org_id)
    values (new.id, new.org_id) on conflict (recording_id) do nothing;
  end if;
  return new;
end $$;
revoke all on function queue_recording_transcript() from public;
create trigger interview_recording_transcript_queue after update of status on interview_recording
  for each row execute function queue_recording_transcript();

-- The author asks for one: for a recording made before transcripts were on,
-- or again after a failure. Returns the transcript's status.
create function request_recording_transcript(p_recording uuid) returns text
language plpgsql security definer set search_path = public, pg_temp as $$
declare
  v_org    uuid;
  v_reason text;
  v_status text;
begin
  select org_id into v_org from interview_recording
   where id = p_recording and org_id = current_org_id()
     and author_id = current_user_id() and status = 'ready';
  if not found then
    raise exception 'No such finished recording of yours' using errcode = 'no_data_found';
  end if;
  v_reason := recording_transcribable(p_recording);
  if v_reason is not null then
    raise exception '%', v_reason using errcode = 'check_violation';
  end if;
  insert into interview_recording_transcript (recording_id, org_id)
  values (p_recording, v_org)
  on conflict (recording_id) do update
     set status = 'queued', attempts = 0, error = null, queued_at = now(),
         next_attempt_at = now(), started_at = null, finished_at = null
   where interview_recording_transcript.status = 'failed';
  select status into v_status from interview_recording_transcript where recording_id = p_recording;
  return v_status;
end $$;
revoke all on function request_recording_transcript(uuid) from public;
grant execute on function request_recording_transcript(uuid) to ats_app;

-- ---------------------------------------------------------------------------
-- The worker's side
-- ---------------------------------------------------------------------------

-- Transcripts waiting, and those whose worker stopped part way through.
create function transcripts_due(p_limit integer) returns table (recording_id uuid, org_id uuid)
language sql stable security definer set search_path = public, pg_temp as $$
  select t.recording_id, t.org_id from interview_recording_transcript t
   where (t.status = 'queued' and t.next_attempt_at <= now())
      or (t.status = 'working' and t.started_at < now() - interval '1 hour')
   order by t.next_attempt_at
   limit greatest(1, least(p_limit, 100));
$$;

-- Take one to transcribe. Nothing comes back when another worker has it, the
-- organization stopped making transcripts (the request goes), or no approved
-- register entry covers the service it uses (it fails, saying so).
-- The sound copy is sent when the recording has a complete one, else the
-- recording itself.
create function claim_recording_transcript(p_recording uuid, p_key text, p_version text)
returns table (org_id uuid, kind text, content_type text, duration_seconds integer,
               storage_keys text[], ai_model_id uuid, sound_copy boolean)
language plpgsql security definer set search_path = public, pg_temp as $$
declare
  t       interview_recording_transcript;
  rec     interview_recording;
  v_model uuid;
begin
  select * into t from interview_recording_transcript x
   where x.recording_id = p_recording
     and ((x.status = 'queued' and x.next_attempt_at <= now())
          or (x.status = 'working' and x.started_at < now() - interval '1 hour'))
   for update skip locked;
  if not found then return; end if;
  perform set_config('ats.org_id', t.org_id::text, true);

  select * into rec from interview_recording r where r.id = p_recording;
  if recording_transcribable(p_recording) is not null then
    delete from interview_recording_transcript x where x.recording_id = p_recording;
    return;
  end if;
  select m.id into v_model from ai_model m
   where m.org_id = t.org_id and m.key = p_key and m.version = p_version
     and m.purpose = 'transcription' and m.is_active;
  if v_model is null then
    update interview_recording_transcript x
       set status = 'failed', finished_at = now(),
           error = format('No approved AI register entry for %s %s. An administrator approves '
                          'it under Settings, Interview recording, Transcripts, then tries again.',
                          p_key, p_version)
     where x.recording_id = p_recording;
    return;
  end if;

  update interview_recording_transcript x
     set status = 'working', attempts = x.attempts + 1, started_at = now(), finished_at = null
   where x.recording_id = p_recording;
  return query
    select rec.org_id, rec.kind,
           case when rec.sound_complete then rec.sound_content_type else rec.content_type end,
           rec.duration_seconds,
           array(select p.storage_key from interview_recording_part p
                  where p.recording_id = p_recording
                    and p.track = case when rec.sound_complete then 'sound' else 'media' end
                  order by p.seq),
           v_model, rec.sound_complete;
end $$;

-- What came back. The call is logged as a model run whatever happened; the
-- transcript itself is kept only on the transcript row, which goes with the
-- recording. A failure worth retrying is queued again, up to three attempts.
create function finish_recording_transcript(
  p_recording uuid, p_ai_model uuid, p_ok boolean, p_retry boolean, p_language text,
  p_segments jsonb, p_error text, p_snapshot jsonb, p_output jsonb, p_latency_ms integer
) returns void
language plpgsql security definer set search_path = public, pg_temp as $$
declare
  v_org         uuid;
  v_application uuid;
  v_candidate   uuid;
  v_run         uuid;
  v_attempts    integer;
begin
  select m.org_id into v_org from ai_model m where m.id = p_ai_model;
  if v_org is null then
    raise exception 'no such register entry %', p_ai_model using errcode = 'no_data_found';
  end if;
  perform set_config('ats.org_id', v_org::text, true);
  select a.id, a.candidate_id into v_application, v_candidate
    from interview_recording r
    join interview i on i.id = r.interview_id
    join application a on a.id = i.application_id
   where r.id = p_recording and r.org_id = v_org;

  insert into model_run (org_id, ai_model_id, application_id, candidate_id, status,
                         input_snapshot, output, status_reason, finished_at, latency_ms,
                         started_at)
  values (v_org, p_ai_model, v_application, v_candidate,
          case when p_ok then 'succeeded' else 'failed' end::model_run_status,
          p_snapshot, p_output, left(p_error, 1000), now(), p_latency_ms,
          now() - make_interval(secs => coalesce(p_latency_ms, 0) / 1000.0::double precision))
  returning id into v_run;

  -- The recording may have gone while it was being transcribed.
  select attempts into v_attempts from interview_recording_transcript
   where recording_id = p_recording and org_id = v_org;
  if not found then return; end if;
  if p_ok then
    update interview_recording_transcript
       set status = 'done', finished_at = now(), error = null, model_run_id = v_run,
           language = left(p_language, 40), segments = coalesce(p_segments, '[]')
     where recording_id = p_recording;
  elsif p_retry and v_attempts < 3 then
    update interview_recording_transcript
       set status = 'queued', error = left(p_error, 1000), model_run_id = v_run,
           next_attempt_at = now() + make_interval(mins => 5 * v_attempts)
     where recording_id = p_recording;
  else
    update interview_recording_transcript
       set status = 'failed', finished_at = now(), error = left(p_error, 1000),
           model_run_id = v_run
     where recording_id = p_recording;
  end if;
end $$;

revoke all on function transcripts_due(integer),
  claim_recording_transcript(uuid, text, text),
  finish_recording_transcript(uuid, uuid, boolean, boolean, text, jsonb, text, jsonb, jsonb, integer)
  from public;
grant execute on function transcripts_due(integer),
  claim_recording_transcript(uuid, text, text),
  finish_recording_transcript(uuid, uuid, boolean, boolean, text, jsonb, text, jsonb, jsonb, integer)
  to ats_app;
