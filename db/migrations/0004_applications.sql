-- 0004_applications.sql
-- The decision spine.
--
-- The rule this file enforces: an application does not have a status that
-- someone sets. It has a history of decisions, and its status is derived from
-- them. Every disposition writes an immutable row carrying a reason code, an
-- actor, and, when a model was involved, a link to that model run.
--
-- Two of the research findings fall out of this directly. Reporting stops
-- needing a spreadsheet export because time-in-stage and rejection reasons are
-- already rows. The EU AI Act decision register stops being a separate build
-- because the log is the register.

-- Cover letters and take-home submissions belong to one application, not to the
-- person. Added here because document predates application in migration order.
alter table document
  add column application_id uuid;

create type application_status as enum (
  'active', 'on_hold', 'hired', 'rejected', 'withdrawn'
);

create table application (
  id            uuid primary key default uuid_generate_v7(),
  org_id        uuid not null references organization(id) on delete cascade,
  candidate_id  uuid not null references candidate(id) on delete cascade,
  job_id        uuid not null references job(id) on delete cascade,
  -- Everything below is a cached projection of the decision log. It exists so
  -- the board renders in one query. It is written only by apply_decision().
  status        application_status not null default 'active',
  current_stage_id uuid references job_stage(id) on delete set null,
  -- A sourced prospect has not applied; it still gets an application row so it
  -- moves through the same pipeline and reports on the same axes.
  is_prospect   boolean not null default false,
  source_id     uuid references candidate_source(id) on delete set null,
  posting_id    uuid references job_posting(id) on delete set null,
  applied_at    timestamptz not null default now(),
  last_activity_at timestamptz not null default now(),
  closed_at     timestamptz,
  created_by    uuid references app_user(id) on delete set null,
  created_at    timestamptz not null default now(),
  updated_at    timestamptz not null default now()
);

-- One live application per person per job. Re-applying later is allowed, which
-- is why the constraint is partial rather than a plain unique.
create unique index application_one_active
  on application (candidate_id, job_id) where status = 'active';

create index on application (org_id, job_id, status);
create index on application (org_id, candidate_id);
create index on application (job_id, current_stage_id) where status = 'active';
create index on application (org_id, last_activity_at desc);

alter table document
  add constraint document_application_fk
  foreign key (application_id) references application(id) on delete cascade;

alter table document
  add constraint document_has_owner
  check (candidate_id is not null or application_id is not null);

create index on document (application_id) where application_id is not null;

-- ---------------------------------------------------------------------------
-- Reason codes
-- ---------------------------------------------------------------------------

create type reason_category as enum (
  'rejection', 'withdrawal', 'hold', 'advance', 'hire', 'offer_declined'
);

-- A controlled vocabulary, not free text. Free text is why incumbents cannot
-- answer "why did we reject these 200 people" without reading 200 notes.
create table reason_code (
  id           uuid primary key default uuid_generate_v7(),
  org_id       uuid not null references organization(id) on delete cascade,
  code         text not null,
  label        text not null,
  category     reason_category not null,
  description  text,
  requires_note boolean not null default false,
  -- Codes shipped with the product. Editable in wording, not removable, so
  -- cross-organization benchmarking stays possible.
  is_system    boolean not null default false,
  is_active    boolean not null default true,
  position     integer not null default 0,
  created_at   timestamptz not null default now(),
  updated_at   timestamptz not null default now(),
  unique (org_id, code)
);

create index on reason_code (org_id, category) where is_active;

-- ---------------------------------------------------------------------------
-- The log
-- ---------------------------------------------------------------------------

create type decision_type as enum (
  'apply', 'advance', 'reject', 'hold', 'resume', 'withdraw',
  'offer_extend', 'offer_accept', 'offer_decline', 'hire', 'reopen'
);

create type actor_kind as enum ('user', 'candidate', 'system', 'integration');

create table decision (
  id             uuid primary key default uuid_generate_v7(),
  org_id         uuid not null references organization(id) on delete cascade,
  application_id uuid not null references application(id) on delete cascade,
  decision_type  decision_type not null,
  from_stage_id  uuid references job_stage(id) on delete set null,
  to_stage_id    uuid references job_stage(id) on delete set null,
  reason_code_id uuid references reason_code(id) on delete restrict,
  note           text,
  actor_kind     actor_kind not null default 'user',
  actor_user_id  uuid references app_user(id) on delete set null,
  -- When the decision was made, which is not always when it was recorded.
  occurred_at    timestamptz not null default now(),
  recorded_at    timestamptz not null default now(),
  -- True when a model produced or materially drove this outcome. Populated
  -- alongside model_run_id in migration 0007.
  is_automated   boolean not null default false,
  -- Rows are never edited. A mistake is corrected by a new row that names the
  -- one it replaces, so the original decision and the correction both survive.
  supersedes_id  uuid references decision(id) on delete restrict,
  correction_note text,
  constraint decision_actor check (
    (actor_kind = 'user') = (actor_user_id is not null)
  ),
  -- The core promise: no negative outcome without a stated, coded reason.
  constraint decision_reason_required check (
    decision_type not in ('reject', 'withdraw', 'hold', 'offer_decline')
    or reason_code_id is not null
  ),
  constraint decision_correction check (
    (supersedes_id is null) or (correction_note is not null)
  )
);

