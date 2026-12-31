-- 0007_compliance.sql
-- Consent, retention, data subject rights, EEO, the audit trail, and the
-- AI register.
--
-- From August 2026 the EU AI Act places resume filtering in its high-risk tier.
-- The obligations that reach a database are: know which AI systems you operate,
-- log every automated decision with its inputs and outputs, keep those logs,
-- be able to explain an output, and show that a human exercised meaningful
-- oversight. Each of those is a table here, and the last one is a constraint.

-- ---------------------------------------------------------------------------
-- Consent and notices
-- ---------------------------------------------------------------------------

create table privacy_notice (
  id             uuid primary key default uuid_generate_v7(),
  org_id         uuid not null references organization(id) on delete cascade,
  locale         text not null default 'en',
  version        text not null,
  kind           text not null default 'privacy',
  body_md        text not null,
  effective_from timestamptz not null,
  effective_to   timestamptz,
  created_at     timestamptz not null default now(),
  unique (org_id, kind, locale, version)
);

create type consent_purpose as enum (
  'application_processing',
  'talent_pool',            -- keeping the record after this role closes
  'marketing',
  'background_check',
  'ai_assisted_screening'   -- separately consented, separately withdrawable
);

-- Append-only. Withdrawal is a new row with granted = false, so the history of
-- what someone agreed to, and when, stays intact.
create table consent_record (
  id           uuid primary key default uuid_generate_v7(),
  org_id       uuid not null references organization(id) on delete cascade,
  candidate_id uuid not null references candidate(id) on delete cascade,
  purpose      consent_purpose not null,
  granted      boolean not null,
  notice_id    uuid references privacy_notice(id) on delete restrict,
  -- How the consent was captured: the careers form, an import, a reply.
  captured_via text not null,
  ip_address   inet,
  user_agent   text,
  evidence     jsonb not null default '{}'::jsonb,
  occurred_at  timestamptz not null default now()
);

create index on consent_record (candidate_id, purpose, occurred_at desc);
create index on consent_record (org_id, purpose, occurred_at desc);

create trigger consent_record_append_only before update or delete on consent_record
  for each row execute function forbid_mutation();

-- Current state of one purpose for one person: the latest row wins.
create or replace function has_consent(p_candidate uuid, p_purpose consent_purpose)
returns boolean
language sql stable as $$
  select coalesce(
    (select granted
       from consent_record
      where candidate_id = p_candidate
        and purpose = p_purpose
      order by occurred_at desc, id desc
      limit 1),
    false);
$$;

-- ---------------------------------------------------------------------------
-- Retention and data subject rights
-- ---------------------------------------------------------------------------

create type retention_subject as enum (
  'prospect', 'active_applicant', 'rejected', 'withdrawn', 'hired'
);

create type erasure_method as enum ('anonymize', 'hard_delete');

create table retention_policy (
  id          uuid primary key default uuid_generate_v7(),
  org_id      uuid not null references organization(id) on delete cascade,
  subject     retention_subject not null,
  retain_days integer not null check (retain_days > 0),
  method      erasure_method not null default 'anonymize',
  -- The lawful basis this retention period rests on, in the org's own words.
  basis       text not null,
  is_active   boolean not null default true,
  created_at  timestamptz not null default now(),
  updated_at  timestamptz not null default now(),
  unique (org_id, subject)
);

create type dsr_kind as enum (
  'access', 'erasure', 'rectification', 'portability', 'objection', 'restriction'
);

create type dsr_status as enum (
  'received', 'verifying', 'in_progress', 'completed', 'refused', 'withdrawn'
);

-- One table for every data subject request, because the statutory clock and
-- the evidence requirements are the same shape for all of them.
create table dsr_request (
  id            uuid primary key default uuid_generate_v7(),
  org_id        uuid not null references organization(id) on delete cascade,
  candidate_id  uuid references candidate(id) on delete set null,
  -- Kept independently of candidate_id: an erasure that removes the person
  -- must not remove the proof that the erasure was carried out.
  subject_email citext not null,
  kind          dsr_kind not null,
  status        dsr_status not null default 'received',
  received_at   timestamptz not null default now(),
  -- Article 12(3) of the GDPR: one month, extendable. Stored, not calculated
  -- in a report nobody runs.
  due_at        timestamptz not null,
  completed_at  timestamptz,
  method        erasure_method,
  handled_by    uuid references app_user(id) on delete set null,
  refusal_reason text,
  notes         text,
  created_at    timestamptz not null default now(),
  updated_at    timestamptz not null default now(),
  constraint dsr_completed check ((status = 'completed') = (completed_at is not null)),
  constraint dsr_refused check (status <> 'refused' or refusal_reason is not null)
);

