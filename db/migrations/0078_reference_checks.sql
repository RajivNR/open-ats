-- 0078_reference_checks.sql
-- Asking referees about a candidate, and reading what they say.
--
-- The hiring team asks for references on an application: they enter the
-- referees themselves, or ask the candidate to name them in the portal, or
-- both. Each referee gets a single-use link to a short form whose questions
-- the organization sets, and either answers it or declines. What they wrote
-- comes back to the hiring team as it was asked, with a follow-up for whoever
-- asked, and is read only by people who manage the job.
--
-- Referees and candidates never touch these tables. Their side goes through
-- the functions below, which check the link or the portal session first, in
-- the same way as the candidate portal (0054).

create table reference_question (
  id          uuid primary key default uuid_generate_v7(),
  org_id      uuid not null references organization(id) on delete cascade,
  position    integer not null,
  prompt      text not null check (length(btrim(prompt)) between 1 and 500),
  help_text   text check (help_text is null or length(help_text) <= 1000),
  kind        text not null default 'text' check (kind in ('text', 'choice')),
  options     jsonb not null default '[]'::jsonb,
  is_required boolean not null default true,
  created_at  timestamptz not null default now(),
  updated_at  timestamptz not null default now(),
  constraint reference_question_options check (
    jsonb_typeof(options) = 'array'
    and (kind <> 'choice' or jsonb_array_length(options) between 2 and 10))
);
create index on reference_question (org_id, position);

create table reference_request (
  id                 uuid primary key default uuid_generate_v7(),
  org_id             uuid not null references organization(id) on delete cascade,
  application_id     uuid not null,
  requested_by       uuid references app_user(id) on delete set null,
  wanted             integer not null default 2 check (wanted between 1 and 5),
  -- Shown to the candidate when they are asked to name referees.
  note               text check (note is null or length(note) <= 1000),
  ask_candidate      boolean not null default false,
  candidate_email_id uuid references system_email(id) on delete set null,
  due_at             timestamptz,
  created_at         timestamptz not null default now(),
  cancelled_at       timestamptz,
  cancelled_by       uuid references app_user(id) on delete set null,
  foreign key (org_id, application_id) references application (org_id, id) on delete cascade,
  unique (org_id, id)
);
create index on reference_request (application_id);

create table referee (
  id              uuid primary key default uuid_generate_v7(),
  org_id          uuid not null references organization(id) on delete cascade,
  request_id      uuid not null,
  name            text not null check (length(btrim(name)) between 1 and 200),
  email           citext not null check (email ~ '^[^\s@]+@[^\s@]+\.[^\s@]+$'),
  relationship    text check (relationship is null or length(relationship) <= 200),
  organization    text check (organization is null or length(organization) <= 200),
  -- A member who entered them; null when the candidate named them.
  added_by        uuid references app_user(id) on delete set null,
  token_hash      char(64) unique,
  link_expires_at timestamptz,
  invite_email_id uuid references system_email(id) on delete set null,
  consented_at    timestamptz,
  responded_at    timestamptz,
  declined_at     timestamptz,
  declined_reason text check (declined_reason is null or length(declined_reason) <= 1000),
  created_at      timestamptz not null default now(),
  foreign key (org_id, request_id) references reference_request (org_id, id) on delete cascade,
  unique (request_id, email),
  unique (org_id, id),
  constraint referee_answered_once check (responded_at is null or declined_at is null),
  constraint referee_consented check (responded_at is null or consented_at is not null)
);

-- What a referee said, kept with the question as it was asked.
create table reference_answer (
  id          uuid primary key default uuid_generate_v7(),
  org_id      uuid not null references organization(id) on delete cascade,
  referee_id  uuid not null,
  question_id uuid references reference_question(id) on delete set null,
  position    integer not null,
  prompt      text not null,
  kind        text not null,
  answer      text check (answer is null or length(answer) <= 5000),
  foreign key (org_id, referee_id) references referee (org_id, id) on delete cascade
);
create index on reference_answer (referee_id, position);

-- ---------------------------------------------------------------------------
-- Who may do what
-- ---------------------------------------------------------------------------

