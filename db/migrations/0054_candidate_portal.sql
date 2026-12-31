-- 0054_candidate_portal.sql
-- A portal where candidates follow their applications, without an account.
--
-- A candidate asks for a sign-in link on an organization's careers site, or
-- the hiring team creates one. Either way the link is single use and short
-- lived, and exchanging it starts a portal session held in its own cookie. The
-- portal belongs to an organization and an email address: it shows every
-- candidate record in that organization, and anyone merged into one, that
-- carries the address. Removing the address from a record removes the access.
--
-- Asking for a link answers the same whether or not the address is known, so
-- the form cannot be used to find out who applied.
--
-- Candidates never touch tables directly. Every read and change goes through a
-- function here that checks the session first, records what the candidate did,
-- and shows them coarse statuses rather than the hiring team's internal stages.

create table candidate_portal_link (
  id           uuid primary key default uuid_generate_v7(),
  org_id       uuid not null references organization(id) on delete cascade,
  email        citext not null,
  token_hash   char(64) not null unique,
  -- A member who created the link to share it; null when the candidate asked.
  created_by   uuid references app_user(id) on delete set null,
  created_at   timestamptz not null default now(),
  expires_at   timestamptz not null,
  consumed_at  timestamptz
);
create index on candidate_portal_link (expires_at) where consumed_at is null;

create table candidate_portal_session (
  id           uuid primary key default uuid_generate_v7(),
  org_id       uuid not null references organization(id) on delete cascade,
  email        citext not null,
  token_hash   char(64) not null unique,
  created_at   timestamptz not null default now(),
  expires_at   timestamptz not null,
  last_seen_at timestamptz not null default now(),
  revoked_at   timestamptz
);

-- Email ATS sends on its own behalf rather than a member's: a portal sign-in
-- link is not correspondence with the hiring team, and has no sender whose
-- permissions the message outbox could check. The body holds a live link, so
-- it is cleared once sent, and never sent after it stops mattering.
create table system_email (
  id            uuid primary key default uuid_generate_v7(),
  org_id        uuid not null references organization(id) on delete cascade,
  purpose       text not null,
  to_address    citext not null,
  subject       text not null,
  body_text     text,
  status        text not null default 'queued'
                check (status in ('queued', 'sending', 'sent', 'failed', 'expired')),
  send_before   timestamptz not null,
  created_at    timestamptz not null default now(),
  started_at    timestamptz,
  sent_at       timestamptz,
  failed_reason text,
  constraint system_email_body check (status not in ('queued', 'sending') or body_text is not null)
);
create index on system_email (created_at) where status = 'queued';

-- Requests for links, counted per address and per network address.
create table candidate_portal_limit (
  key          text primary key,
  window_start timestamptz not null,
  attempts     integer not null
);

do $$ declare t text; begin
  foreach t in array array['candidate_portal_link', 'candidate_portal_session'] loop
    execute format('alter table %I enable row level security', t);
    execute format('alter table %I force row level security', t);
    execute format('create policy tenant_isolation on %I using (org_id = current_org_id())'
                   ' with check (org_id = current_org_id())', t);
  end loop;
end $$;
alter table candidate_portal_limit enable row level security;
alter table candidate_portal_limit force row level security;
alter table system_email enable row level security;
alter table system_email force row level security;
create policy tenant_isolation on system_email using (org_id = current_org_id())
  with check (org_id = current_org_id());

create function pending_system_emails(p_limit integer) returns setof uuid
language sql stable security definer set search_path = public, pg_temp as $$
  select id from system_email where status = 'queued' order by created_at limit p_limit;
$$;

-- Claims one email for sending, committing the attempt first, as the message
-- outbox does: a crash mid-send leaves it marked, never silently sent twice.
create function claim_system_email(p_id uuid)
returns table (to_address text, subject text, body_text text)
language plpgsql security definer set search_path = public, pg_temp as $$
begin
  update system_email set status = 'expired', body_text = null
   where id = p_id and status = 'queued' and send_before <= now();
  return query
    update system_email set status = 'sending', started_at = now()
     where id = p_id and status = 'queued'
     returning system_email.to_address::text, system_email.subject, system_email.body_text;
end $$;

create function finish_system_email(p_id uuid, p_sent boolean, p_reason text) returns void
language sql security definer set search_path = public, pg_temp as $$
  update system_email
     set status = case when p_sent then 'sent' else 'failed' end,
         sent_at = case when p_sent then now() end,
         failed_reason = p_reason, body_text = null
   where id = p_id and status = 'sending';
