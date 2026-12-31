-- 0001_foundation.sql
-- Extensions, id generation, shared triggers, tenancy and org reference data.

create extension if not exists citext;
create extension if not exists pg_trgm;

-- ---------------------------------------------------------------------------
-- Identifiers
-- ---------------------------------------------------------------------------

-- UUIDv7: time-ordered, so primary keys cluster by insertion time and can be
-- used directly as pagination cursors. Postgres 18 has uuidv7() built in; this
-- keeps the schema runnable on 16 and 17.
create or replace function uuid_generate_v7() returns uuid
language plpgsql volatile parallel safe as $$
begin
  return encode(
    set_bit(
      set_bit(
        overlay(
          uuid_send(gen_random_uuid())
          placing substring(
            int8send(floor(extract(epoch from clock_timestamp()) * 1000)::bigint)
            from 3
          )
          from 1 for 6
        ),
        52, 1),
      53, 1),
    'hex')::uuid;
end $$;

comment on function uuid_generate_v7() is
  'Time-ordered UUID (RFC 9562 v7). Millisecond timestamp in the leading 48 bits.';

-- ---------------------------------------------------------------------------
-- Shared triggers
-- ---------------------------------------------------------------------------

create or replace function set_updated_at() returns trigger
language plpgsql as $$
begin
  new.updated_at := now();
  return new;
end $$;

-- Attached to the decision and consent logs. These tables are evidence: under
-- the EU AI Act a record of an automated decision has to still be there, and
-- unchanged, when someone asks about it years later.
create or replace function forbid_mutation() returns trigger
language plpgsql as $$
begin
  raise exception '% is append-only; % is not permitted. Insert a correcting row instead.',
    tg_table_name, tg_op
    using errcode = 'restrict_violation';
end $$;

create or replace function forbid_delete() returns trigger
language plpgsql as $$
begin
  raise exception '% is retained history; rows cannot be deleted.', tg_table_name
    using errcode = 'restrict_violation';
end $$;

-- ---------------------------------------------------------------------------
-- Tenancy
-- ---------------------------------------------------------------------------

-- Present even in a single-tenant self-host, where exactly one row exists.
-- Retro-fitting tenancy is the migration nobody survives.
create table organization (
  id                uuid primary key default uuid_generate_v7(),
  name              text not null,
  slug              citext not null unique,
  primary_locale    text not null default 'en',
  primary_timezone  text not null default 'UTC',
  careers_site_host text unique,
  settings          jsonb not null default '{}'::jsonb,
  created_at        timestamptz not null default now(),
  updated_at        timestamptz not null default now(),
  constraint organization_slug_shape check (slug ~ '^[a-z0-9][a-z0-9-]{1,62}$')
);

-- Global, not org-scoped: one person may work across several organizations,
-- and in the hosted deployment they will.
create table app_user (
  id             uuid primary key default uuid_generate_v7(),
  email          citext not null unique,
  full_name      text not null,
  avatar_url     text,
  locale         text not null default 'en',
  timezone       text not null default 'UTC',
  is_active      boolean not null default true,
  last_login_at  timestamptz,
  created_at     timestamptz not null default now(),
  updated_at     timestamptz not null default now()
);

create type membership_role as enum (
  'owner',          -- billing and deletion
  'admin',          -- configuration, all jobs
  'recruiter',      -- full pipeline access on assigned jobs
  'hiring_manager', -- own jobs, no configuration
  'interviewer',    -- own scorecards and assigned candidates only
  'limited'         -- explicit grants only
);

create table membership (
  id         uuid primary key default uuid_generate_v7(),
  org_id     uuid not null references organization(id) on delete cascade,
  user_id    uuid not null references app_user(id) on delete cascade,
  role       membership_role not null default 'recruiter',
  -- Held separately from role. Access to EEO answers is a deliberate grant,
  -- never something a job title carries by implication.
  can_view_eeo boolean not null default false,
  is_active  boolean not null default true,
  invited_by uuid references app_user(id),
  joined_at  timestamptz,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique (org_id, user_id)
);

create index on membership (org_id, role) where is_active;
create index on membership (user_id) where is_active;

-- ---------------------------------------------------------------------------
-- Org reference data
-- ---------------------------------------------------------------------------

create table department (
  id         uuid primary key default uuid_generate_v7(),
  org_id     uuid not null references organization(id) on delete cascade,
  parent_id  uuid references department(id) on delete set null,
  name       text not null,
  cost_centre text,
  is_active  boolean not null default true,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique (org_id, name)
);

create index on department (org_id, parent_id);

create table location (
  id           uuid primary key default uuid_generate_v7(),
  org_id       uuid not null references organization(id) on delete cascade,
  name         text not null,
  city         text,
  region       text,
  country_code char(2),
  timezone     text,
  is_remote    boolean not null default false,
  is_active    boolean not null default true,
  created_at   timestamptz not null default now(),
  updated_at   timestamptz not null default now(),
  unique (org_id, name)
);

create trigger organization_updated_at before update on organization
  for each row execute function set_updated_at();
create trigger app_user_updated_at before update on app_user
  for each row execute function set_updated_at();
create trigger membership_updated_at before update on membership
  for each row execute function set_updated_at();
create trigger department_updated_at before update on department
  for each row execute function set_updated_at();
create trigger location_updated_at before update on location
  for each row execute function set_updated_at();