-- References are read and asked for by people who manage the job.
create function can_manage_reference_request(p_request uuid)
returns boolean
language plpgsql stable security definer
set search_path = public, pg_temp
as $$
begin
  return exists (select 1 from reference_request r
                   join application a on a.id = r.application_id
                  where r.id = p_request and r.org_id = current_org_id()
                    and can_manage_job(a.job_id));
end;
$$;
revoke all on function can_manage_reference_request(uuid) from public;
grant execute on function can_manage_reference_request(uuid) to ats_app;

do $$ declare t text; begin
  foreach t in array array['reference_question', 'reference_request', 'referee', 'reference_answer'] loop
    execute format('alter table %I enable row level security', t);
    execute format('alter table %I force row level security', t);
    execute format('create policy tenant_isolation on %I using (org_id = current_org_id())'
                   ' with check (org_id = current_org_id())', t);
  end loop;
end $$;

create policy reference_question_admin_insert on reference_question as restrictive for insert
  with check (is_org_admin());
create policy reference_question_admin_update on reference_question as restrictive for update
  using (is_org_admin()) with check (is_org_admin());
create policy reference_question_admin_delete on reference_question as restrictive for delete
  using (is_org_admin());

create policy reference_request_managers on reference_request as restrictive
  using (exists (select 1 from application a
                  where a.id = reference_request.application_id and can_manage_job(a.job_id)))
  with check (exists (select 1 from application a
                       where a.id = reference_request.application_id and can_manage_job(a.job_id)));
create policy referee_managers on referee as restrictive
  using (can_manage_reference_request(request_id))
  with check (can_manage_reference_request(request_id));
create policy reference_answer_managers on reference_answer as restrictive for select
  using (exists (select 1 from referee f
                  where f.id = reference_answer.referee_id
                    and can_manage_reference_request(f.request_id)));

grant select, insert, update, delete on reference_question to ats_app;
-- The team asks and withdraws; links, emails and answers change only through
-- the functions below, and answers are never edited.
grant select, insert on reference_request, referee to ats_app;
grant update (cancelled_at, cancelled_by) on reference_request to ats_app;
grant select on reference_answer to ats_app;

create trigger reference_question_updated_at before update on reference_question
  for each row execute function set_updated_at();
create trigger product_audit after insert or update on reference_request
  for each row execute function audit_product_change();
create trigger product_audit after insert or update on referee
  for each row execute function audit_product_change();

-- ---------------------------------------------------------------------------
-- The questions every organization starts with
-- ---------------------------------------------------------------------------

create function install_reference_defaults(p_org uuid) returns void
language plpgsql
as $$
begin
  if exists (select 1 from reference_question where org_id = p_org) then
    return;
  end if;
  insert into reference_question (org_id, position, prompt, help_text, kind, options, is_required)
  values
    (p_org, 0, 'How do you know the candidate, and for how long did you work together?',
     null, 'text', '[]', true),
    (p_org, 1, 'What were their main responsibilities?', null, 'text', '[]', false),
    (p_org, 2, 'What are they especially good at?', 'Examples help the most.', 'text', '[]', true),
    (p_org, 3, 'Where could they grow?', null, 'text', '[]', true),
    (p_org, 4, 'Would you work with them again?', null, 'choice', '["Yes", "Maybe", "No"]', true),
    (p_org, 5, 'Is there anything else we should know?', null, 'text', '[]', false);
end;
$$;

alter function install_org_defaults(uuid) rename to install_org_defaults_before_references;

create function install_org_defaults(p_org uuid) returns void
language plpgsql
as $$
begin
  perform install_org_defaults_before_references(p_org);
  perform install_reference_defaults(p_org);
end;
$$;
comment on function install_org_defaults(uuid) is
  'Everything a new organization starts with: install_org_defaults_core (0010, 0030), '
  'install_email_defaults (0071) and install_reference_defaults (0078).';

select install_reference_defaults(id) from organization;

-- ---------------------------------------------------------------------------
-- Emails the team sends: to a referee, and to the candidate
-- ---------------------------------------------------------------------------