create index on decision (application_id, occurred_at);
create index on decision (org_id, occurred_at desc);
create index on decision (org_id, decision_type, occurred_at desc);
create index on decision (reason_code_id) where reason_code_id is not null;
create index on decision (supersedes_id) where supersedes_id is not null;

create trigger decision_append_only before update or delete on decision
  for each row execute function forbid_mutation();

-- ---------------------------------------------------------------------------
-- Stage occupancy
-- ---------------------------------------------------------------------------

-- One row per period an application spent in a stage. Written only by
-- apply_decision(). Time-in-stage, stage conversion and pipeline velocity are
-- then plain SQL over this table, which is the whole answer to the reporting
-- complaint in the research.
create table application_stage_entry (
  id             uuid primary key default uuid_generate_v7(),
  org_id         uuid not null references organization(id) on delete cascade,
  application_id uuid not null references application(id) on delete cascade,
  job_stage_id   uuid not null references job_stage(id) on delete restrict,
  decision_id    uuid references decision(id) on delete set null,
  entered_at     timestamptz not null default now(),
  exited_at      timestamptz,
  constraint stage_entry_interval check (exited_at is null or exited_at >= entered_at)
);

create unique index stage_entry_one_open
  on application_stage_entry (application_id) where exited_at is null;

create index on application_stage_entry (job_stage_id, entered_at);
create index on application_stage_entry (application_id, entered_at);

create trigger stage_entry_no_delete before delete on application_stage_entry
  for each row execute function forbid_delete();

-- ---------------------------------------------------------------------------
-- Projection
-- ---------------------------------------------------------------------------

-- Runs after every decision insert. Closes the open stage entry, opens the next
-- one, and rewrites the application's cached status. Because this lives in the
-- database rather than the application layer, a bulk import, an integration and
-- the web UI all produce the same history.
create or replace function apply_decision() returns trigger
language plpgsql as $$
declare
  v_at timestamptz := new.occurred_at;
begin
  if new.to_stage_id is distinct from new.from_stage_id then
    update application_stage_entry
       set exited_at = v_at
     where application_id = new.application_id
       and exited_at is null;

    if new.to_stage_id is not null then
      insert into application_stage_entry
        (org_id, application_id, job_stage_id, decision_id, entered_at)
      values
        (new.org_id, new.application_id, new.to_stage_id, new.id, v_at);
    end if;
  end if;

  update application
     set current_stage_id = coalesce(new.to_stage_id, current_stage_id),
         status = case new.decision_type
                    when 'reject'        then 'rejected'
                    when 'withdraw'      then 'withdrawn'
                    when 'offer_decline' then 'rejected'
                    when 'hire'          then 'hired'
                    when 'hold'          then 'on_hold'
                    when 'resume'        then 'active'
                    when 'reopen'        then 'active'
                    else status
                  end::application_status,
         closed_at = case
                       when new.decision_type in
                         ('reject', 'withdraw', 'hire', 'offer_decline') then v_at
                       when new.decision_type = 'reopen' then null
                       else closed_at
                     end,
         last_activity_at = greatest(last_activity_at, v_at),
         updated_at = now()
   where id = new.application_id;

  return null;
end $$;

create trigger decision_applies after insert on decision
  for each row execute function apply_decision();

-- ---------------------------------------------------------------------------
-- Offers
-- ---------------------------------------------------------------------------

create type offer_status as enum (
  'draft', 'pending_approval', 'approved', 'extended', 'accepted', 'declined', 'rescinded'
);

create table offer (
  id             uuid primary key default uuid_generate_v7(),
  org_id         uuid not null references organization(id) on delete cascade,
  application_id uuid not null references application(id) on delete cascade,
  status         offer_status not null default 'draft',
  base_salary    numeric(12,2),
  currency       char(3),
  pay_interval   pay_interval,
  equity         text,
  bonus          numeric(12,2),
  start_date     date,
  expires_at     timestamptz,
  extended_at    timestamptz,
  decided_at     timestamptz,
  approved_by    uuid references app_user(id) on delete set null,
  created_by     uuid references app_user(id) on delete set null,
  created_at     timestamptz not null default now(),
  updated_at     timestamptz not null default now()
);

create index on offer (application_id);
create index on offer (org_id, status);

-- ---------------------------------------------------------------------------
-- Tags
-- ---------------------------------------------------------------------------

create table tag (
  id         uuid primary key default uuid_generate_v7(),
  org_id     uuid not null references organization(id) on delete cascade,
  name       citext not null,
  colour     text,
  created_at timestamptz not null default now(),
  unique (org_id, name)
);

create table candidate_tag (
  org_id       uuid not null references organization(id) on delete cascade,
  candidate_id uuid not null references candidate(id) on delete cascade,
  tag_id       uuid not null references tag(id) on delete cascade,
  tagged_by    uuid references app_user(id) on delete set null,
  created_at   timestamptz not null default now(),
  primary key (candidate_id, tag_id)
);

create trigger application_updated_at before update on application
  for each row execute function set_updated_at();
create trigger reason_code_updated_at before update on reason_code
  for each row execute function set_updated_at();
create trigger offer_updated_at before update on offer
  for each row execute function set_updated_at();
