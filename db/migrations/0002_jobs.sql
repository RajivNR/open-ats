-- 0002_jobs.sql
-- Requisitions, their approval chain, their pipeline stages and their postings.

create type stage_kind as enum (
  'lead', 'applied', 'review', 'screen', 'assessment',
  'interview', 'offer', 'hired', 'archived'
);

create table pipeline_template (
  id          uuid primary key default uuid_generate_v7(),
  org_id      uuid not null references organization(id) on delete cascade,
  name        text not null,
  description text,
  is_default  boolean not null default false,
  is_active   boolean not null default true,
  created_at  timestamptz not null default now(),
  updated_at  timestamptz not null default now(),
  unique (org_id, name)
);

create unique index pipeline_template_one_default
  on pipeline_template (org_id) where is_default;

create table pipeline_template_stage (
  id          uuid primary key default uuid_generate_v7(),
  org_id      uuid not null references organization(id) on delete cascade,
  template_id uuid not null references pipeline_template(id) on delete cascade,
  name        text not null,
  kind        stage_kind not null,
  position    integer not null,
  is_terminal boolean not null default false,
  created_at  timestamptz not null default now(),
  updated_at  timestamptz not null default now(),
  -- Deferrable so a reorder can renumber every stage inside one transaction.
  constraint pipeline_template_stage_position_unique
    unique (template_id, position) deferrable initially deferred
);

create type job_status as enum (
  'draft', 'pending_approval', 'open', 'on_hold', 'filled', 'closed', 'cancelled'
);

create type employment_type as enum (
  'full_time', 'part_time', 'contract', 'temporary', 'internship', 'apprenticeship'
);

create type pay_interval as enum ('hour', 'day', 'week', 'month', 'year');

create table job (
  id                   uuid primary key default uuid_generate_v7(),
  org_id               uuid not null references organization(id) on delete cascade,
  -- Human-facing requisition number. In-house teams reconcile these against
  -- headcount plans and finance systems, so it is a real column, not a slug.
  reference            text not null,
  title                text not null,
  status               job_status not null default 'draft',
  department_id        uuid references department(id) on delete set null,
  employment_type      employment_type not null default 'full_time',
  openings             integer not null default 1 check (openings > 0),
  -- Hidden from the careers site and from members without an explicit grant.
  is_confidential      boolean not null default false,
  is_remote            boolean not null default false,
  hiring_manager_id    uuid references app_user(id) on delete set null,
  pipeline_template_id uuid references pipeline_template(id) on delete set null,
  -- Publishing a range is now mandatory in a growing number of jurisdictions,
  -- so it is structured rather than buried in the description body.
  salary_min           numeric(12,2),
  salary_max           numeric(12,2),
  salary_currency      char(3),
  salary_interval      pay_interval,
  description_md       text,
  requirements_md      text,
  opened_at            timestamptz,
  target_start_date    date,
  closed_at            timestamptz,
  closed_reason        text,
  created_by           uuid references app_user(id) on delete set null,
  created_at           timestamptz not null default now(),
  updated_at           timestamptz not null default now(),
  unique (org_id, reference),
  constraint job_salary_range check (
    salary_min is null or salary_max is null or salary_max >= salary_min
  ),
  constraint job_salary_complete check (
    (salary_min is null and salary_max is null)
    or (salary_currency is not null and salary_interval is not null)
  )
);

create index on job (org_id, status) where status = 'open';
create index on job (org_id, department_id);
create index on job (org_id, hiring_manager_id);

create table job_location (
  org_id      uuid not null references organization(id) on delete cascade,
  job_id      uuid not null references job(id) on delete cascade,
  location_id uuid not null references location(id) on delete cascade,
  primary key (job_id, location_id)
);