-- A fresh single-use link for a referee, with the email that carries it. An
-- earlier link stops working and an earlier email not yet sent is dropped.
-- Returns the address written to, or nothing when there is no point writing.
create function reference_invite(
  p_referee uuid, p_token_hash text, p_subject text, p_body text, p_expires timestamptz
) returns table(email text)
language plpgsql security definer
set search_path = public, pg_temp
as $$
declare
  v referee;
  v_mail uuid;
begin
  select * into v from referee where id = p_referee and org_id = current_org_id();
  if v.id is null or current_user_id() is null or not can_manage_reference_request(v.request_id) then
    raise exception 'You cannot ask this referee' using errcode = 'insufficient_privilege';
  end if;
  if v.responded_at is not null or v.declined_at is not null then
    raise exception 'This referee has already answered' using errcode = 'restrict_violation';
  end if;
  if exists (select 1 from reference_request r where r.id = v.request_id and r.cancelled_at is not null) then
    raise exception 'These references are no longer being asked for' using errcode = 'restrict_violation';
  end if;
  if p_expires <= now() or p_expires > now() + interval '30 days' then
    raise exception 'A referee link lasts at most thirty days' using errcode = 'check_violation';
  end if;
  update system_email set status = 'expired', body_text = null
   where id = v.invite_email_id and status = 'queued';
  insert into system_email (org_id, purpose, to_address, subject, body_text, send_before)
  values (v.org_id, 'reference_request', v.email, p_subject, p_body, p_expires)
  returning id into v_mail;
  update referee set token_hash = p_token_hash, link_expires_at = p_expires, invite_email_id = v_mail
   where id = v.id;
  return query select v.email::text;
end;
$$;
revoke all on function reference_invite(uuid, text, text, text, timestamptz) from public;
grant execute on function reference_invite(uuid, text, text, text, timestamptz) to ats_app;

-- Ask the candidate to name referees: a single-use portal link like the one a
-- document request sends (0068), and the email that carries it.
create function reference_ask_candidate(
  p_request uuid, p_token_hash text, p_subject text, p_body text, p_expires timestamptz
) returns table(email text)
language plpgsql security definer
set search_path = public, pg_temp
as $$
declare
  v_candidate uuid;
  v_email     citext;
  v_mail      uuid;
begin
  select a.candidate_id into v_candidate
    from reference_request r join application a on a.id = r.application_id
   where r.id = p_request and r.org_id = current_org_id() and r.cancelled_at is null;
  if v_candidate is null or current_user_id() is null or not can_manage_reference_request(p_request) then
    raise exception 'You cannot see this request' using errcode = 'insufficient_privilege';
  end if;
  if p_expires <= now() or p_expires > now() + interval '7 days' then
    raise exception 'A portal link lasts at most a week' using errcode = 'check_violation';
  end if;
  if exists (select 1 from candidate c where c.id = v_candidate and c.redacted_at is not null) then
    return;
  end if;
  select e.email into v_email
    from candidate_email e
   where e.candidate_id = any(candidate_family(v_candidate))
   order by e.is_primary desc, e.email
   limit 1;
  if v_email is null then
    return;
  end if;
  insert into candidate_portal_link (org_id, email, token_hash, created_by, expires_at)
  values (current_org_id(), v_email, p_token_hash, current_user_id(), p_expires);
  insert into system_email (org_id, purpose, to_address, subject, body_text, send_before)
  values (current_org_id(), 'reference_candidate', v_email, p_subject, p_body, p_expires)
  returning id into v_mail;
  update reference_request set candidate_email_id = v_mail where id = p_request;
  return query select v_email::text;
end;
$$;
revoke all on function reference_ask_candidate(uuid, text, text, text, timestamptz) from public;
grant execute on function reference_ask_candidate(uuid, text, text, text, timestamptz) to ats_app;

-- A withdrawn request takes its unsent emails with it, and its links stop.
create function reference_request_withdrawn() returns trigger
language plpgsql security definer
set search_path = public, pg_temp
as $$
begin
  update system_email set status = 'expired', body_text = null
   where status = 'queued'
     and (id = new.candidate_email_id
          or id in (select f.invite_email_id from referee f where f.request_id = new.id));
  return null;
