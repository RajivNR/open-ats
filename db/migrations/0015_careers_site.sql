-- 0015_careers_site.sql
-- The public half of intake.
--
-- Everything built so far assumes a candidate is already in the database. This
-- is how they get there: an unauthenticated visitor reads published postings
-- and applies.
--
-- Two problems that need solving before any of that works.
--
-- First, resolving which organization a careers URL belongs to happens before
-- any tenant context exists, exactly as in migrations 0013 and 0014. One
-- SECURITY DEFINER function, and then the request sets the tenant context it
-- resolved and reads everything else under ordinary row-level security. That is
-- much narrower than exposing each public table through its own function.
--
-- Second, the apply flow is two steps: upload a resume, then confirm what was
-- extracted from it. Something has to hold the parse between those steps, for
-- someone who has not consented to anything yet and may never finish.

create table careers_draft (
  id           uuid primary key default uuid_generate_v7(),
  org_id       uuid not null references organization(id) on delete cascade,
  -- The capability. Held only by the browser that uploaded the file, so a draft
  -- cannot be attached to an application by anyone who guesses an id.
  token        text not null unique,
  document_id  uuid references document(id) on delete set null,
  parsed       jsonb,
  parse_status text,
  created_at   timestamptz not null default now(),
  -- Abandoned drafts are personal data nobody asked us to keep. A short life,
  -- and the retention job deletes what expires.
  expires_at   timestamptz not null,
  consumed_at  timestamptz,
  ip_address   inet
);

create index on careers_draft (expires_at) where consumed_at is null;

comment on table careers_draft is
  'Holds a parsed resume between upload and submission on the public careers site. Expires; deleted on expiry rather than retained.';

-- ---------------------------------------------------------------------------
-- Resolving a careers URL
-- ---------------------------------------------------------------------------

-- The only thing the public path needs before it has a tenant context. Returns
-- the organization only if it actually publishes something, so a slug that
-- exists but has no careers site does not confirm the organization exists.
create or replace function careers_organization(p_slug citext)
returns table (org_id uuid, name text, slug citext)
language sql security definer set search_path = public, pg_temp stable as $$
  select o.id, o.name, o.slug
    from organization o
   where o.slug = p_slug
     and exists (
       select 1 from job_posting p
        join job j on j.id = p.job_id
       where p.org_id = o.id and p.status = 'published'
         and j.status = 'open' and not j.is_confidential
     );
$$;

revoke all on function careers_organization(citext) from public;
grant execute on function careers_organization(citext) to ats_app;

-- ---------------------------------------------------------------------------
-- Applying
-- ---------------------------------------------------------------------------

-- Creating an application from the public site touches app_user-free territory
-- but still needs to match an existing candidate by email, create one
-- otherwise, and record consent. Doing it in one function keeps the whole
-- transaction auditable in a single place, and means the API cannot half-apply
-- someone.
create or replace function careers_apply(
  p_org        uuid,
  p_job        uuid,
  p_email      citext,
  p_first_name text,
  p_last_name  text,
  p_phone      text,
  p_document   uuid,
  p_source     text,
  p_notice     uuid,
  p_talent_pool boolean,
  p_ip         inet
) returns table (candidate_id uuid, application_id uuid)
language plpgsql security definer set search_path = public, pg_temp as $$
declare
  v_candidate uuid;
  v_application uuid;
  v_stage uuid;
  v_source uuid;
begin
  if not exists (
    select 1 from job j
     where j.id = p_job and j.org_id = p_org and j.status = 'open'
  ) then
    raise exception 'That role is not open' using errcode = 'restrict_violation';
  end if;

  -- One person per address. Somebody applying to a second role is the same
  -- candidate, which is what makes their history worth anything.
  select ce.candidate_id into v_candidate
    from candidate_email ce
   where ce.org_id = p_org and ce.email = p_email
   limit 1;

  select cs.id into v_source
    from candidate_source cs
   where cs.org_id = p_org and cs.name = p_source
   limit 1;

  if v_candidate is null then
    insert into candidate (org_id, first_name, last_name, source_id)
    values (p_org, nullif(p_first_name, ''), nullif(p_last_name, ''), v_source)
    returning id into v_candidate;

    insert into candidate_email (org_id, candidate_id, email, is_primary)
    values (p_org, v_candidate, p_email, true);
  else
    -- Fill blanks only. A recruiter who corrected this person's name should not
    -- have it overwritten because they applied again.
    update candidate
       set first_name = coalesce(first_name, nullif(p_first_name, '')),
           last_name  = coalesce(last_name, nullif(p_last_name, ''))
     where id = v_candidate;
  end if;

  if p_phone is not null and p_phone <> '' then
    insert into candidate_phone (org_id, candidate_id, phone, is_primary)
    values (p_org, v_candidate, p_phone, true)
    on conflict (candidate_id, phone) do nothing;
  end if;

  if p_document is not null then
    update document set candidate_id = v_candidate
     where id = p_document and org_id = p_org and candidate_id is null;
  end if;

  -- Applying twice to the same open role is not two applications.
  select a.id into v_application
    from application a
   where a.candidate_id = v_candidate and a.job_id = p_job and a.status = 'active'
   limit 1;

  if v_application is null then
    insert into application (org_id, candidate_id, job_id, source_id)
    values (p_org, v_candidate, p_job, v_source)
    returning id into v_application;

    select js.id into v_stage
      from job_stage js
     where js.job_id = p_job
     order by js.position
     limit 1;

    -- The application enters through the decision log like everything else, so
    -- its history starts at the same place a recruiter's actions would.
    insert into decision (org_id, application_id, decision_type, to_stage_id, actor_kind)
    values (p_org, v_application, 'apply', v_stage, 'candidate');
  end if;

  -- Consent for the application itself is the lawful basis for processing at
  -- all. Talent pool is separate and optional, because bundling them is how
  -- consent stops meaning anything.
  insert into consent_record (org_id, candidate_id, purpose, granted, notice_id,
                              captured_via, ip_address)
  values (p_org, v_candidate, 'application_processing', true, p_notice,
          'careers_site', p_ip);

  if p_talent_pool then
    insert into consent_record (org_id, candidate_id, purpose, granted, notice_id,
                                captured_via, ip_address)
    values (p_org, v_candidate, 'talent_pool', true, p_notice, 'careers_site', p_ip);
  end if;

  return query select v_candidate, v_application;
end $$;

revoke all on function careers_apply(uuid, uuid, citext, text, text, text, uuid, text,
                                     uuid, boolean, inet) from public;
grant execute on function careers_apply(uuid, uuid, citext, text, text, text, uuid, text,
                                        uuid, boolean, inet) to ats_app;

alter table careers_draft enable row level security;
alter table careers_draft force row level security;
create policy tenant_isolation on careers_draft
  using (org_id = current_org_id()) with check (org_id = current_org_id());
grant select, insert, update, delete on careers_draft to ats_app;

-- A default source for the careers site, so applications arriving this way are
-- attributable without anyone configuring it first.
insert into candidate_source (org_id, kind, name)
select id, 'inbound', 'Careers site' from organization
on conflict (org_id, name) do nothing;
