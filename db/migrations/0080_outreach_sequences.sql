-- 0080_outreach_sequences.sql
-- Reaching out to people who have not applied, a few emails at a time.
--
-- A sequence is a short series of emails the team writes once: the first
-- straight away or after a few days, each later one a number of days after
-- the one before. A recruiter starts someone on a sequence, and each step goes
-- out from them as an ordinary message on the candidate's correspondence,
-- through the same outbox, so a reply threads back like any other.
--
-- It stops by itself, before the next email, when the person replies, opts
-- out, applies, is erased, or the person who started it can no longer reach
-- them; and when the steps run out. Every email carries a link to stop them,
-- and the first also says how their details were found and what is held,
-- which data protection law asks for when someone is contacted first. Opting
-- out is recorded as a withdrawal of marketing consent, so nobody can start
-- that person on a sequence again.

create table outreach_sequence (
  id          uuid primary key default uuid_generate_v7(),
  org_id      uuid not null references organization(id) on delete cascade,
  name        citext not null check (name = btrim(name) and length(name) between 1 and 120),
  description text check (description is null or length(description) <= 1000),
  is_active   boolean not null default true,
  created_by  uuid references app_user(id) on delete set null,
  created_at  timestamptz not null default now(),
  updated_at  timestamptz not null default now(),
  unique (org_id, name),
  unique (org_id, id)
);

create table outreach_step (
  id          uuid primary key default uuid_generate_v7(),
  org_id      uuid not null references organization(id) on delete cascade,
  sequence_id uuid not null,
  position    integer not null check (position between 0 and 9),
  -- Days after the previous step; for the first, after starting.
  wait_days   integer not null default 0 check (wait_days between 0 and 60),
  subject     text not null check (length(btrim(subject)) between 1 and 300),
  body        text not null check (length(btrim(body)) between 1 and 10000),
  foreign key (org_id, sequence_id) references outreach_sequence (org_id, id) on delete cascade,
  unique (sequence_id, position)
);

create table outreach_enrollment (
  id            uuid primary key default uuid_generate_v7(),
  org_id        uuid not null references organization(id) on delete cascade,
  sequence_id   uuid not null,
  candidate_id  uuid not null references candidate(id) on delete cascade,
  -- The role it is about, named in the emails; optional.
  job_id        uuid references job(id) on delete set null,
  sender_id     uuid references app_user(id) on delete set null,
  status        text not null default 'active' check (status in ('active', 'finished', 'stopped')),
  stop_reason   text check (stop_reason in ('replied', 'opted_out', 'applied', 'erased',
                                            'sender_left', 'stopped_by_team', 'no_email')),
  next_position integer not null default 0,
  next_send_at  timestamptz,
  started_at    timestamptz not null default now(),
  ended_at      timestamptz,
  stopped_by    uuid references app_user(id) on delete set null,
  foreign key (org_id, sequence_id) references outreach_sequence (org_id, id),
  constraint outreach_enrollment_state check (
    (status = 'active') = (ended_at is null)
    and (status = 'stopped') = (stop_reason is not null)
    and (status <> 'active' or next_send_at is not null))
);
-- One sequence at a time per person.
create unique index outreach_one_active on outreach_enrollment (candidate_id) where status = 'active';
create index on outreach_enrollment (next_send_at) where status = 'active';

-- Which steps went, as which message.
create table outreach_send (
  id            uuid primary key default uuid_generate_v7(),
  org_id        uuid not null references organization(id) on delete cascade,
  enrollment_id uuid not null references outreach_enrollment(id) on delete cascade,
  position      integer not null,
  message_id    uuid references message(id) on delete set null,
  sent_at       timestamptz not null default now(),
  unique (enrollment_id, position)
);

-- A link to stop the emails, one per email, kept only as a hash.
create table outreach_stop_token (
  token_hash   char(64) primary key,
  org_id       uuid not null references organization(id) on delete cascade,
  candidate_id uuid not null references candidate(id) on delete cascade,
  created_at   timestamptz not null default now()
);

-- ---------------------------------------------------------------------------
-- Who may do what
-- ---------------------------------------------------------------------------

create function can_run_outreach() returns boolean
language plpgsql stable security definer
set search_path = public, pg_temp
as $$
begin
  return exists (select 1 from membership m
                  where m.org_id = current_org_id() and m.user_id = current_user_id()
                    and m.is_active and m.role in ('owner', 'admin', 'recruiter'));
end;
$$;
revoke all on function can_run_outreach() from public;
grant execute on function can_run_outreach() to ats_app;