create index on dsr_request (org_id, status, due_at);
create index on dsr_request (subject_email);

create trigger dsr_request_no_delete before delete on dsr_request
  for each row execute function forbid_delete();

-- ---------------------------------------------------------------------------
-- EEO
-- ---------------------------------------------------------------------------

-- Isolated on purpose. These answers exist for aggregate reporting and must
-- never reach the people making the decision. Migration 0008 gives this table
-- its own row-level policy keyed on membership.can_view_eeo rather than role.
create table eeo_response (
  id             uuid primary key default uuid_generate_v7(),
  org_id         uuid not null references organization(id) on delete cascade,
  application_id uuid not null references application(id) on delete cascade,
  declined       boolean not null default false,
  gender         text,
  ethnicity      text,
  veteran_status text,
  disability_status text,
  submitted_at   timestamptz not null default now(),
  unique (application_id)
);

-- ---------------------------------------------------------------------------
-- Audit trail
-- ---------------------------------------------------------------------------

-- Technical record of every mutation, distinct from the decision log. The
-- decision log answers "why was this person rejected". This answers "who
-- changed this field, from what, at what time, from where".
--
-- Partitioned by month: retention here is measured in years, and dropping an
-- expired partition is instant where deleting rows is not.
create table audit_log (
  id            uuid not null default uuid_generate_v7(),
  org_id        uuid not null,
  occurred_at   timestamptz not null default now(),
  actor_kind    actor_kind not null,
  actor_user_id uuid,
  action        text not null,
  entity_type   text not null,
  entity_id     uuid,
  before        jsonb,
  after         jsonb,
  ip_address    inet,
  user_agent    text,
  request_id    text,
  primary key (id, occurred_at)
) partition by range (occurred_at);

-- Safety net so a write never fails for want of a partition. The scheduled job
-- that creates next month's partition also drains this one.
create table audit_log_default partition of audit_log default;

create index on audit_log (org_id, occurred_at desc);
create index on audit_log (entity_type, entity_id, occurred_at desc);
create index on audit_log (actor_user_id, occurred_at desc);

create trigger audit_log_append_only before update or delete on audit_log
  for each row execute function forbid_mutation();

-- ---------------------------------------------------------------------------
-- The AI register
-- ---------------------------------------------------------------------------

create type ai_purpose as enum (
  'resume_parse',        -- extraction only
  'match_score',         -- ranking or filtering: high risk
  'summarization',
  'question_generation',
  'translation'
);

-- The Act expects an operator to know what systems it runs and at what risk
-- tier. That inventory is a table, so the register can be generated rather
-- than maintained in a document that drifts.
create table ai_model (
  id            uuid primary key default uuid_generate_v7(),
  org_id        uuid not null references organization(id) on delete cascade,
  key           text not null,
  name          text not null,
  provider      text not null,
  version       text not null,
  purpose       ai_purpose not null,
  -- 'high' triggers the human-oversight constraint at the bottom of this file.
  risk_tier     text not null default 'high'
                check (risk_tier in ('high', 'limited', 'minimal')),
  documentation_url text,
  is_active     boolean not null default false,
  approved_by   uuid references app_user(id) on delete set null,
  approved_at   timestamptz,
  retired_at    timestamptz,
  created_at    timestamptz not null default now(),
  updated_at    timestamptz not null default now(),
  unique (org_id, key, version),
  -- No model runs until a named person has signed it off.
  constraint ai_model_activation check (not is_active or approved_by is not null)
);

create type model_run_status as enum ('running', 'succeeded', 'failed', 'timeout');

-- One row per invocation, append-only, retained. This is the Article 12 log.
create table model_run (
  id             uuid primary key default uuid_generate_v7(),
  org_id         uuid not null references organization(id) on delete cascade,
  ai_model_id    uuid not null references ai_model(id) on delete restrict,
  application_id uuid references application(id) on delete set null,
  candidate_id   uuid references candidate(id) on delete set null,
  document_id    uuid references document(id) on delete set null,
  status         model_run_status not null default 'running',
  -- What the model actually saw. Without this an output cannot be reproduced
  -- or challenged a year later.
  input_snapshot jsonb,
  output         jsonb,
  score          numeric(6,3),
  status_reason  text,
  started_at     timestamptz not null default now(),
  finished_at    timestamptz,
  latency_ms     integer,
  cost_cents     numeric(10,4)
);

