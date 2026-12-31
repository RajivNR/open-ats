-- Audio and video an interviewer records during an interview.
--
-- Two kinds. A memo is the interviewer's own voice or face between questions,
-- the spoken counterpart of interview_note. A recording of the interview itself
-- captures the candidate too, so it needs the candidate's consent first: an
-- interviewer reads a statement aloud and records the answer, which lands in
-- the append-only consent_record log with the interview it covers. Withdrawing
-- that consent deletes every recording of the interview, whoever made it.
--
-- Like notes, recordings are private to the person who made them. Every
-- recording carries an expiry and the worker deletes it then; erasing the
-- candidate deletes it at once. The bytes live in object storage in chunks of
-- a few seconds each, uploaded while the recording runs, so a closed tab or a
-- crashed browser loses seconds rather than the interview.

-- The value is used only inside function bodies and by later transactions:
-- PostgreSQL refuses to read a new enum value in the transaction that added it.
alter type consent_purpose add value if not exists 'interview_recording';

create table interview_recording (
  id               uuid primary key default uuid_generate_v7(),
  org_id           uuid not null references organization(id) on delete cascade,
  interview_id     uuid not null references interview(id) on delete cascade,
  author_id        uuid not null references app_user(id) on delete cascade,
  kind             text not null check (kind in ('memo', 'interview')),
  -- microphone: audio only. camera: camera and microphone. call: a shared
  -- browser tab, the video call, with its sound and the interviewer's mic.
  source           text not null check (source in ('microphone', 'camera', 'call')),
  content_type     text not null check (
    content_type ~ '^(audio|video)/(webm|mp4|ogg)(;[ a-z0-9=.,"-]*)?$' and length(content_type) <= 120),
  -- The consent row a recording of the interview was made under. Memos have none.
  consent_id       uuid references consent_record(id) on delete cascade,
  status           text not null default 'recording' check (status in ('recording', 'ready')),
  size_bytes       bigint not null default 0 check (size_bytes >= 0),
  duration_seconds integer check (duration_seconds >= 0),
  created_at       timestamptz not null default now(),
  finished_at      timestamptz,
  expires_at       timestamptz not null,
  check ((kind = 'interview') = (consent_id is not null)),
  check (kind = 'interview' or source <> 'call')
);
create index on interview_recording (interview_id, author_id, created_at);
create index on interview_recording (expires_at);

create table interview_recording_part (
  recording_id uuid not null references interview_recording(id) on delete cascade,
  org_id       uuid not null references organization(id) on delete cascade,
  seq          integer not null check (seq between 0 and 1999),
  storage_key  text not null unique,
  size_bytes   integer not null check (size_bytes > 0),
  created_at   timestamptz not null default now(),
  primary key (recording_id, seq)
);

alter table interview_recording enable row level security;
alter table interview_recording force row level security;
create policy tenant_isolation on interview_recording
  using (org_id = current_org_id()) with check (org_id = current_org_id());
create policy interview_recording_read on interview_recording as restrictive for select using (
  author_id = current_user_id()
  and exists (
    select 1 from interview i
    join application a on a.id = i.application_id
    join interview_participant p on p.interview_id = i.id
    where i.id = interview_recording.interview_id
      and p.user_id = current_user_id() and can_view_job(a.job_id)
  )
);
create policy interview_recording_insert on interview_recording as restrictive for insert with check (
  author_id = current_user_id()
  and exists (
    select 1 from interview i
    join application a on a.id = i.application_id
    join interview_participant p on p.interview_id = i.id
    where i.id = interview_recording.interview_id
      and p.user_id = current_user_id() and can_view_job(a.job_id)
  )
);
create policy interview_recording_update on interview_recording as restrictive for update
  using (author_id = current_user_id()) with check (author_id = current_user_id());
-- The author may delete their own; erasure, expiry and a withdrawn consent
-- delete anyone's, in a privileged transaction with this flag.
create policy interview_recording_delete on interview_recording as restrictive for delete
  using (author_id = current_user_id() or current_setting('ats.erasure', true) = 'on');
grant select, insert, update, delete on interview_recording to ats_app;

alter table interview_recording_part enable row level security;
alter table interview_recording_part force row level security;
create policy tenant_isolation on interview_recording_part
  using (org_id = current_org_id()) with check (org_id = current_org_id());
-- Parts follow the recording: visible where it is, added only while it runs.
create policy interview_recording_part_read on interview_recording_part as restrictive for select
  using (exists (select 1 from interview_recording r where r.id = recording_id));
create policy interview_recording_part_insert on interview_recording_part as restrictive for insert
  with check (exists (select 1 from interview_recording r
                       where r.id = recording_id and r.status = 'recording'));
create policy interview_recording_part_update on interview_recording_part as restrictive for update
  using (exists (select 1 from interview_recording r
                  where r.id = recording_id and r.status = 'recording'))
  with check (exists (select 1 from interview_recording r
                       where r.id = recording_id and r.status = 'recording'));
-- Deleted only with their recording, by cascade.
grant select, insert, update on interview_recording_part to ats_app;

