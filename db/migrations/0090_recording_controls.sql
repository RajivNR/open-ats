-- Interview recording, continued (0089): what administrators decide, what the
-- candidate answers for themselves, and moments marked while recording.
--
-- Administrators choose whether recording is off, memos only, or memos and
-- interviews; how long recordings are kept; whether an interviewer may share
-- a recording with the rest of the panel; and whether invitations ask the
-- candidate about recording. Asking ahead puts the question in the candidate
-- portal, where the candidate's own answer is logged as consent, which is
-- stronger evidence than an interviewer's note of what was said in the room.

create table interview_recording_setting (
  org_id         uuid primary key references organization(id) on delete cascade,
  mode           text not null default 'all' check (mode in ('off', 'memos', 'all')),
  retention_days integer not null default 30 check (retention_days between 1 and 365),
  panel_sharing  boolean not null default false,
  ask_in_invites boolean not null default false,
  updated_by     uuid references app_user(id) on delete set null,
  updated_at     timestamptz not null default now()
);
alter table interview_recording_setting enable row level security;
alter table interview_recording_setting force row level security;
create policy tenant_isolation on interview_recording_setting
  using (org_id = current_org_id()) with check (org_id = current_org_id());
-- Every member reads the setting; administrators change it.
create policy interview_recording_setting_admin_insert on interview_recording_setting
  as restrictive for insert with check (is_org_admin());
create policy interview_recording_setting_admin_update on interview_recording_setting
  as restrictive for update using (is_org_admin()) with check (is_org_admin());
grant select, insert, update on interview_recording_setting to ats_app;
create trigger product_audit after insert or update on interview_recording_setting
  for each row execute function audit_product_change();

-- The setting in force, with the defaults when an organization never saved one.
create function recording_setting(p_org uuid)
returns table (mode text, retention_days integer, panel_sharing boolean, ask_in_invites boolean)
language plpgsql stable security definer set search_path = public, pg_temp as $$
begin
  return query
    select coalesce(s.mode, 'all'), coalesce(s.retention_days, 30),
           coalesce(s.panel_sharing, false), coalesce(s.ask_in_invites, false)
      from (select 1) one
      left join interview_recording_setting s on s.org_id = p_org;
end $$;

-- ---------------------------------------------------------------------------
-- Sharing with the panel
-- ---------------------------------------------------------------------------

alter table interview_recording add column shared_with_panel boolean not null default false;

-- The panel sees what its author shared. Only the author changes or deletes it.
drop policy interview_recording_read on interview_recording;
create policy interview_recording_read on interview_recording as restrictive for select using (
  (author_id = current_user_id() or shared_with_panel)
  and exists (
    select 1 from interview i
    join application a on a.id = i.application_id
    join interview_participant p on p.interview_id = i.id
    where i.id = interview_recording.interview_id
      and p.user_id = current_user_id() and can_view_job(a.job_id)
  )
);
-- Parts already follow the recording's visibility (0089), so a shared
-- recording plays for the panel without another rule.

-- ---------------------------------------------------------------------------
-- Moments marked while recording
-- ---------------------------------------------------------------------------

create table interview_recording_marker (
  id           uuid primary key default uuid_generate_v7(),
  org_id       uuid not null references organization(id) on delete cascade,
  recording_id uuid not null references interview_recording(id) on delete cascade,
  -- Seconds into the recording, pauses left out, as the player counts them.
  at_seconds   integer not null check (at_seconds between 0 and 86400),
  created_at   timestamptz not null default now()
);
create index on interview_recording_marker (recording_id, at_seconds);
alter table interview_recording_marker enable row level security;
alter table interview_recording_marker force row level security;
create policy tenant_isolation on interview_recording_marker
  using (org_id = current_org_id()) with check (org_id = current_org_id());
create policy interview_recording_marker_read on interview_recording_marker as restrictive
  for select using (exists (select 1 from interview_recording r where r.id = recording_id));
create policy interview_recording_marker_insert on interview_recording_marker as restrictive
  for insert with check (exists (select 1 from interview_recording r
                                  where r.id = recording_id and r.author_id = current_user_id()));
grant select, insert on interview_recording_marker to ats_app;