do $$ declare t text; begin
  foreach t in array array['outreach_sequence', 'outreach_step', 'outreach_enrollment',
                           'outreach_send', 'outreach_stop_token'] loop
    execute format('alter table %I enable row level security', t);
    execute format('alter table %I force row level security', t);
    execute format('create policy tenant_isolation on %I using (org_id = current_org_id())'
                   ' with check (org_id = current_org_id())', t);
  end loop;
  foreach t in array array['outreach_sequence', 'outreach_step'] loop
    execute format('create policy outreach_writers_insert on %I as restrictive for insert'
                   ' with check (can_run_outreach())', t);
    execute format('create policy outreach_writers_update on %I as restrictive for update'
                   ' using (can_run_outreach()) with check (can_run_outreach())', t);
    execute format('create policy outreach_writers_delete on %I as restrictive for delete'
                   ' using (can_run_outreach())', t);
  end loop;
end $$;

-- People in outreach are seen by anyone who can see them, and started or
-- stopped by people who run outreach and can change their profile.
create policy outreach_enrollment_read on outreach_enrollment as restrictive for select
  using (can_access_candidate(candidate_id));
create policy outreach_enrollment_insert on outreach_enrollment as restrictive for insert
  with check (can_run_outreach() and can_access_candidate(candidate_id, true)
              and sender_id = current_user_id());
create policy outreach_enrollment_update on outreach_enrollment as restrictive for update
  using (can_run_outreach() and can_access_candidate(candidate_id, true))
  with check (can_run_outreach() and can_access_candidate(candidate_id, true));
create policy outreach_send_read on outreach_send as restrictive for select
  using (exists (select 1 from outreach_enrollment e where e.id = outreach_send.enrollment_id));

grant select, insert, update, delete on outreach_sequence, outreach_step to ats_app;
grant select, insert on outreach_enrollment to ats_app;
-- The team stops a sequence; steps advance only through the worker's functions.
grant update (status, stop_reason, ended_at, stopped_by) on outreach_enrollment to ats_app;
grant select on outreach_send to ats_app;

create trigger outreach_sequence_updated_at before update on outreach_sequence
  for each row execute function set_updated_at();
create trigger product_audit after insert or update or delete on outreach_sequence
  for each row execute function audit_product_change();
create trigger product_audit after insert or update on outreach_enrollment
  for each row execute function audit_product_change();

-- ---------------------------------------------------------------------------
-- Starting someone
-- ---------------------------------------------------------------------------

-- Whether a person may be emailed by a sequence: an address to write to,
-- not erased, and no withdrawal of marketing consent as their latest word.
create function outreach_blocked(p_candidate uuid) returns text
language plpgsql stable security definer
set search_path = public, pg_temp
as $$
declare
  v_family uuid[] := candidate_family(p_candidate);
begin
  if exists (select 1 from candidate c where c.id = any(v_family) and c.redacted_at is not null) then
    return 'This person''s data has been erased.';
  end if;
  if (select r.granted from consent_record r
       where r.candidate_id = any(v_family) and r.purpose = 'marketing'
       order by r.occurred_at desc limit 1) is false then
    return 'This person asked not to be contacted about roles.';
  end if;
  if not exists (select 1 from candidate_email e where e.candidate_id = any(v_family)) then
    return 'This person has no email address.';
  end if;
  return null;
end;
$$;
revoke all on function outreach_blocked(uuid) from public;
grant execute on function outreach_blocked(uuid) to ats_app;

create function outreach_enrollment_rules() returns trigger
language plpgsql security definer
set search_path = public, pg_temp
as $$
declare
  v_reason text;
  v_first  integer;
begin
  v_reason := outreach_blocked(new.candidate_id);
  if v_reason is not null then
    raise exception '%', v_reason using errcode = 'check_violation';
  end if;
  if not exists (select 1 from outreach_sequence s where s.id = new.sequence_id and s.is_active) then
    raise exception 'That sequence is switched off' using errcode = 'check_violation';
  end if;
  select wait_days into v_first from outreach_step
   where sequence_id = new.sequence_id order by position limit 1;
  if v_first is null then
    raise exception 'That sequence has no emails yet' using errcode = 'check_violation';
  end if;
  new.status := 'active';
  new.next_position := 0;
  new.next_send_at := now() + make_interval(days => v_first);
  new.started_at := now();
  return new;
end;
$$;
revoke all on function outreach_enrollment_rules() from public;
create trigger outreach_enrollment_rules before insert on outreach_enrollment
  for each row execute function outreach_enrollment_rules();

