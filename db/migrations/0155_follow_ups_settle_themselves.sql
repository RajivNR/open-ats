-- 0155_follow_ups_settle_themselves.sql
-- A follow-up closes when the thing it asks for has been done.
--
-- The workflow walk of 5 December: a recruiter answered a candidate's message
-- and reviewed the assignment they had handed in, and both follow-ups stayed on
-- the Overview until each was ticked off by hand. 0151 settled referral reviews;
-- this does the same for messages, reschedule requests, assignments and named
-- referees. A reference to read has no recorded "read", so it keeps its button.
--
-- `topic` says what kind of thing a follow-up is about and `subject_id` which
-- one: the conversation, interview, assignment or referee.

alter table follow_up_task
  add column topic text check (topic in ('message', 'reschedule', 'assignment', 'referee')),
  add column subject_id uuid,
  add constraint follow_up_task_subject check ((topic is null) = (subject_id is null));

create index follow_up_task_subject_open on follow_up_task (subject_id)
  where completed_at is null and subject_id is not null;

drop function portal_follow_up(uuid, text);
create function portal_follow_up(
  p_application uuid, p_title text, p_topic text default null, p_subject uuid default null
) returns boolean
language plpgsql security definer set search_path = public, pg_temp as $$
declare v_app application; v_member uuid;
begin
  select * into v_app from application where id = p_application;
  if not found then return false; end if;
  v_member := portal_responsible_member(v_app.job_id);
  if v_member is null then return false; end if;
  insert into follow_up_task (org_id, application_id, assignee_id, title, due_at, topic, subject_id)
  values (v_app.org_id, v_app.id, v_member, left(p_title, 200), now(),
          case when p_subject is not null then p_topic end,
          case when p_topic is not null then p_subject end);
  return true;
end $$;
revoke all on function portal_follow_up(uuid, text, text, uuid) from public;

-- The four that raise one, unchanged but for saying what it is about.

CREATE OR REPLACE FUNCTION public.portal_send_message(p_session_hash text, p_application uuid, p_body text)
 RETURNS void
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'public', 'pg_temp'
AS $function$
declare s record; v_message uuid; v_app application; v_candidate uuid; v_job job; v_name text; v_body text;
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

  v_message := portal_record_message(s.org_id, v_candidate, v_app.id, s.email::text,
    'Message from ' || coalesce(v_name, s.email::text) || ' about ' || v_job.title, v_body);
  perform portal_follow_up(v_app.id,
    coalesce(v_name, 'A candidate') || ' wrote about ' || v_job.title,
    'message', (select m.conversation_id from message m where m.id = v_message));
  insert into audit_log (org_id, actor_kind, action, entity_type, entity_id)
  values (s.org_id, 'candidate', 'portal_message_sent', 'application', v_app.id);
end $function$;

CREATE OR REPLACE FUNCTION public.portal_ask_reschedule(p_session_hash text, p_interview uuid, p_note text)
 RETURNS void
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'public', 'pg_temp'
AS $function$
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
    coalesce(v_name, 'A candidate') || ' asked to move ' || v_interview.title,
    'reschedule', p_interview);
  insert into audit_log (org_id, actor_kind, action, entity_type, entity_id, after)
  values (s.org_id, 'candidate', 'portal_reschedule_asked', 'interview', p_interview,
          jsonb_build_object('note', v_note));
end $function$;

CREATE OR REPLACE FUNCTION public.portal_add_referee(p_session_hash text, p_request uuid, p_name text, p_email text, p_relationship text, p_organization text, p_token_hash text, p_subject text, p_body text, p_expires timestamp with time zone)
 RETURNS uuid
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'public', 'pg_temp'
AS $function$
declare
  s         record;
  v_request reference_request;
  v_id      uuid;
  v_mail    uuid;
