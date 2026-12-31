-- 0138_agency_portal.sql
-- Recruitment agencies: outside recruiters put people forward for the roles
-- they were given, and follow what became of each, without an account.
--
-- An agency recruiter is not a member. Membership, even the 'limited' role,
-- reads whatever the tenant leaves open to every colleague: departments, team
-- names, open roles. Someone outside the company is owed none of that. So an
-- agency works the way a candidate does (0054): a sign-in link by email, a
-- session in its own cookie, and functions here that check the session first
-- and return narrow answers. An agency sees the roles it was given, the people
-- it submitted, and a broad outcome for each. Never stages, notes, scores,
-- reasons, colleagues, or anyone another agency or the company itself found.
--
-- The hiring team keeps agencies, their contacts and their roles through
-- ordinary row-level security.

create table agency (
  id          uuid primary key default uuid_generate_v7(),
  org_id      uuid not null references organization(id) on delete cascade,
  name        text not null check (length(btrim(name)) between 1 and 120),
  -- What was agreed: fee, replacement period, who to invoice. Shown to the
  -- hiring team only.
  terms       text check (length(terms) <= 4000),
  is_active   boolean not null default true,
  created_by  uuid references app_user(id) on delete set null,
  created_at  timestamptz not null default now(),
  updated_at  timestamptz not null default now(),
  unique (org_id, id)
);
create unique index agency_name_once on agency (org_id, lower(btrim(name)));

-- The people at an agency who may sign in. One address belongs to one agency.
create table agency_contact (
  id          uuid primary key default uuid_generate_v7(),
  org_id      uuid not null references organization(id) on delete cascade,
  agency_id   uuid not null,
  email       citext not null check (email::text ~ '^[^[:space:]@]+@[^[:space:]@]+\.[^[:space:]@]+$'),
  full_name   text not null check (length(btrim(full_name)) between 1 and 200),
  is_active   boolean not null default true,
  created_by  uuid references app_user(id) on delete set null,
  created_at  timestamptz not null default now(),
  unique (org_id, email),
  unique (org_id, id),
  foreign key (org_id, agency_id) references agency(org_id, id) on delete cascade
);
create index on agency_contact (agency_id);

-- The roles an agency works on. Nothing else is shown to it.
create table agency_job (
  org_id      uuid not null references organization(id) on delete cascade,
  agency_id   uuid not null,
  job_id      uuid not null,
  added_by    uuid references app_user(id) on delete set null,
  created_at  timestamptz not null default now(),
  primary key (agency_id, job_id),
  foreign key (org_id, agency_id) references agency(org_id, id) on delete cascade,
  foreign key (org_id, job_id) references job(org_id, id) on delete cascade
);
create index on agency_job (job_id);

create table agency_submission (
  id               uuid primary key default uuid_generate_v7(),
  org_id           uuid not null references organization(id) on delete cascade,
  agency_id        uuid not null,
  contact_id       uuid references agency_contact(id) on delete set null,
  job_id           uuid not null,
  candidate_id     uuid not null references candidate(id) on delete cascade,
  application_id   uuid references application(id) on delete set null,
  -- The name as the agency typed it; a matched record may carry another.
  candidate_name   text not null check (length(candidate_name) <= 201),
  note             text check (length(note) <= 4000),
  -- The agency's word that the person agreed to be put forward to this employer.
  candidate_agreed boolean not null,
  -- The person was already live on this role when the agency sent them: the
  -- agency did not introduce them. The agency is told only that.
  already_on_role  boolean not null default false,
  -- The organization already had a record for this address, on any role.
  known_before     boolean not null default false,
  created_at       timestamptz not null default now(),
  foreign key (org_id, agency_id) references agency(org_id, id) on delete cascade,
  foreign key (org_id, job_id) references job(org_id, id) on delete cascade,
  foreign key (org_id, application_id) references application(org_id, id)
);
create unique index agency_submission_once on agency_submission (agency_id, job_id, candidate_id);
create index on agency_submission (candidate_id);
create index on agency_submission (org_id, agency_id, created_at desc);
create index on agency_submission (application_id) where application_id is not null;