end;
$$;
create trigger reference_request_withdrawn
  after update of cancelled_at on reference_request
  for each row when (old.cancelled_at is null and new.cancelled_at is not null)
  execute function reference_request_withdrawn();

-- ---------------------------------------------------------------------------
-- The referee's side
-- ---------------------------------------------------------------------------

-- The referee a link belongs to, and whether it can still be answered.
create function reference_link_state(p_token_hash text)
returns table (referee_id uuid, org_id uuid, state text)
language plpgsql stable security definer
set search_path = public, pg_temp
as $$
declare
  v referee;
  v_request reference_request;
  v_redacted boolean;
begin
  select * into v from referee where token_hash = p_token_hash;
  if v.id is null then
    return;
  end if;
  select * into v_request from reference_request where id = v.request_id;
  select c.redacted_at is not null into v_redacted
    from application a join candidate c on c.id = a.candidate_id
   where a.id = v_request.application_id;
  return query select v.id, v.org_id,
    case when v.responded_at is not null then 'answered'
         when v.declined_at is not null then 'declined'
         when v_request.cancelled_at is not null or v_redacted then 'withdrawn'
         when v.link_expires_at <= now() then 'expired'
         else 'open' end;
end;
$$;

create function reference_form(p_token_hash text) returns jsonb
language plpgsql stable security definer
set search_path = public, pg_temp
as $$
declare
  v_link  record;
  v       referee;
  v_out   jsonb;
begin
  select * into v_link from reference_link_state(p_token_hash);
  if v_link.referee_id is null then
    raise exception 'No such reference link' using errcode = 'no_data_found';
  end if;
  select * into v from referee where id = v_link.referee_id;
  select jsonb_build_object(
           'state', v_link.state,
           'organization', o.name,
           'referee_name', v.name,
           'relationship', v.relationship,
           'candidate_name', case when v_link.state = 'withdrawn' then null
             else nullif(trim(concat_ws(' ', coalesce(c.preferred_name, c.first_name), c.last_name)), '') end,
           'job_title', case when v_link.state = 'withdrawn' then null else j.title end,
           'expires_at', v.link_expires_at,
           'questions', case when v_link.state <> 'open' then '[]'::jsonb else coalesce((
             select jsonb_agg(jsonb_build_object('id', q.id, 'prompt', q.prompt, 'help_text', q.help_text,
                                                 'kind', q.kind, 'options', q.options,
                                                 'is_required', q.is_required) order by q.position, q.id)
               from reference_question q where q.org_id = v.org_id), '[]'::jsonb) end)
    into v_out
    from reference_request r
    join application a on a.id = r.application_id
    join candidate c on c.id = canonical_candidate_for_org(a.candidate_id, a.org_id)
    join job j on j.id = a.job_id
    join organization o on o.id = r.org_id
   where r.id = v.request_id;
  return v_out;
end;
$$;

-- canonical_candidate reads the tenant from the session, which a referee has
-- none of; this asks the same question for a named organization.
create function canonical_candidate_for_org(p_candidate uuid, p_org uuid) returns uuid
language plpgsql stable security definer
set search_path = public, pg_temp
as $$
declare
  v_winner uuid;
begin
  select m.winner_id into v_winner from candidate_merge m
   where m.loser_id = p_candidate and m.org_id = p_org;
  return coalesce(v_winner, p_candidate);
end;
$$;

create function reference_submit(p_token_hash text, p_answers jsonb, p_consent boolean)
returns void
language plpgsql security definer
set search_path = public, pg_temp
as $$
declare
  v_link    record;
  v         referee;
  q         reference_question;
  v_answer  text;
  v_request reference_request;
  v_member  uuid;
  v_name    text;