$$;

revoke all on function pending_system_emails(integer) from public;
revoke all on function claim_system_email(uuid) from public;
revoke all on function finish_system_email(uuid, boolean, text) from public;
grant execute on function pending_system_emails(integer) to ats_app;
grant execute on function claim_system_email(uuid) to ats_app;
grant execute on function finish_system_email(uuid, boolean, text) to ats_app;
-- No grants: the application reaches these tables only through the functions below.

-- ---------------------------------------------------------------------------
-- Who the portal is for
-- ---------------------------------------------------------------------------

create function portal_organization(p_slug citext) returns table (org_id uuid, name text)
language sql stable security definer set search_path = public, pg_temp as $$
  select id, name from organization where slug = p_slug;
$$;

-- Every candidate record the address reaches: records carrying it, and their
-- merge families. The merge functions read the tenant from the session, so
-- callers set it first.
create function portal_candidates(p_org uuid, p_email citext) returns uuid[]
language sql stable security definer set search_path = public, pg_temp as $$
  select coalesce(array_agg(distinct member), '{}')
    from candidate_email e
    join candidate c on c.id = e.candidate_id and c.org_id = p_org and c.redacted_at is null
    cross join lateral unnest(candidate_family(c.id)) as member
   where e.email = p_email;
$$;

create function portal_session_for(p_session_hash text)
returns table (session_id uuid, org_id uuid, email citext, candidates uuid[])
language plpgsql security definer set search_path = public, pg_temp as $$
declare s candidate_portal_session; v_candidates uuid[];
begin
  select * into s from candidate_portal_session
   where token_hash = p_session_hash and revoked_at is null and expires_at > now();
  if not found then
    raise exception 'Sign in to the candidate portal again' using errcode = 'insufficient_privilege';
  end if;
  -- The merge functions, and triggers on rows a candidate changes, read the tenant from the session.
  perform set_config('ats.org_id', s.org_id::text, true);
  v_candidates := portal_candidates(s.org_id, s.email);
  if cardinality(v_candidates) = 0 then
    raise exception 'Sign in to the candidate portal again' using errcode = 'insufficient_privilege';
  end if;
  if s.last_seen_at < now() - interval '5 minutes' then
    update candidate_portal_session set last_seen_at = now() where id = s.id;
  end if;
  return query select s.id, s.org_id, s.email, v_candidates;
end $$;

create function portal_admit(p_key text, p_limit integer) returns boolean
language plpgsql security definer set search_path = public, pg_temp as $$
declare v_attempts integer; v_window timestamptz := date_trunc('hour', now())
  + floor(extract(minute from now()) / 15) * interval '15 minutes';
begin
  insert into candidate_portal_limit (key, window_start, attempts)
  values (md5(p_key), v_window, 1)
  on conflict (key) do update
    set attempts = case when candidate_portal_limit.window_start = excluded.window_start
                        then candidate_portal_limit.attempts + 1 else 1 end,
        window_start = excluded.window_start
  returning attempts into v_attempts;
  return v_attempts <= p_limit;
end $$;

-- ---------------------------------------------------------------------------
-- Signing in
-- ---------------------------------------------------------------------------

-- A candidate asks for a link. Returns whether to report throttling; whether
-- the address is known is never returned. The email, carrying the link, is
-- queued only when it is.
create function portal_request_link(
  p_org uuid, p_email citext, p_ip text, p_token_hash text, p_subject text, p_body text
) returns boolean
language plpgsql security definer set search_path = public, pg_temp as $$
declare v_candidate uuid;
begin
  perform set_config('ats.org_id', p_org::text, true);
  if not portal_admit('email:' || p_org || ':' || lower(p_email::text), 5)
     or not portal_admit('ip:' || p_org || ':' || coalesce(p_ip, ''), 30) then
    return false;
  end if;
  select c.id into v_candidate
    from candidate_email e
    join candidate c on c.id = e.candidate_id and c.org_id = p_org and c.redacted_at is null
   where e.email = p_email
   order by e.is_primary desc, c.created_at
   limit 1;
  if v_candidate is null then
    return true;
  end if;
  insert into candidate_portal_link (org_id, email, token_hash, expires_at)
  values (p_org, p_email, p_token_hash, now() + interval '15 minutes');
  insert into system_email (org_id, purpose, to_address, subject, body_text, send_before)
  values (p_org, 'portal_sign_in', p_email, p_subject, p_body, now() + interval '15 minutes');
  return true;
end $$;

