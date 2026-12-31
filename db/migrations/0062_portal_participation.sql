-- 0062_portal_participation.sql
-- What a candidate can do in the portal besides watch: send in a document the
-- team asked for, ask to move an interview, and write to the hiring team.
--
-- The three share one rule with migration 0054: a candidate never touches a
-- table. Every change goes through a function here that checks the session
-- first, records what was done, and leaves the team a follow-up so a message
-- or a document does not sit unseen.
--
-- Nothing a candidate sends decides anything. A document arrives as a document,
-- a message arrives as correspondence, and a reschedule is a request the team
-- answers -- except where the team already offered self-scheduling, where the
-- candidate moves their own interview exactly as the emailed link allows.

-- ---------------------------------------------------------------------------
-- Documents the team asks for
-- ---------------------------------------------------------------------------

-- Marks a file the candidate sent themselves, so the portal shows them what
-- they have sent without showing them the team's own files about them.
alter table document add column from_candidate boolean not null default false;

create table document_request (
  id             uuid primary key default uuid_generate_v7(),
  org_id         uuid not null references organization(id) on delete cascade,
  candidate_id   uuid not null references candidate(id) on delete cascade,
  -- The role it is for, when it is for one. Kept for context on the profile.
  application_id uuid references application(id) on delete set null,
  kind           document_kind not null,
  label          text not null check (length(trim(label)) between 1 and 200),
  note           text check (note is null or length(note) <= 1000),
  due_at         timestamptz,
  requested_by   uuid references app_user(id) on delete set null,
  requested_at   timestamptz not null default now(),
  -- What arrived against it.
  document_id    uuid references document(id) on delete set null,
  fulfilled_at   timestamptz,
  cancelled_at   timestamptz,
  cancelled_by   uuid references app_user(id) on delete set null,
  -- The team asks for what a candidate can send. An offer letter is something
  -- the organization writes, so it is never something to ask a candidate for.
  constraint document_request_kind check (kind not in ('offer_letter', 'signed_offer')),
  constraint document_request_fulfilled check ((fulfilled_at is null) = (document_id is null)),
  constraint document_request_open check (fulfilled_at is null or cancelled_at is null)
);
create index on document_request (candidate_id, requested_at desc);
create index on document_request (org_id, requested_at desc)
  where fulfilled_at is null and cancelled_at is null;

alter table document_request enable row level security;
alter table document_request force row level security;
create policy tenant_isolation on document_request
  using (org_id = current_org_id()) with check (org_id = current_org_id());
-- The same people who reach the candidate. Asking for a document is part of
-- working the person's application, not an administrative act.
create policy document_request_read on document_request as restrictive for select
  using (can_access_candidate(candidate_id));
create policy document_request_write on document_request as restrictive for insert
  with check (can_access_candidate(candidate_id, true) and requested_by = current_user_id());
create policy document_request_update on document_request as restrictive for update
  using (can_access_candidate(candidate_id, true))
  with check (can_access_candidate(candidate_id, true));
grant select, insert on document_request to ats_app;
-- The team may only withdraw a request. Fulfilment is the candidate's, through
-- the function below.
grant update (cancelled_at, cancelled_by) on document_request to ats_app;

-- ---------------------------------------------------------------------------
-- Interviews the candidate asks to move
-- ---------------------------------------------------------------------------

alter table interview
  add column reschedule_asked_at timestamptz,
  add column reschedule_note text check (reschedule_note is null or length(reschedule_note) <= 2000);

-- A request is about one arrangement. Once the time moves, or the interview is
-- cancelled, the ask has been answered and stops being shown.
create function clear_reschedule_ask() returns trigger
language plpgsql set search_path = public, pg_temp as $$
begin
  if new.reschedule_asked_at is not distinct from old.reschedule_asked_at
     and (new.scheduled_start is distinct from old.scheduled_start
          or new.status is distinct from old.status) then
    new.reschedule_asked_at := null;
    new.reschedule_note := null;
  end if;
  return new;
end $$;
create trigger interview_reschedule_answered before update on interview
  for each row execute function clear_reschedule_ask();

comment on column interview.reschedule_asked_at is
  'When the candidate asked in the portal for a different time. Cleared once the time or status moves.';