begin
  select * into v_link from reference_link_state(p_token_hash);
  if v_link.referee_id is null then
    raise exception 'No such reference link' using errcode = 'no_data_found';
  end if;
  if v_link.state <> 'open' then
    raise exception 'This reference link has already been used or has run out'
      using errcode = 'restrict_violation';
  end if;
  if not coalesce(p_consent, false) then
    raise exception 'Agree to your answers being shared with the hiring team first'
      using errcode = 'check_violation';
  end if;
  if jsonb_typeof(p_answers) is distinct from 'object' then
    raise exception 'Answers are missing' using errcode = 'check_violation';
  end if;
  select * into v from referee where id = v_link.referee_id for update;
  if v.responded_at is not null or v.declined_at is not null then
    raise exception 'This reference link has already been used or has run out'
      using errcode = 'restrict_violation';
  end if;
  for q in select * from reference_question where org_id = v.org_id order by position, id loop
    v_answer := nullif(btrim(p_answers ->> q.id::text), '');
    if v_answer is null and q.is_required then
      raise exception 'Answer "%"', q.prompt using errcode = 'check_violation';
    end if;
    if v_answer is not null and length(v_answer) > 5000 then
      raise exception 'Keep each answer under 5,000 characters' using errcode = 'check_violation';
    end if;
    if v_answer is not null and q.kind = 'choice' and not (q.options ? v_answer) then
      raise exception 'Choose one of the answers offered for "%"', q.prompt
        using errcode = 'check_violation';
    end if;
    insert into reference_answer (org_id, referee_id, question_id, position, prompt, kind, answer)
    values (v.org_id, v.id, q.id, q.position, q.prompt, q.kind, v_answer);
  end loop;
  update referee set consented_at = now(), responded_at = now() where id = v.id;

  -- The person who asked hears that it came back, or the job's responsible member.
  select * into v_request from reference_request where id = v.request_id;
  select m.user_id into v_member from membership m
   where m.user_id = v_request.requested_by and m.org_id = v.org_id and m.is_active;
  if v_member is null then
    v_member := portal_responsible_member((select a.job_id from application a
                                            where a.id = v_request.application_id));
  end if;
  if v_member is not null then
    v_name := left(v.name, 80);
    insert into follow_up_task (org_id, application_id, assignee_id, title, due_at)
    values (v.org_id, v_request.application_id, v_member,
            left('Read the reference from ' || v_name, 200), now());
  end if;
end;
$$;

create function reference_decline(p_token_hash text, p_reason text) returns void
language plpgsql security definer
set search_path = public, pg_temp
as $$
declare
  v_link record;
begin
  select * into v_link from reference_link_state(p_token_hash);
  if v_link.referee_id is null then
    raise exception 'No such reference link' using errcode = 'no_data_found';
  end if;
  if v_link.state <> 'open' then
    raise exception 'This reference link has already been used or has run out'
      using errcode = 'restrict_violation';
  end if;
  update referee set declined_at = now(), declined_reason = nullif(btrim(left(p_reason, 1000)), '')
   where id = v_link.referee_id and responded_at is null and declined_at is null;
end;
$$;

-- ---------------------------------------------------------------------------
-- The candidate's side, in the portal
-- ---------------------------------------------------------------------------

-- Requests that asked the candidate to name referees, with whom they named and
-- whether each has answered; never what anyone said.
create function portal_reference_requests(p_session_hash text) returns jsonb
language plpgsql security definer
set search_path = public, pg_temp
as $$
declare
  s record;
begin
  select * into s from portal_session_for(p_session_hash);
  return coalesce((
    select jsonb_agg(jsonb_build_object(
             'id', r.id, 'job_title', j.title, 'wanted', r.wanted, 'note', r.note,
             'due_at', r.due_at, 'created_at', r.created_at, 'organization', o.name,
             'candidate_name', coalesce(nullif(trim(concat_ws(' ',
               coalesce(c.preferred_name, c.first_name), c.last_name)), ''), 'A candidate'),
             'referees', coalesce((
               select jsonb_agg(jsonb_build_object(
                        'name', f.name, 'relationship', f.relationship,
                        'organization', f.organization,
                        'status', case when f.responded_at is not null then 'answered'
                                       when f.declined_at is not null then 'declined'
                                       when f.link_expires_at <= now() then 'expired'
                                       else 'asked' end) order by f.created_at)
                 from referee f where f.request_id = r.id), '[]'::jsonb))
           order by r.created_at desc)
      from reference_request r
      join application a on a.id = r.application_id
      join job j on j.id = a.job_id
      join organization o on o.id = r.org_id
      join candidate c on c.id = canonical_candidate_for_org(a.candidate_id, a.org_id)
     where a.candidate_id = any(s.candidates) and r.ask_candidate and r.cancelled_at is null
       and a.status = 'active'), '[]'::jsonb);
