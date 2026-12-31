-- 0003_candidates.sql
-- People, their documents, and the parsed profile that stops them retyping.
--
-- The central idea in this file is provenance. A resume is parsed into ordinary
-- rows, each tagged with where the value came from: the parser, the candidate,
-- or a recruiter. The intake form is then rendered pre-filled from those rows.
-- The candidate corrects rather than transcribes, and their correction is
-- distinguishable forever after from the parser's guess.

create type source_kind as enum (
  'inbound', 'referral', 'sourced', 'agency', 'event', 'job_board', 'internal', 'import'
);

create table candidate_source (
  id         uuid primary key default uuid_generate_v7(),
  org_id     uuid not null references organization(id) on delete cascade,
  kind       source_kind not null,
  name       text not null,
  cost_per_month numeric(12,2),
  is_active  boolean not null default true,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique (org_id, name)
);

create table candidate (
  id             uuid primary key default uuid_generate_v7(),
  org_id         uuid not null references organization(id) on delete cascade,
  first_name     text,
  last_name      text,
  preferred_name text,
  headline       text,
  current_title  text,
  current_company text,
  city           text,
  region         text,
  country_code   char(2),
  timezone       text,
  source_id      uuid references candidate_source(id) on delete set null,
  -- Set when a retention policy or an erasure request has stripped the
  -- identifying columns. The row survives so that aggregate hiring reports
  -- covering that period do not silently change after an erasure.
  redacted_at    timestamptz,
  created_by     uuid references app_user(id) on delete set null,
  created_at     timestamptz not null default now(),
  updated_at     timestamptz not null default now()
);

-- Explicit config so the expression is immutable and usable in a stored column.
alter table candidate add column search_document tsvector
  generated always as (
    to_tsvector('simple',
      coalesce(first_name, '') || ' ' ||
      coalesce(last_name, '') || ' ' ||
      coalesce(preferred_name, '') || ' ' ||
      coalesce(headline, '') || ' ' ||
      coalesce(current_title, '') || ' ' ||
      coalesce(current_company, ''))
  ) stored;

create index candidate_search_idx on candidate using gin (search_document);
create index candidate_name_trgm_idx on candidate
  using gin ((coalesce(first_name, '') || ' ' || coalesce(last_name, '')) gin_trgm_ops);
create index on candidate (org_id, created_at desc);

create table candidate_email (
  id          uuid primary key default uuid_generate_v7(),
  org_id      uuid not null references organization(id) on delete cascade,
  candidate_id uuid not null references candidate(id) on delete cascade,
  email       citext not null,
  is_primary  boolean not null default false,
  verified_at timestamptz,
  created_at  timestamptz not null default now(),
  unique (candidate_id, email)
);

create unique index candidate_email_one_primary
  on candidate_email (candidate_id) where is_primary;
-- Deduplication key: the same address twice in one org is the same person.
create index candidate_email_lookup on candidate_email (org_id, email);

create table candidate_phone (
  id           uuid primary key default uuid_generate_v7(),
  org_id       uuid not null references organization(id) on delete cascade,
  candidate_id uuid not null references candidate(id) on delete cascade,
  phone        text not null,
  is_primary   boolean not null default false,
  created_at   timestamptz not null default now(),
  unique (candidate_id, phone)
);

create unique index candidate_phone_one_primary
  on candidate_phone (candidate_id) where is_primary;

create type link_kind as enum ('linkedin', 'github', 'portfolio', 'website', 'other');

create table candidate_link (
  id           uuid primary key default uuid_generate_v7(),
  org_id       uuid not null references organization(id) on delete cascade,
  candidate_id uuid not null references candidate(id) on delete cascade,
  kind         link_kind not null,
  url          text not null,
  created_at   timestamptz not null default now(),
  unique (candidate_id, url)
);

create table referral (
  id           uuid primary key default uuid_generate_v7(),
  org_id       uuid not null references organization(id) on delete cascade,
  candidate_id uuid not null references candidate(id) on delete cascade,
  referred_by  uuid not null references app_user(id) on delete restrict,
  relationship text,
  note         text,
  created_at   timestamptz not null default now(),
  unique (candidate_id, referred_by)
);

-- ---------------------------------------------------------------------------
-- Documents
-- ---------------------------------------------------------------------------

create type document_kind as enum (
  'resume', 'cover_letter', 'portfolio', 'transcript', 'right_to_work',
  'offer_letter', 'signed_offer', 'reference', 'other'
);

create table document (
  id            uuid primary key default uuid_generate_v7(),
  org_id        uuid not null references organization(id) on delete cascade,
  candidate_id  uuid references candidate(id) on delete cascade,
  kind          document_kind not null,
  filename      text not null,
  -- Object key in the S3-compatible bucket. Bytes never live in Postgres.
  storage_key   text not null,
  mime_type     text not null,
  byte_size     bigint not null check (byte_size > 0),
  -- Lets an identical resume uploaded twice be recognised rather than reparsed.
  checksum_sha256 char(64) not null,
  uploaded_by   uuid references app_user(id) on delete set null,
  scanned_at    timestamptz,
  scan_result   text,
  created_at    timestamptz not null default now(),
  unique (org_id, storage_key)
);