-- ---------------------------------------------------------------------------
-- Asking the candidate ahead
-- ---------------------------------------------------------------------------

create table interview_recording_request (
  interview_id    uuid primary key references interview(id) on delete cascade,
  org_id          uuid not null references organization(id) on delete cascade,
  requested_by    uuid references app_user(id) on delete set null,
  requested_at    timestamptz not null default now(),
  notice_email_id uuid references system_email(id) on delete set null
);
alter table interview_recording_request enable row level security;
alter table interview_recording_request force row level security;
create policy tenant_isolation on interview_recording_request
  using (org_id = current_org_id()) with check (org_id = current_org_id());
-- The panel sees that the candidate was asked; asking goes through the function below.
create policy interview_recording_request_read on interview_recording_request as restrictive
  for select using (exists (
    select 1 from interview i
    join application a on a.id = i.application_id
    join interview_participant p on p.interview_id = i.id
    where i.id = interview_recording_request.interview_id
      and p.user_id = current_user_id() and can_view_job(a.job_id)));
grant select on interview_recording_request to ats_app;

-- A panelist asks; the candidate gets a single-use portal link by email, as a
-- document request does (0068). Returns the address written to, or nothing
-- when there is none, in which case the question still waits in the portal.
create function request_recording_consent(
  p_interview uuid, p_token_hash text, p_subject text, p_body text, p_expires timestamptz
) returns text
language plpgsql security definer set search_path = public, pg_temp as $$
declare
  v_org       uuid;
  v_candidate uuid;
  v_email     citext;
  v_mail      uuid;
begin
  select i.org_id, a.candidate_id into v_org, v_candidate
    from interview i
    join application a on a.id = i.application_id
    join candidate c on c.id = a.candidate_id
    join interview_participant p on p.interview_id = i.id
   where i.id = p_interview and i.org_id = current_org_id()
     and p.user_id = current_user_id() and can_view_job(a.job_id)
     and c.redacted_at is null
     and i.status in ('scheduled', 'rescheduled');
  if not found then
    raise exception 'interview % is not on your panel', p_interview using errcode = 'no_data_found';
  end if;
  if (select mode from recording_setting(v_org)) <> 'all' then
    raise exception 'Your organization does not record interviews' using errcode = 'check_violation';
  end if;
  if p_expires <= now() or p_expires > now() + interval '7 days' then
    raise exception 'A portal link lasts at most a week' using errcode = 'check_violation';
  end if;

  insert into interview_recording_request (interview_id, org_id, requested_by)
  values (p_interview, v_org, current_user_id())
  on conflict (interview_id) do update
    set requested_by = excluded.requested_by, requested_at = now();

  select e.email into v_email
    from candidate_email e
   where e.candidate_id = any(candidate_family(v_candidate))
   order by e.is_primary desc, e.email
   limit 1;
  if v_email is null or p_token_hash is null then
    return null;
  end if;
  insert into candidate_portal_link (org_id, email, token_hash, created_by, expires_at)
  values (v_org, v_email, p_token_hash, current_user_id(), p_expires);
  insert into system_email (org_id, purpose, to_address, subject, body_text, send_before)
  values (v_org, 'recording_consent', v_email, p_subject, p_body, p_expires)
  returning id into v_mail;
  update interview_recording_request set notice_email_id = v_mail where interview_id = p_interview;
  return v_email::text;
end $$;

-- What the panel needs to know about consent. Replaces 0089's version, adding
-- how the answer was given: by the candidate in the portal, or noted by an
-- interviewer in the room.
drop function interview_recording_consent(uuid);
create function interview_recording_consent(p_interview uuid)
returns table (consent_id uuid, granted boolean, occurred_at timestamptz, captured_via text)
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
    select r.id, r.granted, r.occurred_at, r.captured_via
      from consent_record r
      join interview i on i.id = p_interview
      join application a on a.id = i.application_id
     where r.candidate_id = a.candidate_id
       and r.purpose = 'interview_recording'
       and r.evidence->>'interview_id' = p_interview::text
     order by r.occurred_at desc, r.id desc
     limit 1;
end $$;