create table agency_portal_link (
  id           uuid primary key default uuid_generate_v7(),
  org_id       uuid not null references organization(id) on delete cascade,
  contact_id   uuid not null references agency_contact(id) on delete cascade,
  token_hash   char(64) not null unique,
  -- A member who sent the link as an invitation; null when the contact asked.
  created_by   uuid references app_user(id) on delete set null,
  created_at   timestamptz not null default now(),
  expires_at   timestamptz not null,
  consumed_at  timestamptz
);
create index on agency_portal_link (expires_at) where consumed_at is null;

create table agency_portal_session (
  id           uuid primary key default uuid_generate_v7(),
  org_id       uuid not null references organization(id) on delete cascade,
  contact_id   uuid not null references agency_contact(id) on delete cascade,
  token_hash   char(64) not null unique,
  created_at   timestamptz not null default now(),
  expires_at   timestamptz not null,
  last_seen_at timestamptz not null default now(),
  revoked_at   timestamptz
);

do $$ declare t text; begin
  foreach t in array array['agency', 'agency_contact', 'agency_job', 'agency_submission',
                           'agency_portal_link', 'agency_portal_session'] loop
    execute format('alter table %I enable row level security', t);
    execute format('alter table %I force row level security', t);
    execute format('create policy tenant_isolation on %I using (org_id = current_org_id())'
                   ' with check (org_id = current_org_id())', t);
  end loop;
end $$;

-- ---------------------------------------------------------------------------
-- The hiring team's side
-- ---------------------------------------------------------------------------

-- Agencies are a recruiting arrangement: owners, administrators and recruiters
-- keep them. Hiring managers and interviewers meet an agency only as the source
-- of a candidate they can already see.
-- plpgsql, not sql: a policy calls this for every row, and a security definer
-- sql function is planned again on each call.
create function can_manage_agencies() returns boolean
language plpgsql stable security definer set search_path = public, pg_temp as $$
begin
  return exists (select 1 from membership m
                  where m.org_id = current_org_id() and m.user_id = current_user_id()
                    and m.is_active and m.role in ('owner', 'admin', 'recruiter'));
end $$;
revoke all on function can_manage_agencies() from public;
grant execute on function can_manage_agencies() to ats_app;

create policy agency_team on agency as restrictive
  using (can_manage_agencies()) with check (can_manage_agencies());
create policy agency_contact_team on agency_contact as restrictive
  using (can_manage_agencies()) with check (can_manage_agencies());
-- Giving an agency a role is a decision about that role.
create policy agency_job_read on agency_job as restrictive for select
  using (can_manage_agencies());
create policy agency_job_insert on agency_job as restrictive for insert
  with check (can_manage_agencies() and can_manage_job(job_id));
create policy agency_job_delete on agency_job as restrictive for delete
  using (can_manage_agencies() and can_manage_job(job_id));
-- A submission is as private as the candidate.
create policy agency_submission_read on agency_submission as restrictive for select
  using (can_access_candidate(candidate_id));

grant select, insert, update, delete on agency, agency_contact to ats_app;
grant select, insert, delete on agency_job to ats_app;
grant select on agency_submission to ats_app;
-- Links and sessions: no grants. The application reaches them through the
-- functions below.

-- When a contact last opened the portal, so the team can tell an invitation
-- that was never used. Sessions themselves stay out of reach.
create function agency_contact_last_seen(p_contact uuid) returns timestamptz
language sql stable security definer set search_path = public, pg_temp as $$
  select max(s.last_seen_at) from agency_portal_session s
   where s.contact_id = p_contact and s.org_id = current_org_id() and can_manage_agencies();
$$;
revoke all on function agency_contact_last_seen(uuid) from public;
grant execute on function agency_contact_last_seen(uuid) to ats_app;