begin
  select * into s from portal_session_for(p_session_hash);
  select r.* into v_request
    from reference_request r join application a on a.id = r.application_id
   where r.id = p_request and a.candidate_id = any(s.candidates) and r.ask_candidate
     and r.cancelled_at is null and a.status = 'active';
  if v_request.id is null then
    raise exception 'No such request for references' using errcode = 'no_data_found';
  end if;
  if (select count(*) from referee where request_id = p_request) >= 10 then
    raise exception 'That is enough referees for one request' using errcode = 'check_violation';
  end if;
  if lower(btrim(p_email)) = lower(s.email::text) then
    raise exception 'A referee needs to be someone other than you' using errcode = 'check_violation';
  end if;
  if p_expires <= now() or p_expires > now() + interval '30 days' then
    raise exception 'A referee link lasts at most thirty days' using errcode = 'check_violation';
  end if;
  begin
    insert into referee (org_id, request_id, name, email, relationship, organization,
                         token_hash, link_expires_at)
    values (v_request.org_id, p_request, btrim(p_name), lower(btrim(p_email)),
            nullif(btrim(p_relationship), ''), nullif(btrim(p_organization), ''),
            p_token_hash, p_expires)
    returning id into v_id;
  exception when unique_violation then
    raise exception 'You have already named that person' using errcode = 'unique_violation';
  end;
  insert into system_email (org_id, purpose, to_address, subject, body_text, send_before)
  values (v_request.org_id, 'reference_request', lower(btrim(p_email)), p_subject, p_body, p_expires)
  returning id into v_mail;
  update referee set invite_email_id = v_mail where id = v_id;
  perform portal_follow_up(v_request.application_id,
                           left('A referee was named: ' || btrim(p_name), 200),
                           'referee', v_id);
  return v_id;
end;
$function$;

CREATE OR REPLACE FUNCTION public.assignment_submit(p_token_hash text, p_answer text, p_url text, p_filename text, p_key text, p_mime text, p_size bigint, p_checksum text)
 RETURNS void
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'public', 'pg_temp'
AS $function$
declare
  l          record;
  v          assignment;
  v_deadline timestamptz;
  v_late     integer;
  v_document uuid;
  v_member   uuid;
begin
  select * into l from assignment_link_state(p_token_hash);
  if l.assignment_id is null then
    raise exception 'No such assignment link' using errcode = 'no_data_found';
  end if;
  if l.state not in ('open', 'running') then
    raise exception 'This assignment can no longer be handed in' using errcode = 'restrict_violation';
  end if;
  select * into v from assignment where id = l.assignment_id for update;
  if v.time_limit_minutes is not null and v.started_at is null then
    raise exception 'Start the test first' using errcode = 'restrict_violation';
  end if;
  if nullif(btrim(p_answer), '') is null and nullif(btrim(p_url), '') is null and p_key is null then
    raise exception 'Write an answer, add a link, or attach a file' using errcode = 'check_violation';
  end if;
  v_deadline := case when v.started_at is not null
                     then v.started_at + make_interval(mins => v.time_limit_minutes)
                     else v.due_at end;
  v_late := ceil(extract(epoch from (now() - v_deadline)) / 60)::integer;
  if p_key is not null then
    insert into document (org_id, candidate_id, kind, filename, storage_key, mime_type,
                          byte_size, checksum_sha256, from_candidate)
    values (v.org_id, l.candidate_id, 'assignment', left(p_filename, 300), p_key, p_mime,
            p_size, p_checksum, true)
    on conflict (org_id, storage_key) do update set filename = excluded.filename
    returning id into v_document;
  end if;
  update assignment set
    submitted_at = now(),
    minutes_late = case when v_late > 0 then v_late end,
    answer_text = nullif(btrim(p_answer), ''),
    answer_url = nullif(btrim(p_url), ''),
    document_id = v_document
   where id = v.id;

  -- Whoever sent it hears that it came back, or the job's responsible member.
  select m.user_id into v_member from membership m
   where m.user_id = v.sent_by and m.org_id = v.org_id and m.is_active;
  if v_member is null then
    v_member := portal_responsible_member((select a.job_id from application a
                                            where a.id = v.application_id));
  end if;
  if v_member is not null then
    insert into follow_up_task (org_id, application_id, assignee_id, title, due_at, topic, subject_id)
    values (v.org_id, v.application_id, v_member,
            left('Review the assignment: ' || v.title, 200), now(), 'assignment', v.id);
  end if;
  insert into audit_log (org_id, actor_kind, action, entity_type, entity_id, after)
  values (v.org_id, 'candidate', 'assignment_submitted', 'assignment', v.id,
          jsonb_build_object('minutes_late', case when v_late > 0 then v_late end,
                             'document_id', v_document));
end $function$;