-- ---------------------------------------------------------------------------
-- Sending (the worker)
-- ---------------------------------------------------------------------------

-- Stops what should stop, then returns the steps due now, with what the
-- email needs. Stopping first means a reply that arrived since the last pass
-- is honoured before anything else is sent.
create function outreach_due(p_limit integer)
returns table (enrollment_id uuid, org_id uuid, step_position integer, step_count integer,
               subject text, body text, first_name text, job_title text, sender_name text,
               org_name text)
language plpgsql security definer
set search_path = public, pg_temp
as $$
#variable_conflict use_column
begin
  update outreach_enrollment e
     set status = 'stopped', ended_at = now(),
         stop_reason = x.reason
    from (
      select e2.id,
             case
               when exists (select 1 from candidate c where c.id = e2.candidate_id and c.redacted_at is not null)
                 then 'erased'
               when exists (select 1 from consent_record r
                             where r.candidate_id = e2.candidate_id and r.purpose = 'marketing'
                               and not r.granted and r.occurred_at >= e2.started_at)
                 then 'opted_out'
               when exists (select 1 from message m join conversation v on v.id = m.conversation_id
                             where v.candidate_id = e2.candidate_id and m.direction = 'inbound'
                               and m.created_at >= e2.started_at)
                 then 'replied'
               when exists (select 1 from application a
                             where a.candidate_id = e2.candidate_id and not a.is_prospect
                               and a.created_at >= e2.started_at)
                 then 'applied'
               when e2.sender_id is null or not exists (
                      select 1 from membership m where m.org_id = e2.org_id
                         and m.user_id = e2.sender_id and m.is_active
                         and m.role in ('owner', 'admin', 'recruiter'))
                 then 'sender_left'
               when not exists (select 1 from candidate_email ce where ce.candidate_id = e2.candidate_id)
                 then 'no_email'
             end as reason
        from outreach_enrollment e2
       where e2.status = 'active'
    ) x
   where e.id = x.id and x.reason is not null;

  return query
    select e.id, e.org_id, s.position,
           (select count(*)::int from outreach_step z where z.sequence_id = e.sequence_id),
           s.subject, s.body,
           coalesce(c.preferred_name, c.first_name), j.title, u.full_name, o.name
      from outreach_enrollment e
      join outreach_step s on s.sequence_id = e.sequence_id and s.position = e.next_position
      join candidate c on c.id = e.candidate_id
      join organization o on o.id = e.org_id
      left join job j on j.id = e.job_id
      left join app_user u on u.id = e.sender_id
     where e.status = 'active' and e.next_send_at <= now()
     order by e.next_send_at
     limit p_limit;
end;
$$;

-- Writes one step as a queued message from the person who started it, notes
-- it was sent, and moves the enrollment on or finishes it. The outbox then
-- sends it like any other message.
create function outreach_queue_step(
  p_enrollment uuid, p_position integer, p_subject text, p_body text, p_stop_hash text
) returns boolean
language plpgsql security definer
set search_path = public, pg_temp
as $$
declare
  e            outreach_enrollment;
  v_email      citext;
  v_from       citext;
  v_conversation uuid;
  v_message    uuid;
  v_next       outreach_step;
begin
  select * into e from outreach_enrollment where id = p_enrollment for update;
  if e.id is null or e.status <> 'active' or e.next_position <> p_position then
    return false;
  end if;
  select x.email into v_email from candidate_email x
   where x.candidate_id = e.candidate_id order by x.is_primary desc, x.email limit 1;
  select u.email into v_from from app_user u where u.id = e.sender_id;
  if v_email is null or v_from is null then
    update outreach_enrollment set status = 'stopped', ended_at = now(),
           stop_reason = case when v_email is null then 'no_email' else 'sender_left' end
     where id = e.id;
    return false;
  end if;

  select v.id into v_conversation from conversation v
   where v.candidate_id = e.candidate_id and not v.is_archived
   order by v.created_at desc limit 1;
  if v_conversation is null then
    insert into conversation (org_id, candidate_id, subject) values (e.org_id, e.candidate_id, p_subject)
    returning id into v_conversation;
  end if;
  insert into message (org_id, conversation_id, direction, status, from_address, to_addresses,
                       subject, body_text, sent_by)
  values (e.org_id, v_conversation, 'outbound', 'queued', v_from, array[v_email::text],
          p_subject, p_body, e.sender_id)
  returning id into v_message;
  insert into outreach_send (org_id, enrollment_id, position, message_id)
  values (e.org_id, e.id, p_position, v_message);
  insert into outreach_stop_token (token_hash, org_id, candidate_id)
  values (p_stop_hash, e.org_id, e.candidate_id);

  select * into v_next from outreach_step
   where sequence_id = e.sequence_id and position > p_position order by position limit 1;
  if v_next.id is null then
    update outreach_enrollment set status = 'finished', ended_at = now(),
           next_position = p_position + 1, next_send_at = null
     where id = e.id;
  else
    update outreach_enrollment set next_position = v_next.position,
           next_send_at = now() + make_interval(days => v_next.wait_days)
     where id = e.id;
  end if;
  return true;