end;
$$;

-- The candidate names a referee: checked against their session, then asked
-- with the link and email the portal composed.
create function portal_add_referee(
  p_session_hash text, p_request uuid, p_name text, p_email text, p_relationship text,
  p_organization text, p_token_hash text, p_subject text, p_body text, p_expires timestamptz
) returns uuid
language plpgsql security definer
set search_path = public, pg_temp
as $$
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
                           left('A referee was named: ' || btrim(p_name), 200));
  return v_id;
end;
$$;

do $$ declare f text; begin
  foreach f in array array[
    'reference_link_state(text)', 'reference_form(text)', 'canonical_candidate_for_org(uuid, uuid)',
    'reference_submit(text, jsonb, boolean)', 'reference_decline(text, text)',
    'portal_reference_requests(text)',
    'portal_add_referee(text, uuid, text, text, text, text, text, text, text, timestamptz)'] loop
    execute format('revoke all on function %s from public', f);
    execute format('grant execute on function %s to ats_app', f);
  end loop;
end $$;
revoke all on function install_reference_defaults(uuid) from public;
revoke all on function reference_request_withdrawn() from public;

-- ---------------------------------------------------------------------------
-- What the candidate is told about, and what goes with them
-- ---------------------------------------------------------------------------

-- References are held about the candidate, so an access request returns them:
-- who was asked, how they know them, whether they answered, and what they
-- said. Referees agree to this before they answer. Their email addresses stay
-- out; they are the referees' own.
alter function candidate_export(uuid) rename to candidate_export_before_references;
revoke all on function candidate_export_before_references(uuid) from public, ats_app;

create function candidate_export(p_candidate uuid) returns jsonb
language plpgsql stable security definer
set search_path = public, pg_temp
as $$
declare
  v_base jsonb := candidate_export_before_references(p_candidate);
begin
  return v_base || jsonb_build_object('references', coalesce((
    select jsonb_agg(jsonb_build_object(
             'job_title', j.title, 'referee', f.name, 'relationship', f.relationship,
             'organization', f.organization, 'asked_at', f.created_at,
             'answered_at', f.responded_at, 'declined_at', f.declined_at,
             'answers', coalesce((select jsonb_agg(jsonb_build_object('question', x.prompt,
                                                                      'answer', x.answer)
                                                   order by x.position)
                                    from reference_answer x where x.referee_id = f.id), '[]'::jsonb))
           order by f.created_at)
      from referee f
      join reference_request r on r.id = f.request_id
      join application a on a.id = r.application_id
      join job j on j.id = a.job_id
     where a.candidate_id = any(candidate_family(p_candidate))), '[]'::jsonb));
end;
$$;
revoke all on function candidate_export(uuid) from public;
grant execute on function candidate_export(uuid) to ats_app;

-- Erasing a candidate erases what referees said about them, and the referees.
alter function erase_candidate_internal(uuid, text, uuid, uuid)
  rename to erase_candidate_before_references;
revoke all on function erase_candidate_before_references(uuid, text, uuid, uuid)
  from public, ats_app;

create function erase_candidate_internal(
  p_candidate uuid, p_reason text, p_dsr uuid, p_actor uuid
) returns integer
language plpgsql security definer
set search_path = public, pg_temp
as $$
declare
  v_family uuid[];
  v_erased integer;
begin
  v_family := candidate_family(p_candidate);
  v_erased := erase_candidate_before_references(p_candidate, p_reason, p_dsr, p_actor);
  if v_erased > 0 then
    update system_email set status = 'expired', body_text = null
     where status = 'queued' and id in (
       select f.invite_email_id from referee f
         join reference_request r on r.id = f.request_id
         join application a on a.id = r.application_id
        where a.candidate_id = any(v_family));
    delete from reference_request r using application a
     where a.id = r.application_id and a.candidate_id = any(v_family);
  end if;
  return v_erased;
end;
$$;
revoke all on function erase_candidate_internal(uuid, text, uuid, uuid) from public;