-- ---------------------------------------------------------------------------
-- Who hears about it
-- ---------------------------------------------------------------------------

-- The member a candidate's message, document or request reaches: the job's
-- recruiter, else its hiring manager, else whoever opened it. The same order
-- automation uses, so a follow-up always lands on someone who is still active.
create function portal_responsible_member(p_job uuid) returns uuid
language sql stable security definer set search_path = public, pg_temp as $$
  select u from unnest(array[
      (select t.user_id from job_team_member t
        where t.job_id = p_job and t.role = 'recruiter' order by t.created_at, t.user_id limit 1),
      (select j.hiring_manager_id from job j where j.id = p_job),
      (select j.created_by from job j where j.id = p_job)
    ]) as u
   where u is not null
     and exists (select 1 from membership m
                  join job j on j.id = p_job
                 where m.user_id = u and m.org_id = j.org_id and m.is_active)
   limit 1;
$$;
revoke all on function portal_responsible_member(uuid) from public;

-- Leaves a follow-up on the application's responsible member, the way a
-- cancellation from a scheduling link does. Returns whether anyone got it.
create function portal_follow_up(p_application uuid, p_title text) returns boolean
language plpgsql security definer set search_path = public, pg_temp as $$
declare v_app application; v_member uuid;
begin
  select * into v_app from application where id = p_application;
  if not found then return false; end if;
  v_member := portal_responsible_member(v_app.job_id);
  if v_member is null then return false; end if;
  insert into follow_up_task (org_id, application_id, assignee_id, title, due_at)
  values (v_app.org_id, v_app.id, v_member, left(p_title, 200), now());
  return true;
end $$;
revoke all on function portal_follow_up(uuid, text) from public;

-- The application a candidate's message or document belongs against when they
-- do not name one: the one they are furthest along in, most recent first.
create function portal_latest_application(p_candidates uuid[]) returns uuid
language sql stable security definer set search_path = public, pg_temp as $$
  select a.id from application a
   where a.candidate_id = any(p_candidates)
   order by (a.status in ('active', 'on_hold')) desc, a.applied_at desc
   limit 1;
$$;
revoke all on function portal_latest_application(uuid[]) from public;

-- ---------------------------------------------------------------------------
-- What the candidate sees, now including what they owe and what they sent
-- ---------------------------------------------------------------------------

alter function portal_overview(text) rename to portal_overview_before_participation;
revoke all on function portal_overview_before_participation(text) from public, ats_app;

