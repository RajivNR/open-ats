-- 0065_question_library.sql
-- A library of application questions shared across jobs, and a follow-up when
-- an answer misses a requirement.
--
-- Every job has had to write its own questions. The same right-to-work or
-- notice-period question was retyped per job, worded slightly differently each
-- time, which makes the answers hard to compare and easy to get wrong.
--
-- The library is copied, not linked. A job takes its own copy of a question,
-- with a pointer back to the library row it came from, and editing the library
-- afterwards changes nothing that is already being asked. That follows the rule
-- migration 0051 set for answers: what a person was asked stays exactly as it
-- was asked, and a live posting never changes under an applicant mid-form.
--
-- The follow-up is the other half of the promise in 0051. A missed requirement
-- flags an answer for a person rather than rejecting anyone; until now nothing
-- told that person it was waiting. A rule can now create a follow-up task when
-- an application arrives with an answer that misses a requirement. It can only
-- ever create a task: automation does not write to a candidate about a
-- requirement they missed, because that is the adverse decision the product
-- promises a person will make.

create table application_question_library (
  id               uuid primary key default uuid_generate_v7(),
  org_id           uuid not null references organization(id) on delete cascade,
  prompt           text not null check (length(trim(prompt)) between 1 and 500),
  help_text        text check (help_text is null or length(help_text) <= 1000),
  kind             question_kind not null,
  -- The same shape as job_question: [{"id": "...", "label": "..."}].
  options          jsonb not null default '[]',
  -- What a copy starts with; a job may change its own copy afterwards.
  is_required      boolean not null default false,
  accepted_answers text[],
  minimum_number   numeric,
  retired_at       timestamptz,
  created_by       uuid references app_user(id) on delete set null,
  created_at       timestamptz not null default now(),
  updated_at       timestamptz not null default now(),
  constraint library_question_options check (
    jsonb_typeof(options) = 'array'
    and (kind in ('single_choice', 'multiple_choice')) = (jsonb_array_length(options) >= 2)
    and jsonb_array_length(options) <= 50
  ),
  constraint library_question_requirement check (
    (accepted_answers is null or (kind in ('yes_no', 'single_choice')
                                  and cardinality(accepted_answers) >= 1))
    and (minimum_number is null or kind = 'number')
    and (kind <> 'yes_no' or accepted_answers is null or accepted_answers <@ array['yes', 'no'])
  )
);
-- One live wording per question: the point of a library is that everyone asks
-- the same one. A retired question keeps its wording out of the way.
create unique index application_question_library_prompt
  on application_question_library (org_id, lower(trim(prompt))) where retired_at is null;

create trigger application_question_library_updated_at before update
  on application_question_library
  for each row execute function set_updated_at();

alter table application_question_library enable row level security;
alter table application_question_library force row level security;
create policy tenant_isolation on application_question_library
  using (org_id = current_org_id()) with check (org_id = current_org_id());
-- Anyone who can manage a job can copy from it, so everyone reads it;
-- curating it is configuration, like the interview question bank.
create policy library_admin_write on application_question_library as restrictive for insert
  with check (is_org_admin());
create policy library_admin_update on application_question_library as restrictive for update
  using (is_org_admin()) with check (is_org_admin());
create policy library_admin_delete on application_question_library as restrictive for delete
  using (is_org_admin());
grant select, insert, update, delete on application_question_library to ats_app;

-- Where a job's question came from. Null for one written for that job alone.
-- Set null on delete: a library question that was never asked can be deleted,
-- and the copies already asking it are unaffected.
alter table job_question
  add column library_question_id uuid references application_question_library(id)
    on delete set null;
create index on job_question (library_question_id) where library_question_id is not null;

comment on table application_question_library is
  'Application questions an organization asks across jobs. Copied into a job, never linked live.';
comment on column job_question.library_question_id is
  'The library question this was copied from, for reporting. Editing the library does not change it.';

-- ---------------------------------------------------------------------------
-- A follow-up when an answer misses a requirement
-- ---------------------------------------------------------------------------

-- The value is used only inside function bodies and by later statements in
-- other transactions: PostgreSQL refuses to read a new enum value in the
-- transaction that added it, which is why no check constraint below names it.
alter type automation_trigger add value 'requirement_missed';

-- What a check constraint would say if it could name the value: a rule on a
-- missed requirement creates a follow-up for a person and never writes to the
-- candidate. Kept as a trigger for that reason alone.
create function automation_rule_requirement_guard() returns trigger
language plpgsql set search_path = public, pg_temp as $$
begin
  if new.trigger = 'requirement_missed' then
    if new.action <> 'follow_up_task' then
      raise exception 'A missed requirement creates a follow-up for a person; it never emails the candidate'
        using errcode = 'check_violation';
    end if;
    if new.assignee = 'interviewer' then
      raise exception 'Choose who reviews it: the recruiter, hiring manager or job owner'
        using errcode = 'check_violation';
    end if;
  end if;
  return new;
end $$;
create trigger automation_rule_requirement_guard before insert or update on automation_rule
  for each row execute function automation_rule_requirement_guard();