-- The agency a candidate came through, by name, for anyone who can see the
-- candidate. The agency table itself is for those who keep agencies.
create function candidate_agency_submissions(p_candidate uuid)
returns table (submission_id uuid, agency_name text, contact_name text, job_id uuid,
               job_title text, note text, already_on_role boolean, known_before boolean,
               submitted_at timestamptz)
language sql stable security definer set search_path = public, pg_temp as $$
  select s.id, a.name, c.full_name, s.job_id,
         case when can_view_job(s.job_id) then j.title end,
         s.note, s.already_on_role, s.known_before, s.created_at
    from agency_submission s
    join agency a on a.id = s.agency_id
    left join agency_contact c on c.id = s.contact_id
    join job j on j.id = s.job_id
   where s.org_id = current_org_id()
     and s.candidate_id = any(candidate_family(p_candidate))
     and can_access_candidate(p_candidate)
   order by s.created_at desc, s.id desc;
$$;
revoke all on function candidate_agency_submissions(uuid) from public;
grant execute on function candidate_agency_submissions(uuid) to ats_app;

-- ---------------------------------------------------------------------------
-- Signing in
-- ---------------------------------------------------------------------------

create function agency_session_for(p_session_hash text)
returns table (session_id uuid, org_id uuid, agency_id uuid, contact_id uuid)
language plpgsql security definer set search_path = public, pg_temp as $$
declare s agency_portal_session; c agency_contact;
begin
  select * into s from agency_portal_session
   where token_hash = p_session_hash and revoked_at is null and expires_at > now();
  if not found then
    raise exception 'Sign in to the agency portal again' using errcode = 'insufficient_privilege';
  end if;
  -- Triggers on the rows a submission writes read the tenant from the session.
  perform set_config('ats.org_id', s.org_id::text, true);
  -- Switching a contact or an agency off ends what they can reach at once.
  select k.* into c from agency_contact k join agency a on a.id = k.agency_id
   where k.id = s.contact_id and k.is_active and a.is_active;
  if not found then
    raise exception 'Sign in to the agency portal again' using errcode = 'insufficient_privilege';
  end if;
  if s.last_seen_at < now() - interval '5 minutes' then
    update agency_portal_session set last_seen_at = now() where id = s.id;
  end if;
  return query select s.id, s.org_id, c.agency_id, c.id;
end $$;

-- A contact asks for a link. Returns whether to report throttling; whether the
-- address belongs to an agency is never returned.
create function agency_request_link(
  p_org uuid, p_email citext, p_ip text, p_token_hash text, p_subject text, p_body text
) returns boolean
language plpgsql security definer set search_path = public, pg_temp as $$
declare v_contact uuid;
begin
  perform set_config('ats.org_id', p_org::text, true);
  if not portal_admit('agency-email:' || p_org || ':' || lower(p_email::text), 5)
     or not portal_admit('agency-ip:' || p_org || ':' || coalesce(p_ip, ''), 30) then
    return false;
  end if;
  select k.id into v_contact from agency_contact k join agency a on a.id = k.agency_id
   where k.org_id = p_org and k.email = p_email and k.is_active and a.is_active;
  if v_contact is null then
    return true;
  end if;
  insert into agency_portal_link (org_id, contact_id, token_hash, expires_at)
  values (p_org, v_contact, p_token_hash, now() + interval '15 minutes');
  insert into system_email (org_id, purpose, to_address, subject, body_text, send_before)
  values (p_org, 'agency_sign_in', p_email, p_subject, p_body, now() + interval '15 minutes');
  return true;
end $$;