create function portal_overview(p_session_hash text) returns jsonb
language plpgsql security definer set search_path = public, pg_temp as $$
declare s record; v_base jsonb;
begin
  v_base := portal_overview_before_participation(p_session_hash);
  select * into s from portal_session_for(p_session_hash);
  return v_base || jsonb_build_object(
    -- Replaces the base list: the same interviews, with what may be done about them.
    'interviews', coalesce((
      select jsonb_agg(jsonb_build_object(
               'interview_id', i.id, 'job_title', j.title, 'title', i.title, 'kind', i.kind,
               'starts_at', i.scheduled_start, 'ends_at', i.scheduled_end, 'timezone', i.timezone,
               'location', i.location_text, 'video_url', i.video_url,
               -- The team offered self-scheduling and the notice period has not passed.
               'can_choose_time', coalesce((
                 select r.status = 'open' and r.expires_at > now()
                        and r.candidate_changes < 3
                        and i.scheduled_start - make_interval(mins => r.min_notice_minutes) > now()
                   from scheduling_request r where r.interview_id = i.id), false),
               'reschedule_asked_at', i.reschedule_asked_at)
             order by i.scheduled_start)
        from interview i
        join application a on a.id = i.application_id
        join job j on j.id = a.job_id
       where a.candidate_id = any(s.candidates) and a.status in ('active', 'on_hold')
         and i.status in ('scheduled', 'rescheduled')
         and i.scheduled_start > now() - interval '12 hours'), '[]'::jsonb),
    'document_requests', coalesce((
      select jsonb_agg(jsonb_build_object(
               'request_id', d.id, 'label', d.label, 'note', d.note, 'kind', d.kind,
               'job_title', (select j.title from application a join job j on j.id = a.job_id
                              where a.id = d.application_id),
               'requested_at', d.requested_at, 'due_at', d.due_at)
             order by d.requested_at)
        from document_request d
       where d.candidate_id = any(s.candidates)
         and d.fulfilled_at is null and d.cancelled_at is null), '[]'::jsonb),
    -- Only what this person sent us. The team's own files about them are not
    -- theirs to browse here; those come through a data request.
    'documents', coalesce((
      select jsonb_agg(jsonb_build_object('filename', d.filename, 'kind', d.kind,
                                          'uploaded_at', d.created_at)
             order by d.created_at desc)
        from document d
       where d.candidate_id = any(s.candidates) and d.from_candidate), '[]'::jsonb),
    'messages', coalesce((
      select jsonb_agg(jsonb_build_object(
               'direction', m.direction, 'body', m.body_text, 'subject', m.subject,
               'job_title', (select j.title from job j where j.id = c.application_id_job),
               'at', coalesce(m.sent_at, m.created_at))
             order by coalesce(m.sent_at, m.created_at))
        from message m
        join (select cv.id, cv.candidate_id, a.job_id as application_id_job
                from conversation cv left join application a on a.id = cv.application_id) c
          on c.id = m.conversation_id
       where c.candidate_id = any(s.candidates)
         and m.body_text is not null
         -- Sent correspondence and the candidate's own messages. Nothing queued
         -- or failed, which would show them a message they never received.
         and (m.direction = 'inbound'
              or m.status in ('sent', 'delivered'))
         and coalesce(m.sent_at, m.created_at) > now() - interval '1 year'), '[]'::jsonb),
    'can_write', (select portal_latest_application(s.candidates) is not null));
end $$;

-- ---------------------------------------------------------------------------
-- Sending in a document
-- ---------------------------------------------------------------------------

-- Where an upload is going, read before the bytes are stored: the candidate it
-- will belong to, and the kind the request asks for. Refusing here means a file
-- nobody asked for is never written to storage.
create function portal_upload_target(p_session_hash text, p_request uuid)
returns table (org_id uuid, candidate_id uuid, kind document_kind)
language plpgsql security definer set search_path = public, pg_temp as $$
declare s record; v_candidate uuid; v_request document_request;
begin
  select * into s from portal_session_for(p_session_hash);
  if not portal_admit('upload:' || s.org_id || ':' || lower(s.email::text), 20) then
    raise exception 'You have sent us a lot of files just now. Try again shortly'
      using errcode = 'too_many_rows';
  end if;
  v_candidate := canonical_candidate(s.candidates[1]);
  if p_request is null then
    return query select s.org_id, v_candidate, null::document_kind;
    return;
  end if;
  -- Qualified throughout: the OUT parameters above carry the same names as the
  -- columns, and an unqualified one would mean the parameter.
  select r.* into v_request from document_request r
   where r.id = p_request and r.candidate_id = any(s.candidates)
     and r.fulfilled_at is null and r.cancelled_at is null;
  if not found then
    raise exception 'That request is no longer open' using errcode = 'no_data_found';
  end if;
  return query select s.org_id, v_request.candidate_id, v_request.kind;
end $$;

-- Records the stored file. Everything is checked again here: the call that
-- stored the bytes and the call that records them are separate requests.
create function portal_attach_document(
  p_session_hash text, p_request uuid, p_kind document_kind, p_filename text,
  p_key text, p_mime text, p_size bigint, p_checksum text
) returns void
language plpgsql security definer set search_path = public, pg_temp as $$
declare
  s           record;
  v_request   document_request;
  v_kind      document_kind;
  v_candidate uuid;
  v_document  uuid;
  v_app       uuid;
  v_name      text;