-- The hiring team creates a link to share. Needs access to the candidate.
create function portal_link_for_candidate(p_candidate uuid, p_token_hash text)
returns table (email text, expires_at timestamptz)
language plpgsql security definer set search_path = public, pg_temp as $$
declare v_email citext; v_expires timestamptz := now() + interval '3 days';
begin
  if current_user_id() is null or not can_access_candidate(p_candidate) then
    raise exception 'You cannot see this candidate' using errcode = 'insufficient_privilege';
  end if;
  select e.email into v_email from candidate_email e
   where e.candidate_id = any(candidate_family(p_candidate))
   order by e.is_primary desc, e.email limit 1;
  if v_email is null then
    raise exception 'Add an email address before creating a portal link'
      using errcode = 'restrict_violation';
  end if;
  insert into candidate_portal_link (org_id, email, token_hash, created_by, expires_at)
  values (current_org_id(), v_email, p_token_hash, current_user_id(), v_expires);
  insert into audit_log (org_id, actor_kind, actor_user_id, action, entity_type, entity_id)
  values (current_org_id(), 'user', current_user_id(), 'portal_link_created', 'candidate', p_candidate);
  return query select v_email::text, v_expires;
end $$;

create function portal_start_session(p_link_hash text, p_session_hash text)
returns table (org_id uuid, email text)
language plpgsql security definer set search_path = public, pg_temp as $$
declare l candidate_portal_link;
begin
  update candidate_portal_link set consumed_at = now()
   where token_hash = p_link_hash and consumed_at is null and expires_at > now()
   returning * into l;
  if not found then
    raise exception 'This sign-in link has expired or was already used. Ask for a new one'
      using errcode = 'insufficient_privilege';
  end if;
  perform set_config('ats.org_id', l.org_id::text, true);
  if cardinality(portal_candidates(l.org_id, l.email)) = 0 then
    raise exception 'This sign-in link has expired or was already used. Ask for a new one'
      using errcode = 'insufficient_privilege';
  end if;
  insert into candidate_portal_session (org_id, email, token_hash, expires_at)
  values (l.org_id, l.email, p_session_hash, now() + interval '7 days');
  return query select l.org_id, l.email::text;
end $$;

create function portal_sign_out(p_session_hash text) returns void
language sql security definer set search_path = public, pg_temp as $$
  update candidate_portal_session set revoked_at = now()
   where token_hash = p_session_hash and revoked_at is null;
$$;

-- ---------------------------------------------------------------------------
-- What the candidate sees
-- ---------------------------------------------------------------------------

create function portal_overview(p_session_hash text) returns jsonb
language plpgsql security definer set search_path = public, pg_temp as $$
declare s record;
begin
  select * into s from portal_session_for(p_session_hash);
  return jsonb_build_object(
    'email', s.email,
    'organization_name', (select name from organization where id = s.org_id),
    'name', (select nullif(trim(concat_ws(' ', coalesce(c.preferred_name, c.first_name), c.last_name)), '')
               from candidate c where c.id = any(s.candidates)
                and not exists (select 1 from candidate_merge m where m.loser_id = c.id)
               order by c.created_at limit 1),
    'applications', coalesce((
      select jsonb_agg(jsonb_build_object(
               'application_id', a.id, 'job_title', j.title, 'applied_at', a.applied_at,
               'status', case
                 when a.status = 'hired' then 'Hired'
                 when a.status = 'withdrawn' then 'Withdrawn'
                 when a.status = 'rejected' and exists (select 1 from offer o
                        where o.application_id = a.id and o.status = 'declined') then 'Offer declined'
                 when a.status = 'rejected' then 'Not progressing'
                 when exists (select 1 from offer o where o.application_id = a.id
                                and o.status = 'accepted') then 'Offer accepted'
                 when exists (select 1 from offer o where o.application_id = a.id
                                and o.status = 'extended') then 'Offer made'
                 when exists (select 1 from interview i where i.application_id = a.id
                                and i.status in ('scheduled', 'rescheduled', 'completed')) then 'Interviewing'
                 else 'Under review'
               end,
               'can_withdraw', a.status in ('active', 'on_hold'))
             order by a.applied_at desc)
        from application a join job j on j.id = a.job_id
       where a.candidate_id = any(s.candidates)), '[]'::jsonb),
    'interviews', coalesce((
      select jsonb_agg(jsonb_build_object(
               'job_title', j.title, 'title', i.title, 'kind', i.kind,
               'starts_at', i.scheduled_start, 'ends_at', i.scheduled_end, 'timezone', i.timezone,
               'location', i.location_text, 'video_url', i.video_url)
             order by i.scheduled_start)
        from interview i
        join application a on a.id = i.application_id
        join job j on j.id = a.job_id
       where a.candidate_id = any(s.candidates) and a.status in ('active', 'on_hold')
         and i.status in ('scheduled', 'rescheduled')
         and i.scheduled_start > now() - interval '12 hours'), '[]'::jsonb),
    'offers', coalesce((
      select jsonb_agg(jsonb_build_object(
               'letter_id', l.id, 'job_title', j.title, 'status', l.status, 'sent_at', l.sent_at,
               'expires_at', l.expires_at, 'signed_at', l.signed_at, 'declined_at', l.declined_at)
             order by l.sent_at desc)
        from offer_letter l
        join offer o on o.id = l.offer_id
        join application a on a.id = o.application_id
        join job j on j.id = a.job_id
       where a.candidate_id = any(s.candidates) and l.status in ('sent', 'signed', 'declined')),
      '[]'::jsonb),
    'keep_on_file', coalesce((
      select r.granted from consent_record r
       where r.candidate_id = any(s.candidates) and r.purpose = 'talent_pool'
       order by r.occurred_at desc limit 1), false),
    'data_requests', coalesce((
      select jsonb_agg(jsonb_build_object('kind', d.kind, 'status', d.status,
                                          'received_at', d.received_at, 'due_at', d.due_at)
             order by d.received_at desc)
        from dsr_request d
       where d.org_id = s.org_id and d.subject_email = s.email
         and d.received_at > now() - interval '1 year'), '[]'::jsonb),
    'withdrawal_reasons', coalesce((
      select jsonb_agg(jsonb_build_object('id', r.id, 'label', r.label,
                                          'requires_note', r.requires_note) order by r.position)
        from reason_code r
       where r.org_id = s.org_id and r.category = 'withdrawal' and r.is_active
         -- The team's own explanation, not something a candidate chooses.
         and r.code <> 'unresponsive'), '[]'::jsonb)
  );