-- The hiring team invites a contact: the same single-use link, good for three
-- days, emailed to the address on the contact and to nowhere else.
create function agency_invite(p_contact uuid, p_token_hash text, p_subject text, p_body text)
returns table (email text, expires_at timestamptz)
language plpgsql security definer set search_path = public, pg_temp as $$
declare c agency_contact; v_expires timestamptz := now() + interval '3 days';
begin
  if current_user_id() is null or not can_manage_agencies() then
    raise exception 'You cannot invite agency contacts' using errcode = 'insufficient_privilege';
  end if;
  select k.* into c from agency_contact k join agency a on a.id = k.agency_id
   where k.id = p_contact and k.org_id = current_org_id() and k.is_active and a.is_active;
  if not found then
    raise exception 'agency_contact: That contact is switched off, or its agency is'
      using errcode = 'restrict_violation';
  end if;
  insert into agency_portal_link (org_id, contact_id, token_hash, created_by, expires_at)
  values (c.org_id, c.id, p_token_hash, current_user_id(), v_expires);
  insert into system_email (org_id, purpose, to_address, subject, body_text, send_before)
  values (c.org_id, 'agency_invitation', c.email, p_subject, p_body, v_expires);
  insert into audit_log (org_id, actor_kind, actor_user_id, action, entity_type, entity_id)
  values (c.org_id, 'user', current_user_id(), 'agency_contact_invited', 'agency_contact', c.id);
  return query select c.email::text, v_expires;
end $$;

create function agency_start_session(p_link_hash text, p_session_hash text) returns uuid
language plpgsql security definer set search_path = public, pg_temp as $$
declare l agency_portal_link;
begin
  update agency_portal_link set consumed_at = now()
   where token_hash = p_link_hash and consumed_at is null and expires_at > now()
   returning * into l;
  if not found or not exists (
    select 1 from agency_contact k join agency a on a.id = k.agency_id
     where k.id = l.contact_id and k.is_active and a.is_active
  ) then
    raise exception 'This sign-in link has expired or was already used. Ask for a new one'
      using errcode = 'insufficient_privilege';
  end if;
  insert into agency_portal_session (org_id, contact_id, token_hash, expires_at)
  values (l.org_id, l.contact_id, p_session_hash, now() + interval '7 days');
  return l.contact_id;
end $$;

create function agency_sign_out(p_session_hash text) returns void
language sql security definer set search_path = public, pg_temp as $$
  update agency_portal_session set revoked_at = now()
   where token_hash = p_session_hash and revoked_at is null;
$$;

-- ---------------------------------------------------------------------------
-- What an agency sees
-- ---------------------------------------------------------------------------

-- The roles it was given that are open, and its own submissions. 'in_process'
-- means someone on the hiring team has acted; which action, and why, stays
-- with them. For someone who was already on the role, the agency is told that
-- and nothing of how they are doing: that outcome is not the agency's.
create function agency_overview(p_session_hash text) returns jsonb
language plpgsql security definer set search_path = public, pg_temp as $$
declare v record;
begin
  select * into v from agency_session_for(p_session_hash);
  return jsonb_build_object(
    'organization_name', (select name from organization where id = v.org_id),
    'organization_slug', (select slug::text from organization where id = v.org_id),
    'agency_name', (select name from agency where id = v.agency_id),
    'contact_name', (select full_name from agency_contact where id = v.contact_id),
    'email', (select email::text from agency_contact where id = v.contact_id),
    'jobs', coalesce((
      select jsonb_agg(jsonb_build_object(
               'job_id', j.id, 'title', j.title, 'reference', j.reference,
               'department', d.name, 'is_remote', j.is_remote,
               'employment_type', j.employment_type::text,
               'locations', coalesce((select jsonb_agg(l.name order by l.name)
                                        from job_location jl join location l on l.id = jl.location_id
                                       where jl.job_id = j.id), '[]'::jsonb),
               'description_md', j.description_md)
             order by j.title, j.reference)
        from agency_job aj
        join job j on j.id = aj.job_id
        left join department d on d.id = j.department_id
       where aj.agency_id = v.agency_id and j.status = 'open'
         and exists (select 1 from job_stage s where s.job_id = j.id and not s.is_terminal)
    ), '[]'::jsonb),
    'submissions', coalesce((
      select jsonb_agg(jsonb_build_object(
               'submission_id', s.id, 'job_id', s.job_id, 'job_title', j.title,
               'candidate_name', case when c.redacted_at is null then s.candidate_name end,
               'submitted_by', k.full_name, 'submitted_at', s.created_at,
               'progress', case
                 when s.already_on_role then 'already_on_role'
                 when a.id is null then 'not_progressing'
                 when a.status = 'hired' then 'hired'
                 when a.status in ('rejected', 'withdrawn') then 'not_progressing'
                 when exists (select 1 from decision x
                               where x.application_id = a.id and x.decision_type <> 'apply')
                   then 'in_process'
                 else 'submitted' end)
             order by s.created_at desc, s.id desc)
        from agency_submission s
        join job j on j.id = s.job_id
        join candidate c on c.id = s.candidate_id
        left join application a on a.id = s.application_id
        left join agency_contact k on k.id = s.contact_id
       where s.agency_id = v.agency_id
    ), '[]'::jsonb)
  );