end;
$$;

-- ---------------------------------------------------------------------------
-- Stopping the emails (the person contacted)
-- ---------------------------------------------------------------------------

create function outreach_stop_page(p_token_hash text) returns jsonb
language plpgsql stable security definer
set search_path = public, pg_temp
as $$
declare
  t outreach_stop_token;
begin
  select * into t from outreach_stop_token where token_hash = p_token_hash;
  if t.token_hash is null then
    raise exception 'No such link' using errcode = 'no_data_found';
  end if;
  return jsonb_build_object(
    'organization', (select name from organization where id = t.org_id),
    'stopped', (select r.granted is false from consent_record r
                 where r.candidate_id = t.candidate_id and r.purpose = 'marketing'
                 order by r.occurred_at desc limit 1) is true);
end;
$$;

create function outreach_stop(p_token_hash text, p_ip inet, p_user_agent text) returns void
language plpgsql security definer
set search_path = public, pg_temp
as $$
declare
  t outreach_stop_token;
begin
  select * into t from outreach_stop_token where token_hash = p_token_hash;
  if t.token_hash is null then
    raise exception 'No such link' using errcode = 'no_data_found';
  end if;
  insert into consent_record (org_id, candidate_id, purpose, granted, captured_via, ip_address,
                              user_agent, evidence)
  values (t.org_id, t.candidate_id, 'marketing', false, 'outreach_stop_link', p_ip,
          left(p_user_agent, 500), jsonb_build_object('source', 'outreach email'));
  update outreach_enrollment set status = 'stopped', stop_reason = 'opted_out', ended_at = now()
   where candidate_id = t.candidate_id and status = 'active';
end;
$$;

do $$ declare f text; begin
  foreach f in array array['outreach_due(integer)',
    'outreach_queue_step(uuid, integer, text, text, text)',
    'outreach_stop_page(text)', 'outreach_stop(text, inet, text)'] loop
    execute format('revoke all on function %s from public', f);
    execute format('grant execute on function %s to ats_app', f);
  end loop;
end $$;

-- ---------------------------------------------------------------------------
-- What goes with the candidate
-- ---------------------------------------------------------------------------

alter function candidate_export(uuid) rename to candidate_export_before_outreach;
revoke all on function candidate_export_before_outreach(uuid) from public, ats_app;

create function candidate_export(p_candidate uuid) returns jsonb
language plpgsql stable security definer
set search_path = public, pg_temp
as $$
declare
  v_base jsonb := candidate_export_before_outreach(p_candidate);
begin
  return v_base || jsonb_build_object('outreach', coalesce((
    select jsonb_agg(jsonb_build_object('sequence', s.name::text, 'started_at', e.started_at,
                                        'status', e.status, 'stop_reason', e.stop_reason,
                                        'emails_sent', (select count(*) from outreach_send x
                                                         where x.enrollment_id = e.id))
                     order by e.started_at)
      from outreach_enrollment e join outreach_sequence s on s.id = e.sequence_id
     where e.candidate_id = any(candidate_family(p_candidate))), '[]'::jsonb));
end;
$$;
revoke all on function candidate_export(uuid) from public;
grant execute on function candidate_export(uuid) to ats_app;

alter function erase_candidate_internal(uuid, text, uuid, uuid)
  rename to erase_candidate_before_outreach;
revoke all on function erase_candidate_before_outreach(uuid, text, uuid, uuid) from public, ats_app;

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
  v_erased := erase_candidate_before_outreach(p_candidate, p_reason, p_dsr, p_actor);
  if v_erased > 0 then
    delete from outreach_enrollment where candidate_id = any(v_family);
    delete from outreach_stop_token where candidate_id = any(v_family);
  end if;
  return v_erased;
end;
$$;
revoke all on function erase_candidate_internal(uuid, text, uuid, uuid) from public;