begin
  select * into s from portal_session_for(p_session_hash);
  v_candidate := canonical_candidate(s.candidates[1]);
  if p_request is not null then
    select r.* into v_request from document_request r
     where r.id = p_request and r.candidate_id = any(s.candidates)
       and r.fulfilled_at is null and r.cancelled_at is null
       for update;
    if not found then
      raise exception 'That request is no longer open' using errcode = 'no_data_found';
    end if;
    v_kind := v_request.kind;
    v_candidate := v_request.candidate_id;
    v_app := v_request.application_id;
  else
    v_kind := coalesce(p_kind, 'other');
    if v_kind in ('offer_letter', 'signed_offer') then
      raise exception 'Choose what kind of document this is' using errcode = 'check_violation';
    end if;
  end if;

  insert into document (org_id, candidate_id, kind, filename, storage_key, mime_type,
                        byte_size, checksum_sha256, from_candidate)
  values (s.org_id, v_candidate, v_kind, left(p_filename, 300), p_key, p_mime, p_size,
          p_checksum, true)
  on conflict (org_id, storage_key) do update
    set filename = excluded.filename, from_candidate = true
  returning id into v_document;

  if v_request.id is not null then
    update document_request set document_id = v_document, fulfilled_at = now()
     where id = v_request.id;
  end if;

  v_app := coalesce(v_app, portal_latest_application(s.candidates));
  select nullif(trim(concat_ws(' ', coalesce(c.preferred_name, c.first_name), c.last_name)), '')
    into v_name from candidate c where c.id = v_candidate;
  if v_app is not null then
    perform portal_follow_up(v_app, coalesce(v_name, 'A candidate') || ' sent '
      || coalesce(v_request.label, initcap(replace(v_kind::text, '_', ' '))));
  end if;
  insert into audit_log (org_id, actor_kind, action, entity_type, entity_id, after)
  values (s.org_id, 'candidate', 'portal_document_uploaded', 'document', v_document,
          jsonb_build_object('kind', v_kind, 'filename', left(p_filename, 300),
                             'request_id', v_request.id));
end $$;

-- ---------------------------------------------------------------------------
-- Writing to the hiring team
-- ---------------------------------------------------------------------------

-- A candidate's words land where every other word between them and the team
-- lands: the conversation, as an inbound message. Nothing else in the product
-- has to learn a second place to look.
create function portal_record_message(
  p_org uuid, p_candidate uuid, p_application uuid, p_from text, p_subject text, p_body text
) returns uuid
language plpgsql security definer set search_path = public, pg_temp as $$
declare v_conv uuid; v_to text; v_job uuid; v_message uuid;
begin
  select job_id into v_job from application where id = p_application;
  select u.email::text into v_to from app_user u
   where u.id = portal_responsible_member(v_job);
  if v_to is null then
    select u.email::text into v_to from app_user u
      join membership m on m.user_id = u.id and m.org_id = p_org and m.is_active
     where m.role in ('owner', 'admin') and u.is_active
     order by (m.role = 'owner') desc, u.created_at
     limit 1;
  end if;
  if v_to is null then
    raise exception 'There is nobody here to receive that just now'
      using errcode = 'restrict_violation';
  end if;

  select id into v_conv from conversation
   where candidate_id = p_candidate and not is_archived
   order by created_at desc limit 1;
  if v_conv is null then
    insert into conversation (org_id, candidate_id, application_id, subject)
    values (p_org, p_candidate, p_application, p_subject) returning id into v_conv;
  end if;
  insert into message (org_id, conversation_id, direction, status, from_address, to_addresses,
                       subject, body_text, provider, sent_at)
  values (p_org, v_conv, 'inbound', 'received', p_from, array[v_to], p_subject, p_body,
          'portal', now())
  returning id into v_message;
  return v_message;
end $$;