-- The interviewer's note of the answer, as in 0089, refused while the
-- organization does not record interviews. Saying no is always accepted.
create or replace function record_interview_recording_consent(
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
  if p_granted and (select mode from recording_setting(v_org)) <> 'all' then
    raise exception 'Your organization does not record interviews' using errcode = 'check_violation';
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

-- The candidate answers in the portal. Their own click, with what they were
-- shown, is the consent record. Saying no deletes any recording of the
-- interview already made, as a withdrawal in the room does.
create function portal_recording_consent(
  p_session_hash text, p_interview uuid, p_granted boolean, p_statement text,
  p_ip inet, p_user_agent text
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
                             'statement', left(coalesce(p_statement, ''), 2000)));

  if not p_granted then
    perform set_config('ats.erasure', 'on', true);
    delete from interview_recording where interview_id = p_interview and kind = 'interview';
    perform set_config('ats.erasure', '', true);
  end if;
end $$;

-- The portal overview, with the recording question on each interview it was
-- asked about: asked directly, or by every invitation when the organization
-- chose that. The answer shown is the latest, however it was given.
alter function portal_overview(text) rename to portal_overview_before_recording;
revoke all on function portal_overview_before_recording(text) from public, ats_app;

create function portal_overview(p_session_hash text) returns jsonb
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
                           'panel_sharing', v_setting.panel_sharing) end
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
-- Applying a changed setting to recordings already made
-- ---------------------------------------------------------------------------

-- A shorter retention period shortens what exists; a longer one never extends
-- it, since those recordings were made, and consented to, on the shorter one.
-- Turning sharing off takes back every share.
create function apply_recording_setting() returns void
language plpgsql security definer set search_path = public, pg_temp as $$
declare v_setting record;
begin
  if not is_org_admin() then
    raise exception 'Only an administrator changes recording settings'
      using errcode = 'insufficient_privilege';
  end if;
  select * into v_setting from recording_setting(current_org_id());
  update interview_recording r
     set expires_at = least(r.expires_at,
           greatest(coalesce(i.scheduled_end, i.scheduled_start), r.created_at)
           + make_interval(days => v_setting.retention_days))
    from interview i
   where i.id = r.interview_id and r.org_id = current_org_id();
  if not v_setting.panel_sharing then
    update interview_recording set shared_with_panel = false
     where org_id = current_org_id() and shared_with_panel;
  end if;
end $$;

revoke all on function recording_setting(uuid),
  request_recording_consent(uuid, text, text, text, timestamptz),
  interview_recording_consent(uuid),
  portal_recording_consent(text, uuid, boolean, text, inet, text),
  portal_overview(text), apply_recording_setting() from public;
grant execute on function recording_setting(uuid),
  request_recording_consent(uuid, text, text, text, timestamptz),
  interview_recording_consent(uuid),
  portal_recording_consent(text, uuid, boolean, text, inet, text),
  portal_overview(text), apply_recording_setting() to ats_app;

-- Whether an interview's invitation should ask about recording. Whoever sends
-- the invitation may not sit on the panel, so this reads the request itself.
create function recording_asked(p_interview uuid) returns boolean
language plpgsql stable security definer set search_path = public, pg_temp as $$
declare v_org uuid;
begin
  select i.org_id into v_org from interview i
   where i.id = p_interview and i.org_id = current_org_id();
  if v_org is null then
    return false;
  end if;
  return exists (
    select 1 from recording_setting(v_org) s
     where s.mode = 'all'
       and (s.ask_in_invites
            or exists (select 1 from interview_recording_request q where q.interview_id = p_interview)));
end $$;
revoke all on function recording_asked(uuid) from public;
grant execute on function recording_asked(uuid) to ats_app;

-- The setting a portal session's organization chose, so the candidate is shown
-- the same words the consent log then keeps.
create function portal_recording_setting(p_session_hash text)
returns table (retention_days integer, panel_sharing boolean)
language plpgsql security definer set search_path = public, pg_temp as $$
declare s record;
begin
  select * into s from portal_session_for(p_session_hash);
  return query select r.retention_days, r.panel_sharing from recording_setting(s.org_id) r;
end $$;
revoke all on function portal_recording_setting(text) from public;
grant execute on function portal_recording_setting(text) to ats_app;