-- The stages a job actually runs. Copied from the template at creation, then
-- owned by the job: editing a template must never rewrite the pipeline of a
-- requisition that candidates are already moving through.
create table job_stage (
  id          uuid primary key default uuid_generate_v7(),
  org_id      uuid not null references organization(id) on delete cascade,
  job_id      uuid not null references job(id) on delete cascade,
  name        text not null,
  kind        stage_kind not null,
  position    integer not null,
  is_terminal boolean not null default false,
  created_at  timestamptz not null default now(),
  updated_at  timestamptz not null default now(),
  constraint job_stage_position_unique
    unique (job_id, position) deferrable initially deferred
);

create index on job_stage (job_id, position);

create type job_team_role as enum (
  'recruiter', 'coordinator', 'hiring_manager', 'interviewer', 'approver', 'observer'
);

create table job_team_member (
  id         uuid primary key default uuid_generate_v7(),
  org_id     uuid not null references organization(id) on delete cascade,
  job_id     uuid not null references job(id) on delete cascade,
  user_id    uuid not null references app_user(id) on delete cascade,
  role       job_team_role not null,
  created_at timestamptz not null default now(),
  unique (job_id, user_id, role)
);

create index on job_team_member (user_id);

create type approval_status as enum ('pending', 'approved', 'rejected', 'skipped');

create table requisition_approval (
  id          uuid primary key default uuid_generate_v7(),
  org_id      uuid not null references organization(id) on delete cascade,
  job_id      uuid not null references job(id) on delete cascade,
  position    integer not null,
  approver_id uuid not null references app_user(id) on delete restrict,
  status      approval_status not null default 'pending',
  decided_at  timestamptz,
  note        text,
  created_at  timestamptz not null default now(),
  updated_at  timestamptz not null default now(),
  unique (job_id, position),
  constraint requisition_approval_decided check (
    (status = 'pending') = (decided_at is null)
  )
);

-- ---------------------------------------------------------------------------
-- Postings
-- ---------------------------------------------------------------------------

create type posting_channel_kind as enum (
  'careers_site', 'linkedin', 'indeed', 'glassdoor', 'internal', 'referral', 'other'
);

create table posting_channel (
  id         uuid primary key default uuid_generate_v7(),
  org_id     uuid not null references organization(id) on delete cascade,
  kind       posting_channel_kind not null,
  name       text not null,
  config     jsonb not null default '{}'::jsonb,
  is_active  boolean not null default true,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique (org_id, name)
);

create type posting_status as enum ('draft', 'published', 'paused', 'unpublished');

-- A job has many postings: one per channel and per locale, each with its own
-- copy. Keeping them separate from the requisition is what allows localised
-- and channel-specific wording without duplicating the job itself.
create table job_posting (
  id             uuid primary key default uuid_generate_v7(),
  org_id         uuid not null references organization(id) on delete cascade,
  job_id         uuid not null references job(id) on delete cascade,
  channel_id     uuid not null references posting_channel(id) on delete restrict,
  locale         text not null default 'en',
  title          text not null,
  body_md        text not null,
  status         posting_status not null default 'draft',
  apply_url      text,
  external_id    text,
  published_at   timestamptz,
  unpublished_at timestamptz,
  created_at     timestamptz not null default now(),
  updated_at     timestamptz not null default now(),
  unique (job_id, channel_id, locale)
);

create index on job_posting (org_id, status) where status = 'published';

create trigger pipeline_template_updated_at before update on pipeline_template
  for each row execute function set_updated_at();
create trigger pipeline_template_stage_updated_at before update on pipeline_template_stage
  for each row execute function set_updated_at();
create trigger job_updated_at before update on job
  for each row execute function set_updated_at();
create trigger job_stage_updated_at before update on job_stage
  for each row execute function set_updated_at();
create trigger requisition_approval_updated_at before update on requisition_approval
  for each row execute function set_updated_at();
create trigger posting_channel_updated_at before update on posting_channel
  for each row execute function set_updated_at();
create trigger job_posting_updated_at before update on job_posting
  for each row execute function set_updated_at();
