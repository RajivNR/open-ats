-- 0056_question_drafting.sql
-- Questions a model drafts from a job, and the person who decides on each.
--
-- A draft is not a question. It sits in its own table until an administrator
-- approves it, and only then is a row written to interview_question. Nothing a
-- model writes reaches a panel without a named person putting it there.
--
-- Every draft carries the model_run that produced it, and every decision writes
-- a human_review row against that run: accepted when approved as drafted,
-- overridden when approved with edits or discarded, with the reason. That pair
-- is what makes the oversight demonstrable rather than asserted -- the same
-- shape the register already uses for scoring, applied to generation.
--
-- Drafting reads the job, never the candidate. A model that never sees an
-- applicant cannot rank one, which is what keeps this out of the Annex III
-- tier that match scoring sits in.

create type question_draft_status as enum ('pending', 'approved', 'discarded');

create table interview_question_draft (
  id            uuid primary key default uuid_generate_v7(),
  org_id        uuid not null references organization(id) on delete cascade,
  -- What it was drafted from. Kept so a reviewer can see the job beside the
  -- question; deleting the job leaves the drafts readable but unattached.
  job_id        uuid references job(id) on delete set null,
  -- The Article 12 log entry for the invocation that produced this draft.
  -- restrict: the run may not be deleted out from under its output.
  model_run_id  uuid not null references model_run(id) on delete restrict,
  prompt        text not null check (length(trim(prompt)) between 1 and 1000),
  guidance      text check (guidance is null or length(guidance) <= 4000),
  tags          text[] not null default '{}',
  -- Why the model proposes it. Shown to the reviewer, never copied into the
  -- bank: the bank carries guidance for interviewers, not a sales pitch.
  rationale     text check (rationale is null or length(rationale) <= 2000),
  suggested_attribute_id uuid references scorecard_attribute(id) on delete set null,
  status        question_draft_status not null default 'pending',
  -- What it became. Null while pending, and null forever if discarded.
  question_id   uuid references interview_question(id) on delete set null,
  decided_by    uuid references app_user(id) on delete set null,
  decided_at    timestamptz,
  decided_note  text check (decided_note is null or length(decided_note) <= 2000),
  created_at    timestamptz not null default now(),
  constraint question_draft_decided check (
    (status = 'pending') = (decided_at is null)
    and (status = 'pending') = (decided_by is null)
  ),
  -- A discarded draft must say why. An approved one must point at the question
  -- it became, so no draft can be marked approved without one existing.
  constraint question_draft_outcome check (
    (status <> 'discarded' or decided_note is not null)
    and (status = 'approved') = (question_id is not null)
  ),
  constraint question_draft_tags check (
    cardinality(tags) <= 20
    and array_position(tags, null) is null
    and array_position(tags, '') is null
  )
);
create index on interview_question_draft (org_id, created_at desc) where status = 'pending';
create index on interview_question_draft (model_run_id);
create index on interview_question_draft (job_id);

alter table interview_question_draft enable row level security;
alter table interview_question_draft force row level security;
create policy tenant_isolation on interview_question_draft
  using (org_id = current_org_id()) with check (org_id = current_org_id());
-- Drafting and deciding are both administration, like the bank they feed.
create policy question_draft_read on interview_question_draft
  as restrictive for select using (is_org_admin());
create policy question_draft_insert on interview_question_draft
  as restrictive for insert with check (is_org_admin());
create policy question_draft_update on interview_question_draft
  as restrictive for update using (is_org_admin()) with check (is_org_admin());
create policy question_draft_delete on interview_question_draft
  as restrictive for delete using (is_org_admin());
grant select, insert, update, delete on interview_question_draft to ats_app;

-- A decided draft is a record of what a person did with a model's output, so
-- it stops being editable once decided. Without this the audit trail could be
-- rewritten after the fact, which is the one thing it exists to prevent.
create function question_draft_decisions_are_final() returns trigger
language plpgsql as $$
begin
  if old.status <> 'pending' then
    raise exception 'this draft has already been decided'
      using errcode = 'restrict_violation';
  end if;
  return new;
end $$;
revoke all on function question_draft_decisions_are_final() from public;

create trigger question_draft_decisions_are_final before update on interview_question_draft
  for each row execute function question_draft_decisions_are_final();

-- Approving a draft must leave a human_review row against its model_run.
-- Enforced here rather than in the application: the review record is the
-- evidence of oversight, and evidence that depends on the caller remembering
-- to write it is not evidence.
create function question_draft_requires_review() returns trigger
language plpgsql as $$
begin
  if new.status = 'pending' then
    return new;
  end if;
  if not exists (
    select 1 from human_review r
     where r.model_run_id = new.model_run_id and r.reviewer_id = new.decided_by
  ) then
    raise exception 'record the human review before deciding this draft'
      using errcode = 'restrict_violation';
  end if;
  return new;
end $$;
revoke all on function question_draft_requires_review() from public;

-- Deferred: the review and the decision are written in one transaction, and
-- this must not depend on which statement the caller runs first.
create constraint trigger question_draft_requires_review
  after update on interview_question_draft
  deferrable initially deferred
  for each row execute function question_draft_requires_review();

create trigger interview_question_draft_audit
  after insert or update on interview_question_draft
  for each row execute function audit_product_change();