create trigger product_audit after insert or update or delete on interview_recording
  for each row execute function audit_product_change();

-- A deleted part leaves its bytes behind until the worker removes them, after
-- the deletion has committed (see storage_purge in 0041). When the whole
-- organization is going, there is nothing left to queue against.
create function queue_recording_part_purge() returns trigger
language plpgsql security definer set search_path = public, pg_temp as $$
begin
  if exists (select 1 from organization where id = old.org_id) then
    insert into storage_purge (org_id, storage_key) values (old.org_id, old.storage_key);
  end if;
  return old;
end $$;
revoke all on function queue_recording_part_purge() from public;
create trigger interview_recording_part_purge after delete on interview_recording_part
  for each row execute function queue_recording_part_purge();

-- ---------------------------------------------------------------------------
-- Consent to record an interview
-- ---------------------------------------------------------------------------

-- The latest consent row for this interview, granted or not. Interviewers
-- cannot read a candidate's consent history (consent_read in 0041), so this
-- answers only the one question they need, and only for their own panel.
create function interview_recording_consent(p_interview uuid)
returns table (consent_id uuid, granted boolean, occurred_at timestamptz)
language plpgsql stable security definer set search_path = public, pg_temp as $$
begin
  if not exists (
    select 1 from interview i
      join application a on a.id = i.application_id
      join interview_participant p on p.interview_id = i.id
     where i.id = p_interview and i.org_id = current_org_id()
       and p.user_id = current_user_id() and can_view_job(a.job_id)
  ) then
    return;
  end if;
  return query
    select r.id, r.granted, r.occurred_at
      from consent_record r
      join interview i on i.id = p_interview
      join application a on a.id = i.application_id
     where r.candidate_id = a.candidate_id
       and r.purpose = 'interview_recording'
       and r.evidence->>'interview_id' = p_interview::text
     order by r.occurred_at desc, r.id desc
     limit 1;
end $$;

-- An interviewer records the candidate's answer. Recording it as withdrawn
-- deletes every recording of the interview at once, the other panelists'
-- included: the candidate asked for the recording to stop, not for one copy.
create function record_interview_recording_consent(
  p_interview uuid, p_granted boolean, p_statement text, p_ip inet, p_user_agent text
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

  insert into consent_record (org_id, candidate_id, purpose, granted, captured_via,
                              ip_address, user_agent, evidence)
  values (v_org, v_candidate, 'interview_recording', p_granted, 'interviewer_attestation',
          p_ip, left(p_user_agent, 500),
          jsonb_build_object('interview_id', p_interview, 'recorded_by', current_user_id(),
                             'statement', left(coalesce(p_statement, ''), 2000)))
  returning id into v_id;

  if not p_granted then
    perform set_config('ats.erasure', 'on', true);
    delete from interview_recording where interview_id = p_interview and kind = 'interview';
    perform set_config('ats.erasure', '', true);
  end if;
  return v_id;
end $$;

-- ---------------------------------------------------------------------------
-- Expiry and erasure
-- ---------------------------------------------------------------------------

create function expire_interview_recordings(p_limit integer default 500) returns integer
language plpgsql security definer set search_path = public, pg_temp as $$
declare
  v_prev_org text := current_setting('ats.org_id', true);
  v_org      uuid;
  n          integer;
  total      integer := 0;
begin
  perform set_config('ats.erasure', 'on', true);
  for v_org in select distinct r.org_id from interview_recording r where r.expires_at <= now() loop
    perform set_config('ats.org_id', v_org::text, true);
    delete from interview_recording where id in (
      select id from interview_recording
       where org_id = v_org and expires_at <= now()
       order by expires_at limit greatest(1, least(p_limit, 5000)));
    get diagnostics n = row_count;
    total := total + n;
  end loop;
  perform set_config('ats.erasure', '', true);
  perform set_config('ats.org_id', coalesce(v_prev_org, ''), true);
  return total;
end $$;

-- The candidate erasure routine sets redacted_at once the shared record is
-- cleared; recordings go in the same transaction, as interview notes do (0088).
create function erase_interview_recordings_on_candidate_redaction() returns trigger
language plpgsql security definer set search_path = public, pg_temp as $$
begin
  if old.redacted_at is null and new.redacted_at is not null then
    delete from interview_recording r using interview i, application a
     where r.interview_id = i.id and i.application_id = a.id
       and a.candidate_id = new.id;
  end if;
  return new;
end $$;
revoke all on function erase_interview_recordings_on_candidate_redaction() from public;
create trigger candidate_erase_interview_recordings after update of redacted_at on candidate
  for each row execute function erase_interview_recordings_on_candidate_redaction();

revoke all on function interview_recording_consent(uuid),
  record_interview_recording_consent(uuid, boolean, text, inet, text),
  expire_interview_recordings(integer) from public;
grant execute on function interview_recording_consent(uuid),
  record_interview_recording_consent(uuid, boolean, text, inet, text),
  expire_interview_recordings(integer) to ats_app;