create function settle_follow_ups(p_topic text, p_subject uuid, p_by uuid, p_assignee uuid default null)
returns void
language plpgsql security definer set search_path = public, pg_temp as $$
begin
  update follow_up_task
     set completed_at = now(), completed_by = p_by
   where topic = p_topic and subject_id = p_subject and completed_at is null
     and (p_assignee is null or assignee_id = p_assignee);
end $$;
revoke all on function settle_follow_ups(text, uuid, uuid, uuid) from public;

-- Answered, or marked handled in the Inbox.
create function conversation_handled_settles_follow_ups() returns trigger
language plpgsql security definer set search_path = public, pg_temp as $$
begin
  perform settle_follow_ups('message', new.id, new.handled_by);
  return null;
end $$;
revoke all on function conversation_handled_settles_follow_ups() from public;
create trigger conversation_handled_settles_follow_ups
  after update of handled_at on conversation
  for each row when (new.handled_at is not null and new.handled_at is distinct from old.handled_at)
  execute function conversation_handled_settles_follow_ups();

-- Moved, cancelled or held: clear_reschedule_ask empties the request either way.
create function reschedule_settles_follow_ups() returns trigger
language plpgsql security definer set search_path = public, pg_temp as $$
begin
  perform settle_follow_ups('reschedule', new.id, current_user_id());
  return null;
end $$;
revoke all on function reschedule_settles_follow_ups() from public;
create trigger reschedule_settles_follow_ups
  after update on interview
  for each row when (old.reschedule_asked_at is not null and new.reschedule_asked_at is null)
  execute function reschedule_settles_follow_ups();

-- Only the reviewer's own: reviews are independent, so one does not stand for another's.
create function assignment_reviewed_settles_follow_up() returns trigger
language plpgsql security definer set search_path = public, pg_temp as $$
begin
  perform settle_follow_ups('assignment', new.assignment_id, new.reviewer_id, new.reviewer_id);
  return null;
end $$;
revoke all on function assignment_reviewed_settles_follow_up() from public;
create trigger assignment_reviewed_settles_follow_up
  after insert on assignment_review
  for each row execute function assignment_reviewed_settles_follow_up();

-- "A referee was named" gives way to "Read the reference", or to nothing if they declined.
create function referee_answered_settles_follow_ups() returns trigger
language plpgsql security definer set search_path = public, pg_temp as $$
begin
  perform settle_follow_ups('referee', new.id, null);
  return null;
end $$;
revoke all on function referee_answered_settles_follow_ups() from public;
create trigger referee_answered_settles_follow_ups
  after update on referee
  for each row when (old.responded_at is null and old.declined_at is null
                     and (new.responded_at is not null or new.declined_at is not null))
  execute function referee_answered_settles_follow_ups();

-- ---------------------------------------------------------------------------
-- The candidate portal shows assignments. It said "Nothing is outstanding" to
-- someone with a task due, and the email's link was the only way to reach it.
-- ---------------------------------------------------------------------------

-- A link of the portal's own, so opening it there leaves the emailed one working.
create table assignment_portal_link (
  token_hash    char(64) primary key,
  org_id        uuid not null references organization(id) on delete cascade,
  assignment_id uuid not null references assignment(id) on delete cascade,
  expires_at    timestamptz not null,
  created_at    timestamptz not null default now()
);
create index assignment_portal_link_assignment on assignment_portal_link (assignment_id);
create index assignment_portal_link_org on assignment_portal_link (org_id);
alter table assignment_portal_link enable row level security;
alter table assignment_portal_link force row level security;
create policy tenant_isolation on assignment_portal_link
  using (org_id = (select current_org_id())) with check (org_id = (select current_org_id()));

CREATE OR REPLACE FUNCTION public.assignment_link_state(p_token_hash text)
 RETURNS TABLE(assignment_id uuid, org_id uuid, candidate_id uuid, state text)
 LANGUAGE plpgsql
 STABLE SECURITY DEFINER
 SET search_path TO 'public', 'pg_temp'
AS $function$
declare
  v       assignment;
  v_app   application;
  v_gone  boolean;
begin
  select * into v from assignment where token_hash = p_token_hash
      or id = (select p.assignment_id from assignment_portal_link p
                where p.token_hash = p_token_hash and p.expires_at > now());
  if v.id is null then
    return;
  end if;
  select * into v_app from application where id = v.application_id;
  select c.redacted_at is not null into v_gone from candidate c where c.id = v_app.candidate_id;
  return query select v.id, v.org_id, canonical_candidate_for_org(v_app.candidate_id, v.org_id),
    case when v.submitted_at is not null then 'submitted'
         when v.cancelled_at is not null or v_gone or v_app.status <> 'active' then 'withdrawn'
         when v.started_at is not null then 'running'
         when v.due_at <= now() then 'expired'
         else 'open' end;