end $$;

-- ---------------------------------------------------------------------------
-- Submitting
-- ---------------------------------------------------------------------------

-- One act, as for a referral (0047): find or create the person, put them on
-- the role's pipeline unless they are already on it, record which agency sent
-- them. An existing record is matched by email and never edited.
create function agency_submit(
  p_session_hash     text,
  p_job              uuid,
  p_first_name       text,
  p_last_name        text,
  p_email            citext,
  p_phone            text,
  p_linkedin_url     text,
  p_note             text,
  p_candidate_agreed boolean
) returns table (out_submission_id uuid, out_created boolean, out_already_on_role boolean)
language plpgsql security definer set search_path = public, pg_temp as $$
declare
  v             record;
  v_first       text := nullif(trim(p_first_name), '');
  v_last        text := nullif(trim(p_last_name), '');
  v_email       citext := lower(trim(p_email::text));
  v_phone       text := nullif(trim(p_phone), '');
  v_link        text := nullif(trim(p_linkedin_url), '');
  v_stage       uuid;
  v_source      uuid;
  v_candidate   uuid;
  v_application uuid;
  v_submission  uuid;
  v_known       boolean := false;
  v_on_role     boolean := false;
begin
  select * into v from agency_session_for(p_session_hash);
  if not portal_admit('agency-submit:' || v.contact_id, 60) then
    raise exception 'Too many submissions. Please try again in 15 minutes'
      using errcode = 'too_many_rows';
  end if;
  if not exists (
    select 1 from agency_job aj join job j on j.id = aj.job_id
     where aj.agency_id = v.agency_id and aj.job_id = p_job and j.status = 'open'
  ) then
    raise exception 'That role is not open to your agency' using errcode = 'restrict_violation';
  end if;
  select s.id into v_stage from job_stage s
   where s.job_id = p_job and not s.is_terminal order by s.position limit 1;
  if v_stage is null then
    raise exception 'That role is not open to your agency' using errcode = 'restrict_violation';
  end if;
  if v_first is null or v_last is null
     or v_email::text !~ '^[^[:space:]@]+@[^[:space:]@]+\.[^[:space:]@]+$' then
    raise exception 'A first name, last name and valid email are required'
      using errcode = 'check_violation';
  end if;
  if not coalesce(p_candidate_agreed, false) then
    raise exception 'Submit someone only once they have agreed to be put forward for this role'
      using errcode = 'check_violation';
  end if;
  if v_link is not null and v_link !~* '^https?://' then
    raise exception 'Links must be http or https' using errcode = 'check_violation';
  end if;

  -- The same key the careers site and referrals take, so two arrivals for one
  -- address cannot create the person twice.
  perform pg_advisory_xact_lock(hashtextextended(v.org_id::text || lower(v_email::text), 0));

  select canonical_candidate(ce.candidate_id) into v_candidate
    from candidate_email ce join candidate c on c.id = ce.candidate_id
   where ce.org_id = v.org_id and ce.email = v_email and c.redacted_at is null
   order by ce.is_primary desc, ce.created_at
   limit 1;
  v_known := v_candidate is not null;

  select cs.id into v_source from candidate_source cs
   where cs.org_id = v.org_id and cs.kind = 'agency' and cs.is_active
   order by cs.created_at, cs.id limit 1;
  if v_source is null then
    insert into candidate_source (org_id, kind, name) values (v.org_id, 'agency', 'Agency')
    on conflict (org_id, name) do nothing
    returning id into v_source;
  end if;

  if v_candidate is null then
    insert into candidate (org_id, first_name, last_name, source_id)
    values (v.org_id, v_first, v_last, v_source)
    returning id into v_candidate;
    insert into candidate_email (org_id, candidate_id, email, is_primary)
    values (v.org_id, v_candidate, v_email, true);
    if v_phone is not null then
      insert into candidate_phone (org_id, candidate_id, phone, is_primary)
      values (v.org_id, v_candidate, left(v_phone, 50), true);
    end if;
    if v_link is not null then
      insert into candidate_link (org_id, candidate_id, kind, url)
      values (v.org_id, v_candidate, 'linkedin', left(v_link, 500))
      on conflict (candidate_id, url) do nothing;
    end if;
  end if;

  select s.id into v_submission from agency_submission s
   where s.agency_id = v.agency_id and s.job_id = p_job
     and s.candidate_id = any(candidate_family(v_candidate))
   limit 1;
  if v_submission is not null then
    -- Sent before by this agency: nothing changes, and it is told so.
    return query select v_submission, false,
      (select s.already_on_role from agency_submission s where s.id = v_submission);
    return;
  end if;

  -- Someone already on this role's pipeline stays where they are, and was not
  -- introduced by this agency.
  select a.id into v_application from application a
   where a.candidate_id = any(candidate_family(v_candidate)) and a.job_id = p_job
     and a.status in ('active', 'on_hold')
   order by a.applied_at desc limit 1;
  v_on_role := v_application is not null;

  if v_application is null then
    insert into application (org_id, candidate_id, job_id, source_id)
    values (v.org_id, v_candidate, p_job, v_source)
    returning id into v_application;
    insert into decision (org_id, application_id, decision_type, to_stage_id, actor_kind)
    values (v.org_id, v_application, 'apply', v_stage, 'system');
  end if;

  insert into agency_submission (org_id, agency_id, contact_id, job_id, candidate_id,
                                 application_id, candidate_name, note, candidate_agreed,
                                 already_on_role, known_before)
  values (v.org_id, v.agency_id, v.contact_id, p_job, v_candidate,
          case when v_on_role then null else v_application end,
          v_first || ' ' || v_last, left(nullif(trim(p_note), ''), 4000), true,
          v_on_role, v_known)
  returning id into v_submission;

  insert into audit_log (org_id, actor_kind, action, entity_type, entity_id, after)
  values (v.org_id, 'system', 'agency_submit', 'agency_submission', v_submission,
          jsonb_build_object('agency_id', v.agency_id, 'contact_id', v.contact_id,
                             'job_id', p_job, 'candidate_id', v_candidate,
                             'already_on_role', v_on_role, 'known_before', v_known));

  return query select v_submission, true, v_on_role;