create index on document (candidate_id, kind);
create index on document (org_id, checksum_sha256);

-- ---------------------------------------------------------------------------
-- Parsing
-- ---------------------------------------------------------------------------

create type parse_status as enum ('pending', 'succeeded', 'failed', 'partial');

-- One row per parse attempt. Reparsing with a better model is a new row, so a
-- profile field can always be traced back to the exact parser that produced it.
create table resume_parse (
  id             uuid primary key default uuid_generate_v7(),
  org_id         uuid not null references organization(id) on delete cascade,
  document_id    uuid not null references document(id) on delete cascade,
  parser_name    text not null,
  parser_version text not null,
  status         parse_status not null default 'pending',
  raw            jsonb,
  confidence     numeric(4,3) check (confidence between 0 and 1),
  is_current     boolean not null default true,
  error          text,
  started_at     timestamptz not null default now(),
  finished_at    timestamptz
);

create unique index resume_parse_one_current
  on resume_parse (document_id) where is_current;

-- Where a profile value came from. Carried on every parsed entity below.
create type value_source as enum (
  'parsed',     -- the machine's reading of the document
  'candidate',  -- the candidate confirmed or corrected it
  'recruiter',  -- staff edited it
  'import'      -- came from a migration or an integration
);

create table candidate_work_experience (
  id            uuid primary key default uuid_generate_v7(),
  org_id        uuid not null references organization(id) on delete cascade,
  candidate_id  uuid not null references candidate(id) on delete cascade,
  company       text not null,
  title         text,
  location      text,
  start_date    date,
  end_date      date,
  is_current    boolean not null default false,
  description   text,
  position      integer not null default 0,
  source        value_source not null,
  source_parse_id uuid references resume_parse(id) on delete set null,
  -- Set the moment the candidate confirms the row on the intake form. Until
  -- then the value is shown as a suggestion, not as fact.
  confirmed_at  timestamptz,
  created_at    timestamptz not null default now(),
  updated_at    timestamptz not null default now(),
  constraint work_experience_dates check (
    start_date is null or end_date is null or end_date >= start_date
  ),
  constraint work_experience_current check (not (is_current and end_date is not null))
);

create index on candidate_work_experience (candidate_id, position);

create table candidate_education (
  id            uuid primary key default uuid_generate_v7(),
  org_id        uuid not null references organization(id) on delete cascade,
  candidate_id  uuid not null references candidate(id) on delete cascade,
  institution   text not null,
  degree        text,
  field_of_study text,
  start_date    date,
  end_date      date,
  grade         text,
  position      integer not null default 0,
  source        value_source not null,
  source_parse_id uuid references resume_parse(id) on delete set null,
  confirmed_at  timestamptz,
  created_at    timestamptz not null default now(),
  updated_at    timestamptz not null default now(),
  constraint education_dates check (
    start_date is null or end_date is null or end_date >= start_date
  )
);

create index on candidate_education (candidate_id, position);

create table skill (
  id           uuid primary key default uuid_generate_v7(),
  org_id       uuid not null references organization(id) on delete cascade,
  name         citext not null,
  -- Points at the preferred spelling, so "JS" and "JavaScript" report as one.
  canonical_id uuid references skill(id) on delete set null,
  created_at   timestamptz not null default now(),
  unique (org_id, name)
);

create table candidate_skill (
  id           uuid primary key default uuid_generate_v7(),
  org_id       uuid not null references organization(id) on delete cascade,
  candidate_id uuid not null references candidate(id) on delete cascade,
  skill_id     uuid not null references skill(id) on delete cascade,
  years        numeric(4,1) check (years >= 0),
  source       value_source not null,
  source_parse_id uuid references resume_parse(id) on delete set null,
  confirmed_at timestamptz,
  created_at   timestamptz not null default now(),
  unique (candidate_id, skill_id)
);

create index on candidate_skill (skill_id);

-- ---------------------------------------------------------------------------
-- Deduplication
-- ---------------------------------------------------------------------------

-- Merges are recorded rather than performed silently. The losing id keeps
-- resolving, so an old link or an external integration does not 404 after a
-- recruiter tidies up two records of the same person.
create table candidate_merge (
  id           uuid primary key default uuid_generate_v7(),
  org_id       uuid not null references organization(id) on delete cascade,
  winner_id    uuid not null references candidate(id) on delete cascade,
  loser_id     uuid not null references candidate(id) on delete restrict,
  merged_by    uuid references app_user(id) on delete set null,
  merged_at    timestamptz not null default now(),
  loser_snapshot jsonb not null,
  constraint candidate_merge_distinct check (winner_id <> loser_id)
);

create index on candidate_merge (loser_id);
create trigger candidate_merge_no_delete before delete on candidate_merge
  for each row execute function forbid_delete();

create trigger candidate_source_updated_at before update on candidate_source
  for each row execute function set_updated_at();
create trigger candidate_updated_at before update on candidate
  for each row execute function set_updated_at();
create trigger candidate_work_experience_updated_at before update on candidate_work_experience
  for each row execute function set_updated_at();
create trigger candidate_education_updated_at before update on candidate_education
  for each row execute function set_updated_at();