end $$;

-- ---------------------------------------------------------------------------
-- What the candidate may do
-- ---------------------------------------------------------------------------

create function portal_withdraw(p_session_hash text, p_application uuid, p_reason uuid, p_note text)
returns void language plpgsql security definer set search_path = public, pg_temp as $$
declare s record; v_app application; v_reason reason_code;
begin
  select * into s from portal_session_for(p_session_hash);
  select * into v_app from application
   where id = p_application and candidate_id = any(s.candidates) for update;
  if not found then
    raise exception 'No such application' using errcode = 'no_data_found';
  end if;
  if v_app.status not in ('active', 'on_hold') then
    raise exception 'This application is already closed' using errcode = 'restrict_violation';
  end if;
  select * into v_reason from reason_code
   where id = p_reason and org_id = s.org_id and category = 'withdrawal' and is_active
     and code <> 'unresponsive';
  if not found then
    raise exception 'Choose a reason' using errcode = 'check_violation';
  end if;
  if v_reason.requires_note and nullif(trim(p_note), '') is null then
    raise exception 'Tell us a little more about that reason' using errcode = 'check_violation';
  end if;
  insert into decision (org_id, application_id, decision_type, reason_code_id, note, actor_kind)
  values (s.org_id, v_app.id, 'withdraw', v_reason.id,
          coalesce(nullif(trim(p_note), ''), 'Withdrawn by the candidate in the portal.'), 'candidate');
  update offer_letter l set status = 'void', voided_at = now(),
         void_reason = 'The candidate withdrew their application'
    from offer o
   where o.id = l.offer_id and o.application_id = v_app.id and l.status in ('draft', 'sent');
  insert into audit_log (org_id, actor_kind, action, entity_type, entity_id, after)
  values (s.org_id, 'candidate', 'portal_withdraw', 'application', v_app.id,
          jsonb_build_object('reason', v_reason.label));
end $$;

-- The token hash of a letter the candidate may read, so the portal can use the
-- same signing functions as the emailed link.
create function portal_letter(p_session_hash text, p_letter uuid) returns text
language plpgsql security definer set search_path = public, pg_temp as $$
declare s record; v_hash text;
begin
  select * into s from portal_session_for(p_session_hash);
  select l.token_hash into v_hash
    from offer_letter l join offer o on o.id = l.offer_id
    join application a on a.id = o.application_id
   where l.id = p_letter and a.candidate_id = any(s.candidates)
     and l.status in ('sent', 'signed', 'declined');
  if v_hash is null then
    raise exception 'This offer letter is no longer available' using errcode = 'no_data_found';
  end if;
  return v_hash;