end $$;

-- Where a resume for a submission would go, decided before a byte is stored.
-- Only for a person this agency introduced, and only for a day.
create function agency_upload_target(p_session_hash text, p_submission uuid)
returns table (org_id uuid, candidate_id uuid)
language plpgsql security definer set search_path = public, pg_temp as $$
declare v record;
begin
  select * into v from agency_session_for(p_session_hash);
  return query
    select s.org_id, s.candidate_id
      from agency_submission s join candidate c on c.id = s.candidate_id
     where s.id = p_submission and s.agency_id = v.agency_id
       and not s.already_on_role and c.redacted_at is null
       and s.created_at > now() - interval '1 day';
  if not found then
    raise exception 'A resume can be added only to a recent submission of your own'
      using errcode = 'restrict_violation';
  end if;
end $$;

-- Stored against the person and left for the hiring team to read. Not parsed:
-- parsing writes profile rows, and an agency's file should not rewrite a record.
create function agency_attach_resume(
  p_session_hash text, p_submission uuid, p_filename text, p_storage_key text,
  p_mime_type text, p_byte_size bigint, p_checksum char(64)
) returns uuid
language plpgsql security definer set search_path = public, pg_temp as $$
declare t record; v_document uuid;
begin
  select * into t from agency_upload_target(p_session_hash, p_submission);
  select d.id into v_document from document d
   where d.org_id = t.org_id and d.storage_key = p_storage_key;
  if v_document is null then
    insert into document (org_id, candidate_id, kind, filename, storage_key, mime_type,
                          byte_size, checksum_sha256)
    values (t.org_id, t.candidate_id, 'resume', left(p_filename, 255), p_storage_key,
            p_mime_type, p_byte_size, p_checksum)
    returning id into v_document;
  end if;
  return v_document;
