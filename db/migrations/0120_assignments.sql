-- Assignments: take-home tasks and timed tests a candidate does on their own.
--
-- The hiring team sends an assignment on an application, written for it or
-- copied from one of the organization's templates. The candidate gets a
-- single-use link by email. A take-home task shows its instructions at once
-- and is due by a date. A timed test shows only a short brief until the
-- candidate presses Start; from then they have its time limit, and the
-- instructions appear. Either way they answer in writing, with a link (a
-- repository, a document) and with one file.
--
-- Work that arrives after the time limit is still taken, and marked late with
-- the minutes over, so a dropped connection never costs anyone a hire and the
-- team decides what lateness means. After the due date an unstarted link
-- closes; the team can send it again with a new date.
--
-- Whoever can see the application reads the work and reviews it. A reviewer
-- sees others' reviews only once their own is in, as with interview feedback;
-- people who manage the job see them all. Candidates never touch these tables:
-- their side goes through the functions below, which check the link first.

alter type document_kind add value if not exists 'assignment';

create table assignment_template (
  id                 uuid primary key default uuid_generate_v7(),
  org_id             uuid not null references organization(id) on delete cascade,
  title              text not null check (length(btrim(title)) between 1 and 200),
  brief              text check (brief is null or length(brief) <= 2000),
  instructions       text not null check (length(btrim(instructions)) between 1 and 20000),
  time_limit_minutes integer check (time_limit_minutes is null or time_limit_minutes between 5 and 1440),
  due_days           integer not null default 7 check (due_days between 1 and 30),
  is_active          boolean not null default true,
  created_by         uuid references app_user(id) on delete set null,
  created_at         timestamptz not null default now(),
  updated_at         timestamptz not null default now(),
  unique (org_id, id)
);
create trigger assignment_template_updated_at before update on assignment_template
  for each row execute function set_updated_at();

create table assignment (
  id                 uuid primary key default uuid_generate_v7(),
  org_id             uuid not null references organization(id) on delete cascade,
  application_id     uuid not null,
  template_id        uuid references assignment_template(id) on delete set null,
  title              text not null check (length(btrim(title)) between 1 and 200),
  -- Shown before a timed test starts: what to expect, never the questions.
  brief              text check (brief is null or length(brief) <= 2000),
  instructions       text not null check (length(btrim(instructions)) between 1 and 20000),
  time_limit_minutes integer check (time_limit_minutes is null or time_limit_minutes between 5 and 1440),
  due_at             timestamptz not null,
  token_hash         char(64) unique,
  link_email_id      uuid references system_email(id) on delete set null,
  sent_by            uuid references app_user(id) on delete set null,
  created_at         timestamptz not null default now(),
  started_at         timestamptz,
  submitted_at       timestamptz,
  -- Minutes past the time limit, or past the due date, when it came in.
  minutes_late       integer check (minutes_late is null or minutes_late > 0),
  answer_text        text check (answer_text is null or length(answer_text) <= 50000),
  answer_url         text check (answer_url is null or (answer_url ~ '^https?://' and length(answer_url) <= 500)),
  document_id        uuid references document(id) on delete set null,
  cancelled_at       timestamptz,
  cancelled_by       uuid references app_user(id) on delete set null,
  foreign key (org_id, application_id) references application (org_id, id) on delete cascade,
  unique (org_id, id),
  constraint assignment_started_if_timed check (started_at is null or time_limit_minutes is not null)
);
create index on assignment (application_id);

create table assignment_review (
  id             uuid primary key default uuid_generate_v7(),
  org_id         uuid not null references organization(id) on delete cascade,
  assignment_id  uuid not null,
  reviewer_id    uuid not null references app_user(id) on delete cascade,
  recommendation text not null check (recommendation in ('strong_no', 'no', 'mixed', 'yes', 'strong_yes')),
  notes          text check (notes is null or length(notes) <= 5000),
  created_at     timestamptz not null default now(),
  updated_at     timestamptz not null default now(),
  foreign key (org_id, assignment_id) references assignment (org_id, id) on delete cascade,
  unique (assignment_id, reviewer_id)
);
create trigger assignment_review_updated_at before update on assignment_review
  for each row execute function set_updated_at();

-- ---------------------------------------------------------------------------
-- Who may do what
-- ---------------------------------------------------------------------------

create function can_manage_assignment_application(p_application uuid) returns boolean
language sql stable security definer set search_path = public, pg_temp as $$
  select exists (select 1 from application a
                  where a.id = p_application and a.org_id = current_org_id()
                    and can_manage_job(a.job_id));
$$;
revoke all on function can_manage_assignment_application(uuid) from public;
grant execute on function can_manage_assignment_application(uuid) to ats_app;

do $$ declare t text; begin
  foreach t in array array['assignment_template', 'assignment', 'assignment_review'] loop
    execute format('alter table %I enable row level security', t);
    execute format('alter table %I force row level security', t);
    execute format('create policy tenant_isolation on %I using (org_id = current_org_id())'
                   ' with check (org_id = current_org_id())', t);
  end loop;