create function portal_send_message(p_session_hash text, p_application uuid, p_body text)
returns void
language plpgsql security definer set search_path = public, pg_temp as $$
declare s record; v_app application; v_candidate uuid; v_job job; v_name text; v_body text;
begin
  select * into s from portal_session_for(p_session_hash);
  v_body := trim(coalesce(p_body, ''));
  if v_body = '' or length(v_body) > 5000 then
    raise exception 'Write a message of at most 5000 characters' using errcode = 'check_violation';
  end if;
  if not portal_admit('message:' || s.org_id || ':' || lower(s.email::text), 20) then
    raise exception 'You have sent us several messages just now. Try again shortly'
      using errcode = 'too_many_rows';
  end if;

  select * into v_app from application
   where id = coalesce(p_application, portal_latest_application(s.candidates))
     and candidate_id = any(s.candidates);
  if not found then
    raise exception 'No such application' using errcode = 'no_data_found';
  end if;
  select * into v_job from job where id = v_app.job_id;
  v_candidate := canonical_candidate(v_app.candidate_id);
  select nullif(trim(concat_ws(' ', coalesce(c.preferred_name, c.first_name), c.last_name)), '')
    into v_name from candidate c where c.id = v_candidate;

  perform portal_record_message(s.org_id, v_candidate, v_app.id, s.email::text,
    'Message from ' || coalesce(v_name, s.email::text) || ' about ' || v_job.title, v_body);
  perform portal_follow_up(v_app.id,
    coalesce(v_name, 'A candidate') || ' wrote about ' || v_job.title);
  insert into audit_log (org_id, actor_kind, action, entity_type, entity_id)
  values (s.org_id, 'candidate', 'portal_message_sent', 'application', v_app.id);
end $$;

-- ---------------------------------------------------------------------------
-- Moving an interview
-- ---------------------------------------------------------------------------

-- Where the team offered self-scheduling, the candidate changes the time
-- themselves. The portal mints a fresh link rather than reusing the emailed
-- one, which nobody can recover: only its hash was ever stored. The old link
-- stops working, exactly as reissuing one from the workspace does.
create function portal_scheduling_link(p_session_hash text, p_interview uuid, p_token_hash text)
returns boolean
language plpgsql security definer set search_path = public, pg_temp as $$
declare s record; v_request scheduling_request; v_interview interview;
begin
  select * into s from portal_session_for(p_session_hash);
  select i.* into v_interview from interview i
    join application a on a.id = i.application_id
   where i.id = p_interview and a.candidate_id = any(s.candidates)
     and i.status in ('scheduled', 'rescheduled');
  if not found then
    raise exception 'No such interview' using errcode = 'no_data_found';
  end if;
  select * into v_request from scheduling_request
   where interview_id = p_interview and status = 'open' and expires_at > now()
     and candidate_changes < 3 for update;
  if not found
     or v_interview.scheduled_start - make_interval(mins => v_request.min_notice_minutes) <= now()
  then
    return false;
  end if;
  update scheduling_request set token_hash = p_token_hash where id = v_request.id;
  insert into audit_log (org_id, actor_kind, action, entity_type, entity_id)
  values (s.org_id, 'candidate', 'portal_scheduling_link', 'interview', p_interview);
  return true;
end $$;

-- Where it was not offered, the candidate asks and a person answers. The ask is
-- kept on the interview so whoever opens it sees it, and clears itself once the
-- time or the interview moves.
create function portal_ask_reschedule(p_session_hash text, p_interview uuid, p_note text)
returns void
language plpgsql security definer set search_path = public, pg_temp as $$
declare s record; v_interview interview; v_app application; v_name text; v_note text;
begin
  select * into s from portal_session_for(p_session_hash);
  v_note := nullif(trim(coalesce(p_note, '')), '');
  if v_note is not null and length(v_note) > 2000 then
    raise exception 'Keep that to 2000 characters' using errcode = 'check_violation';
  end if;
  select i.* into v_interview from interview i
    join application a on a.id = i.application_id
   where i.id = p_interview and a.candidate_id = any(s.candidates)
     and i.status in ('scheduled', 'rescheduled') and i.scheduled_start > now()
   for update of i;
  if not found then
    raise exception 'No such interview' using errcode = 'no_data_found';
  end if;
  select * into v_app from application where id = v_interview.application_id;
  select nullif(trim(concat_ws(' ', coalesce(c.preferred_name, c.first_name), c.last_name)), '')
    into v_name from candidate c where c.id = canonical_candidate(v_app.candidate_id);

  update interview set reschedule_asked_at = now(), reschedule_note = v_note
   where id = p_interview;
  perform portal_record_message(s.org_id, canonical_candidate(v_app.candidate_id), v_app.id,
    s.email::text, 'Reschedule request: ' || v_interview.title,
    coalesce(v_name, 'The candidate') || ' asked for a different time for '
      || v_interview.title || coalesce(':' || chr(10) || chr(10) || v_note, '.'));
  perform portal_follow_up(v_app.id,
    coalesce(v_name, 'A candidate') || ' asked to move ' || v_interview.title);
  insert into audit_log (org_id, actor_kind, action, entity_type, entity_id, after)
  values (s.org_id, 'candidate', 'portal_reschedule_asked', 'interview', p_interview,
          jsonb_build_object('note', v_note));