end $$;

do $$ declare f text; begin
  foreach f in array array[
    'agency_session_for(text)',
    'agency_request_link(uuid, citext, text, text, text, text)',
    'agency_invite(uuid, text, text, text)',
    'agency_start_session(text, text)',
    'agency_sign_out(text)',
    'agency_overview(text)',
    'agency_submit(text, uuid, text, text, citext, text, text, text, boolean)',
    'agency_upload_target(text, uuid)',
    'agency_attach_resume(text, uuid, text, text, text, bigint, char)'
  ] loop
    execute format('revoke all on function %s from public', f);
  end loop;
  foreach f in array array[
    'agency_request_link(uuid, citext, text, text, text, text)',
    'agency_invite(uuid, text, text, text)',
    'agency_start_session(text, text)',
    'agency_sign_out(text)',
    'agency_overview(text)',
    'agency_submit(text, uuid, text, text, citext, text, text, text, boolean)',
    'agency_upload_target(text, uuid)',
    'agency_attach_resume(text, uuid, text, text, text, bigint, char)'
  ] loop
    execute format('grant execute on function %s to ats_app', f);
  end loop;
end $$;

-- ---------------------------------------------------------------------------
-- What goes with the candidate
-- ---------------------------------------------------------------------------

-- An access request includes where the data came from.
alter function candidate_export(uuid) rename to candidate_export_before_agencies;
revoke all on function candidate_export_before_agencies(uuid) from public, ats_app;

create function candidate_export(p_candidate uuid) returns jsonb
language plpgsql stable security definer set search_path = public, pg_temp as $$
declare
  v_base jsonb := candidate_export_before_agencies(p_candidate);
begin
  return v_base || jsonb_build_object('agency_submissions', coalesce((
    select jsonb_agg(jsonb_build_object(
             'agency', a.name, 'job_title', j.title, 'name_given', s.candidate_name,
             'note', s.note, 'candidate_agreed', s.candidate_agreed,
             'submitted_at', s.created_at) order by s.created_at, s.id)
      from agency_submission s
      join agency a on a.id = s.agency_id
      left join job j on j.id = s.job_id
     where s.candidate_id = any(candidate_family(p_candidate))), '[]'::jsonb));
end $$;
revoke all on function candidate_export(uuid) from public;
grant execute on function candidate_export(uuid) to ats_app;

-- Erasure removes the submissions, which also takes them off the agency's list.
alter function erase_candidate_internal(uuid, text, uuid, uuid)
  rename to erase_candidate_before_agencies;
revoke all on function erase_candidate_before_agencies(uuid, text, uuid, uuid) from public, ats_app;

create function erase_candidate_internal(
  p_candidate uuid, p_reason text, p_dsr uuid, p_actor uuid
) returns integer
language plpgsql security definer set search_path = public, pg_temp as $$
declare
  v_family uuid[];
  v_erased integer;
begin
  v_family := candidate_family(p_candidate);
  v_erased := erase_candidate_before_agencies(p_candidate, p_reason, p_dsr, p_actor);
  if v_erased > 0 then
    delete from agency_submission where candidate_id = any(v_family);
  end if;
  return v_erased;
end $$;
revoke all on function erase_candidate_internal(uuid, text, uuid, uuid) from public;