end $$;

-- Templates: everyone reads them; administrators keep them.
create policy assignment_template_admin_insert on assignment_template as restrictive for insert
  with check (is_org_admin());
create policy assignment_template_admin_update on assignment_template as restrictive for update
  using (is_org_admin()) with check (is_org_admin());
create policy assignment_template_admin_delete on assignment_template as restrictive for delete
  using (is_org_admin());

create policy assignment_view on assignment as restrictive for select
  using (can_view_application(application_id));
create policy assignment_manage_insert on assignment as restrictive for insert
  with check (can_manage_assignment_application(application_id));
create policy assignment_manage_update on assignment as restrictive for update
  using (can_manage_assignment_application(application_id))
  with check (can_manage_assignment_application(application_id));

create policy assignment_review_view on assignment_review as restrictive for select
  using (exists (select 1 from assignment s
                  where s.id = assignment_review.assignment_id
                    and can_view_application(s.application_id)));
create policy assignment_review_own on assignment_review as restrictive for insert
  with check (reviewer_id = current_user_id()
              and exists (select 1 from assignment s
                           where s.id = assignment_review.assignment_id
                             and s.submitted_at is not null
                             and can_view_application(s.application_id)));
create policy assignment_review_own_update on assignment_review as restrictive for update
  using (reviewer_id = current_user_id()) with check (reviewer_id = current_user_id());

grant select, insert, update, delete on assignment_template to ats_app;
-- The team sends and withdraws; links, emails and answers change only through
-- the functions below, and answers are never edited.
grant select, insert on assignment to ats_app;
grant update (cancelled_at, cancelled_by) on assignment to ats_app;
grant select, insert, update (recommendation, notes) on assignment_review to ats_app;

create trigger product_audit after insert or update on assignment
  for each row execute function audit_product_change();

-- ---------------------------------------------------------------------------
-- Sending, and sending again with a new date
-- ---------------------------------------------------------------------------

create function assignment_link(
  p_assignment uuid, p_token_hash text, p_subject text, p_body text, p_due timestamptz
) returns table(email text)
language plpgsql security definer set search_path = public, pg_temp as $$
declare
  v       assignment;
  v_email citext;
  v_mail  uuid;
begin
  select * into v from assignment where id = p_assignment and org_id = current_org_id() for update;
  if v.id is null or current_user_id() is null
     or not can_manage_assignment_application(v.application_id) then
    raise exception 'You cannot send this assignment' using errcode = 'insufficient_privilege';
  end if;
  if v.submitted_at is not null then
    raise exception 'This assignment has already been handed in' using errcode = 'restrict_violation';
  end if;
  if v.cancelled_at is not null then
    raise exception 'This assignment was withdrawn' using errcode = 'restrict_violation';
  end if;
  if p_due <= now() + interval '10 minutes' or p_due > now() + interval '60 days' then
    raise exception 'Choose a due date between now and sixty days ahead' using errcode = 'check_violation';
  end if;
  if exists (select 1 from application a join candidate c on c.id = a.candidate_id
              where a.id = v.application_id and c.redacted_at is not null) then
    return;
  end if;
  select e.email into v_email
    from application a join candidate_email e on e.candidate_id = any(candidate_family(a.candidate_id))
   where a.id = v.application_id
   order by e.is_primary desc, e.email limit 1;
  if v_email is null then
    return;
  end if;
  update system_email set status = 'expired', body_text = null
   where id = v.link_email_id and status = 'queued';
  insert into system_email (org_id, purpose, to_address, subject, body_text, send_before)
  values (v.org_id, 'assignment', v_email, p_subject, p_body, p_due)
  returning id into v_mail;
  -- A new link replaces the old one. A timed test already started keeps its clock.
  update assignment set token_hash = p_token_hash, link_email_id = v_mail, due_at = p_due
   where id = v.id;
  return query select v_email::text;
end $$;

-- A withdrawn assignment takes its unsent email with it, and its link stops.
create function assignment_withdrawn() returns trigger
language plpgsql security definer set search_path = public, pg_temp as $$
begin
  update system_email set status = 'expired', body_text = null
   where id = new.link_email_id and status = 'queued';
  return null;
end $$;
create trigger assignment_withdrawn after update of cancelled_at on assignment
  for each row when (old.cancelled_at is null and new.cancelled_at is not null)
  execute function assignment_withdrawn();

-- Erasure takes the candidate's answers with it; the reviews say what the team thought.
create function assignment_erase_answers() returns trigger
language plpgsql security definer set search_path = public, pg_temp as $$
begin
  update assignment s set answer_text = null, answer_url = null, token_hash = null
    from application a
   where a.id = s.application_id and a.candidate_id = new.id;
  return null;