end $function$;

create function portal_open_assignment(p_session_hash text, p_assignment uuid, p_token_hash text)
returns void
language plpgsql security definer set search_path = public, pg_temp as $$
declare s record; v assignment;
begin
  select * into s from portal_session_for(p_session_hash);
  select t.* into v from assignment t join application a on a.id = t.application_id
   where t.id = p_assignment and a.candidate_id = any(s.candidates) and a.status = 'active'
     and t.cancelled_at is null and t.submitted_at is null
     and (t.started_at is not null or t.due_at > now());
  if not found then
    raise exception 'No such assignment' using errcode = 'no_data_found';
  end if;
  -- One at a time: opening it again replaces the last one.
  delete from assignment_portal_link where assignment_id = v.id;
  -- Past the date by more than the longest timed test, which may still be running.
  insert into assignment_portal_link (token_hash, org_id, assignment_id, expires_at)
  values (p_token_hash, v.org_id, v.id, greatest(v.due_at, now()) + interval '2 days');
end $$;
revoke all on function portal_open_assignment(text, uuid, text) from public;
grant execute on function portal_open_assignment(text, uuid, text) to ats_app;

alter function portal_overview(text) rename to portal_overview_before_assignments;
revoke all on function portal_overview_before_assignments(text) from public, ats_app;
create function portal_overview(p_session_hash text) returns jsonb
language plpgsql security definer set search_path = public, pg_temp as $$
declare v_base jsonb; s record;
begin
  v_base := portal_overview_before_assignments(p_session_hash);
  if v_base is null then return v_base; end if;
  select * into s from portal_session_for(p_session_hash);
  return v_base || jsonb_build_object('assignments', coalesce((
    select jsonb_agg(jsonb_build_object(
             'id', t.id, 'title', t.title, 'job_title', j.title, 'due_at', t.due_at,
             'time_limit_minutes', t.time_limit_minutes, 'submitted_at', t.submitted_at,
             'can_open', t.submitted_at is null and (t.started_at is not null or t.due_at > now()))
             order by t.due_at)
      from assignment t
      join application a on a.id = t.application_id
      join job j on j.id = a.job_id
     where a.candidate_id = any(s.candidates) and a.status = 'active'
       and t.cancelled_at is null), '[]'::jsonb));
end $$;
revoke all on function portal_overview(text) from public;
grant execute on function portal_overview(text) to ats_app;

-- ---------------------------------------------------------------------------
-- Follow-ups raised before this: say what they are about, then settle the done.
-- ---------------------------------------------------------------------------
update follow_up_task t set topic = 'assignment', subject_id = s.id
  from assignment s
 where t.topic is null and t.rule_id is null and s.application_id = t.application_id
   and t.title = left('Review the assignment: ' || s.title, 200);
update follow_up_task t set topic = 'message', subject_id = v.id
  from application a
  cross join lateral (
    select c.id from conversation c
     where c.candidate_id = canonical_candidate_for_org(a.candidate_id, a.org_id) and not c.is_archived
     order by c.created_at desc limit 1) v
 where t.topic is null and t.rule_id is null and t.referral_id is null and t.interview_id is null
   and a.id = t.application_id and t.title like '% wrote about %';
update follow_up_task t set completed_at = now(), completed_by = r.reviewer_id
  from assignment_review r
 where t.topic = 'assignment' and t.subject_id = r.assignment_id
   and t.assignee_id = r.reviewer_id and t.completed_at is null;
update follow_up_task t set completed_at = now(), completed_by = c.handled_by
  from conversation c
 where t.topic = 'message' and t.subject_id = c.id and t.completed_at is null
   and c.handled_at >= t.created_at;
update follow_up_task t set completed_at = now()
  from reference_request q join referee f on f.request_id = q.id
 where t.topic is null and t.rule_id is null and t.completed_at is null
   and q.application_id = t.application_id and (f.responded_at is not null or f.declined_at is not null)
   and t.title = left('A referee was named: ' || f.name, 200);