end $$;

-- ---------------------------------------------------------------------------
-- Privacy
-- ---------------------------------------------------------------------------

-- What was asked of the person, and whether they sent it, is part of their
-- record. The documents themselves are already in the export.
alter function candidate_export(uuid) rename to candidate_export_before_participation;
revoke all on function candidate_export_before_participation(uuid) from public, ats_app;

create function candidate_export(p_candidate uuid) returns jsonb
language plpgsql stable security definer set search_path = public, pg_temp as $$
declare v_base jsonb := candidate_export_before_participation(p_candidate);
begin
  return v_base || jsonb_build_object('document_requests', coalesce((
    select jsonb_agg(jsonb_build_object(
             'document', d.label, 'kind', d.kind, 'note', d.note,
             'requested_at', d.requested_at, 'due_at', d.due_at,
             'sent_at', d.fulfilled_at, 'withdrawn_at', d.cancelled_at)
           order by d.requested_at, d.id)
      from document_request d
     where d.candidate_id = any(candidate_family(p_candidate))), '[]'::jsonb));
end $$;
revoke all on function candidate_export(uuid) from public;
grant execute on function candidate_export(uuid) to ats_app;

-- A request for a document goes with the person it was about. The documents
-- themselves are erased by the step this wraps, which also empties the column
-- pointing at them.
alter function erase_candidate_internal(uuid, text, uuid, uuid)
  rename to erase_candidate_before_participation;
revoke all on function erase_candidate_before_participation(uuid, text, uuid, uuid)
  from public, ats_app;

create function erase_candidate_internal(
  p_candidate uuid, p_reason text, p_dsr uuid, p_actor uuid
) returns integer
language plpgsql security definer set search_path = public, pg_temp as $$
declare v_family uuid[]; v_erased integer;
begin
  v_family := candidate_family(p_candidate);
  v_erased := erase_candidate_before_participation(p_candidate, p_reason, p_dsr, p_actor);
  if v_erased > 0 then
    delete from document_request where candidate_id = any(v_family);
  end if;
  return v_erased;
end $$;
revoke all on function erase_candidate_internal(uuid, text, uuid, uuid) from public;

-- ---------------------------------------------------------------------------
-- Privileges
-- ---------------------------------------------------------------------------

do $$ declare f text; begin
  foreach f in array array[
    'portal_responsible_member(uuid)', 'portal_follow_up(uuid, text)',
    'portal_latest_application(uuid[])', 'portal_record_message(uuid, uuid, uuid, text, text, text)',
    'portal_overview(text)', 'portal_upload_target(text, uuid)',
    'portal_attach_document(text, uuid, document_kind, text, text, text, bigint, text)',
    'portal_send_message(text, uuid, text)', 'portal_scheduling_link(text, uuid, text)',
    'portal_ask_reschedule(text, uuid, text)', 'clear_reschedule_ask()'
  ] loop
    execute format('revoke all on function %s from public', f);
  end loop;
end $$;

-- Only the four the portal calls, plus the overview it reads. The helpers stay
-- reachable to these functions alone.
grant execute on function portal_overview(text) to ats_app;
grant execute on function portal_upload_target(text, uuid) to ats_app;
grant execute on function
  portal_attach_document(text, uuid, document_kind, text, text, text, bigint, text) to ats_app;
grant execute on function portal_send_message(text, uuid, text) to ats_app;
grant execute on function portal_scheduling_link(text, uuid, text) to ats_app;
grant execute on function portal_ask_reschedule(text, uuid, text) to ats_app;

comment on table document_request is
  'A document the team asked a candidate for. Fulfilled only by the candidate, through portal_attach_document.';
comment on column document.from_candidate is
  'True when the candidate sent the file themselves through the portal, rather than the team filing it.';