end $$;
create trigger candidate_erase_assignments after update of redacted_at on candidate
  for each row when (old.redacted_at is null and new.redacted_at is not null)
  execute function assignment_erase_answers();

-- ---------------------------------------------------------------------------
-- The candidate's side
-- ---------------------------------------------------------------------------

create function assignment_link_state(p_token_hash text)
returns table (assignment_id uuid, org_id uuid, candidate_id uuid, state text)
language plpgsql stable security definer set search_path = public, pg_temp as $$
declare
  v       assignment;
  v_app   application;
  v_gone  boolean;
begin
  select * into v from assignment where token_hash = p_token_hash;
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
end $$;

create function assignment_page(p_token_hash text) returns jsonb
language plpgsql stable security definer set search_path = public, pg_temp as $$
declare
  l record;
  v assignment;
  v_out jsonb;
  v_ends timestamptz;
  v_show boolean;
begin
  select * into l from assignment_link_state(p_token_hash);
  if l.assignment_id is null then
    raise exception 'No such assignment link' using errcode = 'no_data_found';
  end if;
  select * into v from assignment where id = l.assignment_id;
  v_ends := case when v.started_at is not null
                 then v.started_at + make_interval(mins => v.time_limit_minutes) end;
  -- The questions of a timed test stay hidden until its clock starts.
  v_show := l.state = 'running' or (l.state = 'open' and v.time_limit_minutes is null);
  select jsonb_build_object(
           'state', l.state,
           'organization', o.name,
           'first_name', case when l.state = 'withdrawn' then null
                              else coalesce(c.preferred_name, c.first_name) end,
           'job_title', case when l.state = 'withdrawn' then null else j.title end,
           'title', case when l.state = 'withdrawn' then null else v.title end,
           'brief', case when l.state in ('open', 'running') then v.brief end,
           'instructions', case when v_show then v.instructions end,
           'time_limit_minutes', v.time_limit_minutes,
           'due_at', v.due_at,
           'started_at', v.started_at,
           'ends_at', v_ends,
           'submitted_at', v.submitted_at,
           'minutes_late', v.minutes_late,
           'max_upload_mb', null)
    into v_out
    from application a
    join candidate c on c.id = canonical_candidate_for_org(a.candidate_id, a.org_id)
    join job j on j.id = a.job_id
    join organization o on o.id = a.org_id
   where a.id = v.application_id;
  return v_out;
end $$;

create function assignment_start(p_token_hash text) returns void
language plpgsql security definer set search_path = public, pg_temp as $$
declare l record;
begin
  select * into l from assignment_link_state(p_token_hash);
  if l.assignment_id is null then
    raise exception 'No such assignment link' using errcode = 'no_data_found';
  end if;
  if l.state <> 'open' then
    raise exception 'This assignment cannot be started now' using errcode = 'restrict_violation';
  end if;
  update assignment set started_at = now()
   where id = l.assignment_id and started_at is null and time_limit_minutes is not null;
  if not found then
    raise exception 'This assignment has no clock to start' using errcode = 'restrict_violation';
  end if;
end $$;

create function assignment_submit(
  p_token_hash text, p_answer text, p_url text,
  p_filename text, p_key text, p_mime text, p_size bigint, p_checksum text
) returns void
language plpgsql security definer set search_path = public, pg_temp as $$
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
    insert into follow_up_task (org_id, application_id, assignee_id, title, due_at)
    values (v.org_id, v.application_id, v_member,
            left('Review the assignment: ' || v.title, 200), now());
  end if;
  insert into audit_log (org_id, actor_kind, action, entity_type, entity_id, after)
  values (v.org_id, 'candidate', 'assignment_submitted', 'assignment', v.id,
          jsonb_build_object('minutes_late', case when v_late > 0 then v_late end,
                             'document_id', v_document));
end $$;

-- The page wears the organization's careers look (0087).
create or replace function public_page_org(p_kind text, p_token_hash text)
returns uuid
language sql stable security definer
set search_path = public, pg_temp
as $$
  select case p_kind
    when 'survey' then (select i.org_id from experience_survey_invite i where i.token_hash = p_token_hash)
    when 'reference' then (select l.org_id from reference_link_state(p_token_hash) l)
    when 'assignment' then (select l.org_id from assignment_link_state(p_token_hash) l)
    when 'outreach' then (select t.org_id from outreach_stop_token t where t.token_hash = p_token_hash)
    when 'portal' then (select s.org_id from candidate_portal_session s
                         where s.token_hash = p_token_hash and s.revoked_at is null
                           and s.expires_at > now())
  end;
$$;

do $$ declare f text; begin
  foreach f in array array[
    'assignment_link(uuid, text, text, text, timestamptz)',
    'assignment_link_state(text)', 'assignment_page(text)', 'assignment_start(text)',
    'assignment_submit(text, text, text, text, text, text, bigint, text)'] loop
    execute format('revoke all on function %s from public', f);
    execute format('grant execute on function %s to ats_app', f);
  end loop;
end $$;