end $$;

create function portal_request_data(p_session_hash text, p_kind dsr_kind) returns void
language plpgsql security definer set search_path = public, pg_temp as $$
declare s record; v_existing uuid; v_request uuid;
begin
  select * into s from portal_session_for(p_session_hash);
  if p_kind not in ('access', 'erasure') then
    raise exception 'Ask for a copy of your data or for it to be deleted'
      using errcode = 'check_violation';
  end if;
  select id into v_existing from dsr_request
   where org_id = s.org_id and subject_email = s.email and kind = p_kind
     and status not in ('completed', 'refused');
  if v_existing is not null then
    return;
  end if;
  insert into dsr_request (org_id, candidate_id, subject_email, kind, due_at, notes)
  values (s.org_id, canonical_candidate(s.candidates[1]), s.email, p_kind,
          now() + interval '1 month', 'Requested by the candidate in the candidate portal.')
  returning id into v_request;
  insert into audit_log (org_id, actor_kind, action, entity_type, entity_id, after)
  values (s.org_id, 'candidate', 'portal_data_request', 'dsr_request', v_request,
          jsonb_build_object('kind', p_kind));
end $$;

create function portal_keep_on_file(p_session_hash text, p_keep boolean, p_ip inet, p_user_agent text)
returns void language plpgsql security definer set search_path = public, pg_temp as $$
declare s record;
begin
  select * into s from portal_session_for(p_session_hash);
  insert into consent_record (org_id, candidate_id, purpose, granted, captured_via, ip_address,
                              user_agent)
  select s.org_id, c.id, 'talent_pool', p_keep, 'candidate portal', p_ip, left(p_user_agent, 500)
    from candidate c where c.id = any(s.candidates)
     and not exists (select 1 from candidate_merge m where m.loser_id = c.id);
end $$;

do $$ declare f text; begin
  foreach f in array array[
    'portal_organization(citext)', 'portal_candidates(uuid, citext)',
    'portal_session_for(text)', 'portal_admit(text, integer)',
    'portal_request_link(uuid, citext, text, text, text, text)',
    'portal_link_for_candidate(uuid, text)', 'portal_start_session(text, text)',
    'portal_sign_out(text)', 'portal_overview(text)', 'portal_withdraw(text, uuid, uuid, text)',
    'portal_letter(text, uuid)', 'portal_request_data(text, dsr_kind)',
    'portal_keep_on_file(text, boolean, inet, text)'
  ] loop
    execute format('revoke all on function %s from public', f);
  end loop;
end $$;
grant execute on function portal_organization(citext) to ats_app;
grant execute on function portal_request_link(uuid, citext, text, text, text, text) to ats_app;
grant execute on function portal_link_for_candidate(uuid, text) to ats_app;
grant execute on function portal_start_session(text, text) to ats_app;
grant execute on function portal_sign_out(text) to ats_app;
grant execute on function portal_overview(text) to ats_app;
grant execute on function portal_withdraw(text, uuid, uuid, text) to ats_app;
grant execute on function portal_letter(text, uuid) to ats_app;
grant execute on function portal_request_data(text, dsr_kind) to ats_app;
grant execute on function portal_keep_on_file(text, boolean, inet, text) to ats_app;

-- Erasure ends the person's portal sessions and links along with everything else.
alter function erase_candidate_internal(uuid, text, uuid, uuid) rename to erase_candidate_before_portal;
revoke all on function erase_candidate_before_portal(uuid, text, uuid, uuid) from public, ats_app;

create function erase_candidate_internal(
  p_candidate uuid, p_reason text, p_dsr uuid, p_actor uuid
) returns integer
language plpgsql security definer set search_path = public, pg_temp as $$
declare
  v_org    uuid;
  v_emails citext[];
  v_erased integer;
begin
  select org_id into v_org from candidate where id = p_candidate;
  v_emails := array(select email from candidate_email
                     where candidate_id = any(candidate_family(p_candidate)));
  v_erased := erase_candidate_before_portal(p_candidate, p_reason, p_dsr, p_actor);
  if v_erased > 0 then
    delete from candidate_portal_session where org_id = v_org and email = any(v_emails);
    delete from candidate_portal_link where org_id = v_org and email = any(v_emails);
    delete from system_email where org_id = v_org and to_address = any(v_emails);
  end if;
  return v_erased;
end $$;
revoke all on function erase_candidate_internal(uuid, text, uuid, uuid) from public;