create index on model_run (application_id, started_at desc);
create index on model_run (ai_model_id, started_at desc);
create index on model_run (org_id, started_at desc);

create trigger model_run_append_only before update or delete on model_run
  for each row execute function forbid_mutation();

-- Why the score is what it is. The research names unexplained match scores as
-- one of the loudest complaints about incumbents, and the Act requires an
-- explanation to be available. A score with no components is a bug: the
-- interface reads this table, not the scalar.
create table score_component (
  id           uuid primary key default uuid_generate_v7(),
  org_id       uuid not null references organization(id) on delete cascade,
  model_run_id uuid not null references model_run(id) on delete cascade,
  factor_key   text not null,
  factor_label text not null,
  weight       numeric(6,3) not null,
  value        numeric(6,3) not null,
  contribution numeric(6,3) not null,
  -- The span of the resume this factor was drawn from, quoted back verbatim.
  evidence     text,
  position     integer not null default 0,
  unique (model_run_id, factor_key)
);

create index on score_component (model_run_id, position);

create trigger score_component_append_only before update or delete on score_component
  for each row execute function forbid_mutation();

create type review_action as enum ('accepted', 'overridden', 'ignored');

-- Article 14: meaningful human oversight has to be demonstrable, which means
-- recorded. A reviewer who disagrees and overrides is the healthy case, and
-- the override rate per model is a metric worth watching.
create table human_review (
  id           uuid primary key default uuid_generate_v7(),
  org_id       uuid not null references organization(id) on delete cascade,
  model_run_id uuid not null references model_run(id) on delete cascade,
  reviewer_id  uuid not null references app_user(id) on delete restrict,
  action       review_action not null,
  agreed       boolean not null,
  rationale    text,
  reviewed_at  timestamptz not null default now(),
  constraint human_review_override_reason check (
    action <> 'overridden' or rationale is not null
  )
);

create index on human_review (model_run_id);
create index on human_review (reviewer_id, reviewed_at desc);

-- Candidate-facing transparency: proof that the disclosure was shown, which
-- version, and when.
create table ai_disclosure_ack (
  id             uuid primary key default uuid_generate_v7(),
  org_id         uuid not null references organization(id) on delete cascade,
  application_id uuid not null references application(id) on delete cascade,
  notice_id      uuid not null references privacy_notice(id) on delete restrict,
  shown_at       timestamptz not null default now(),
  acknowledged_at timestamptz,
  unique (application_id, notice_id)
);

-- ---------------------------------------------------------------------------
-- Wiring the register to the decision log
-- ---------------------------------------------------------------------------

alter table decision
  add column model_run_id uuid references model_run(id) on delete restrict,
  add column human_review_id uuid references human_review(id) on delete restrict;

create index on decision (model_run_id) where model_run_id is not null;

alter table decision
  add constraint decision_automated_has_run
  check (not is_automated or model_run_id is not null);

-- The constraint that does the regulatory work. A decision driven by a
-- high-risk system cannot be written at all unless a human review of that
-- specific run exists. Enforced in the database, so no code path, import or
-- integration can route around it.
create or replace function enforce_high_risk_oversight() returns trigger
language plpgsql as $$
declare
  v_tier text;
begin
  if new.model_run_id is null or not new.is_automated then
    return new;
  end if;

  select m.risk_tier into v_tier
    from model_run r
    join ai_model m on m.id = r.ai_model_id
   where r.id = new.model_run_id;

  if v_tier = 'high' and new.human_review_id is null then
    raise exception
      'Decision on application % is driven by a high-risk AI system and requires a recorded human review (EU AI Act Art. 14)',
      new.application_id
      using errcode = 'restrict_violation';
  end if;

  if new.human_review_id is not null then
    perform 1 from human_review
     where id = new.human_review_id and model_run_id = new.model_run_id;
    if not found then
      raise exception 'human_review % does not review model_run %',
        new.human_review_id, new.model_run_id
        using errcode = 'restrict_violation';
    end if;
  end if;

  return new;
end $$;

create trigger decision_high_risk_oversight before insert on decision
  for each row execute function enforce_high_risk_oversight();

create trigger retention_policy_updated_at before update on retention_policy
  for each row execute function set_updated_at();
create trigger dsr_request_updated_at before update on dsr_request
  for each row execute function set_updated_at();
create trigger ai_model_updated_at before update on ai_model
  for each row execute function set_updated_at();
