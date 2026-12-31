-- 0055_interview_question_bank.sql
-- A library of interview questions an organization asks, the kits they are
-- grouped into, and the notes interviewers record against them.
--
-- The point of a bank is that a question is written and reviewed once, away
-- from the pressure of a live interview, rather than improvised per panel.
-- Two consequences shape the schema:
--
-- A question carries guidance -- what a strong answer contains, what a weak
-- one looks like. A question without it invites each interviewer to invent a
-- private bar, which is the thing structured interviewing exists to prevent.
--
-- A question may name the scorecard_attribute it produces evidence for. The
-- link is optional: plenty of good questions open a conversation rather than
-- score a criterion. Where it is set, a rating traces back to a question that
-- was actually asked.
--
-- A question that has been asked is retired, never deleted, so an interviewer's
-- note keeps the question it answers. Notes snapshot the prompt for the same
-- reason application_answer does: rewording a question later must not change
-- what an earlier interviewer appears to have been answering.

-- ---------------------------------------------------------------------------
-- The bank
-- ---------------------------------------------------------------------------

create table interview_question (
  id           uuid primary key default uuid_generate_v7(),
  org_id       uuid not null references organization(id) on delete cascade,
  prompt       text not null check (length(trim(prompt)) between 1 and 1000),
  -- What to listen for. Shown to the interviewer beside the question.
  guidance     text check (guidance is null or length(guidance) <= 4000),
  -- Free tags: 'system design', 'ownership', 'python'. Used to find questions
  -- when assembling a kit, not to score anything.
  tags         text[] not null default '{}',
  -- The criterion this question produces evidence for, when it has one.
  -- set null: dropping a template must not delete the questions that fed it.
  attribute_id uuid references scorecard_attribute(id) on delete set null,
  retired_at   timestamptz,
  created_by   uuid references app_user(id) on delete set null,
  created_at   timestamptz not null default now(),
  updated_at   timestamptz not null default now(),
  constraint interview_question_tags check (
    cardinality(tags) <= 20
    and array_position(tags, null) is null
    and array_position(tags, '') is null
  )
);
create index on interview_question (org_id) where retired_at is null;
create index on interview_question (attribute_id) where attribute_id is not null;
create index on interview_question using gin (tags);

create trigger interview_question_updated_at before update on interview_question
  for each row execute function set_updated_at();

alter table interview_question enable row level security;
alter table interview_question force row level security;
create policy tenant_isolation on interview_question
  using (org_id = current_org_id()) with check (org_id = current_org_id());
-- Read by any member -- an interviewer needs the question and its guidance --
-- but written only by administrators, like the scorecard templates it sits
-- beside. A bank anyone can edit mid-loop is not a bank.
create policy interview_question_insert on interview_question
  as restrictive for insert with check (is_org_admin());
create policy interview_question_update on interview_question
  as restrictive for update using (is_org_admin()) with check (is_org_admin());
create policy interview_question_delete on interview_question
  as restrictive for delete using (is_org_admin());
grant select, insert, update, delete on interview_question to ats_app;

create trigger interview_question_audit after insert or update on interview_question
  for each row execute function audit_product_change();

-- ---------------------------------------------------------------------------
-- Kits: a named, ordered group of questions
-- ---------------------------------------------------------------------------

create table interview_question_set (
  id          uuid primary key default uuid_generate_v7(),
  org_id      uuid not null references organization(id) on delete cascade,
  name        text not null check (length(trim(name)) between 1 and 200),
  description text check (description is null or length(description) <= 2000),
  is_active   boolean not null default true,
  created_by  uuid references app_user(id) on delete set null,
  created_at  timestamptz not null default now(),
  updated_at  timestamptz not null default now(),
  unique (org_id, name)
);

create trigger interview_question_set_updated_at before update on interview_question_set
  for each row execute function set_updated_at();

alter table interview_question_set enable row level security;
alter table interview_question_set force row level security;
create policy tenant_isolation on interview_question_set
  using (org_id = current_org_id()) with check (org_id = current_org_id());
create policy interview_question_set_insert on interview_question_set
  as restrictive for insert with check (is_org_admin());
create policy interview_question_set_update on interview_question_set
  as restrictive for update using (is_org_admin()) with check (is_org_admin());
create policy interview_question_set_delete on interview_question_set
  as restrictive for delete using (is_org_admin());
grant select, insert, update, delete on interview_question_set to ats_app;

create trigger interview_question_set_audit after insert or update on interview_question_set
  for each row execute function audit_product_change();

create table interview_question_set_item (
  id          uuid primary key default uuid_generate_v7(),
  org_id      uuid not null references organization(id) on delete cascade,
  set_id      uuid not null references interview_question_set(id) on delete cascade,
  -- restrict: removing a question from the bank means retiring it, which
  -- leaves the kits that use it intact and visible.
  question_id uuid not null references interview_question(id) on delete restrict,
  position    integer not null,
  created_at  timestamptz not null default now(),
  unique (set_id, question_id),
  constraint question_set_item_position_unique
    unique (set_id, position) deferrable initially deferred
);
create index on interview_question_set_item (set_id, position);
create index on interview_question_set_item (question_id);

alter table interview_question_set_item enable row level security;
alter table interview_question_set_item force row level security;
create policy tenant_isolation on interview_question_set_item
  using (org_id = current_org_id()) with check (org_id = current_org_id());
create policy interview_question_set_item_insert on interview_question_set_item
  as restrictive for insert with check (is_org_admin());
create policy interview_question_set_item_update on interview_question_set_item
  as restrictive for update using (is_org_admin()) with check (is_org_admin());
create policy interview_question_set_item_delete on interview_question_set_item
  as restrictive for delete using (is_org_admin());
grant select, insert, update, delete on interview_question_set_item to ats_app;

-- ---------------------------------------------------------------------------
-- Which kit a job stage uses
-- ---------------------------------------------------------------------------

-- Mirrors job_stage_scorecard: fixing the questions to the stage, before
-- anyone meets the candidate, is the point. Unlike job_stage_scorecard this
-- is scoped to job management rather than left on tenant-wide RLS -- a job
-- stage belongs to one job, and whoever cannot manage that job has no
-- business changing what its panel asks.
create table job_stage_question_set (
  org_id       uuid not null references organization(id) on delete cascade,
  job_stage_id uuid not null references job_stage(id) on delete cascade,
  set_id       uuid not null references interview_question_set(id) on delete restrict,
  created_at   timestamptz not null default now(),
  primary key (job_stage_id, set_id)
);
create index on job_stage_question_set (set_id);

alter table job_stage_question_set enable row level security;
alter table job_stage_question_set force row level security;
create policy tenant_isolation on job_stage_question_set
  using (org_id = current_org_id()) with check (org_id = current_org_id());
create policy job_stage_question_set_read on job_stage_question_set
  as restrictive for select using (
    exists (select 1 from job_stage s where s.id = job_stage_question_set.job_stage_id
              and can_view_job(s.job_id))
  );
create policy job_stage_question_set_insert on job_stage_question_set
  as restrictive for insert with check (
    exists (select 1 from job_stage s where s.id = job_stage_question_set.job_stage_id
              and can_manage_job(s.job_id))
  );
create policy job_stage_question_set_delete on job_stage_question_set
  as restrictive for delete using (
    exists (select 1 from job_stage s where s.id = job_stage_question_set.job_stage_id
              and can_manage_job(s.job_id))
  );
grant select, insert, update, delete on job_stage_question_set to ats_app;

-- ---------------------------------------------------------------------------
-- What this panel asks, and who asks it
-- ---------------------------------------------------------------------------

-- One row per question this interview covers. assigned_to names the
-- interviewer who owns it; null means the whole panel.
--
-- The unique constraint on (interview_id, question_id) is the feature: a
-- question belongs to one interviewer on a given interview, so a four-person
-- loop stops spending three of its slots on the same opening question.
create table interview_question_assignment (
  id           uuid primary key default uuid_generate_v7(),
  org_id       uuid not null references organization(id) on delete cascade,
  interview_id uuid not null references interview(id) on delete cascade,
  question_id  uuid not null references interview_question(id) on delete restrict,
  assigned_to  uuid references app_user(id) on delete set null,
  position     integer not null default 0,
  created_at   timestamptz not null default now(),
  unique (interview_id, question_id)
);
create index on interview_question_assignment (interview_id, position);
create index on interview_question_assignment (assigned_to, interview_id);
create index on interview_question_assignment (question_id);

alter table interview_question_assignment enable row level security;
alter table interview_question_assignment force row level security;
create policy tenant_isolation on interview_question_assignment
  using (org_id = current_org_id()) with check (org_id = current_org_id());
create policy interview_question_assignment_read on interview_question_assignment
  as restrictive for select using (
    exists (
      select 1 from interview i join application a on a.id = i.application_id
       where i.id = interview_question_assignment.interview_id and can_view_job(a.job_id)
    )
  );
-- Dividing the questions is part of scheduling, so it takes the same rights.
create policy interview_question_assignment_insert on interview_question_assignment
  as restrictive for insert with check (
    exists (
      select 1 from interview i join application a on a.id = i.application_id
       where i.id = interview_question_assignment.interview_id and can_manage_job(a.job_id)
    )
  );
create policy interview_question_assignment_update on interview_question_assignment
  as restrictive for update using (
    exists (
      select 1 from interview i join application a on a.id = i.application_id
       where i.id = interview_question_assignment.interview_id and can_manage_job(a.job_id)
    )
  ) with check (
    exists (
      select 1 from interview i join application a on a.id = i.application_id
       where i.id = interview_question_assignment.interview_id and can_manage_job(a.job_id)
    )
  );
create policy interview_question_assignment_delete on interview_question_assignment
  as restrictive for delete using (
    exists (
      select 1 from interview i join application a on a.id = i.application_id
       where i.id = interview_question_assignment.interview_id and can_manage_job(a.job_id)
    )
  );
grant select, insert, update, delete on interview_question_assignment to ats_app;

-- ---------------------------------------------------------------------------
-- What the candidate actually said
-- ---------------------------------------------------------------------------

-- A note hangs off the interviewer's own scorecard, not off the interview, so
-- it inherits the rule that only its author may revise it. The prompt is
-- copied in: the note has to keep the question it answers even after the bank
-- moves on.
create table interview_question_note (
  id           uuid primary key default uuid_generate_v7(),
  org_id       uuid not null references organization(id) on delete cascade,
  scorecard_id uuid not null references scorecard(id) on delete cascade,
  question_id  uuid not null references interview_question(id) on delete restrict,
  -- The question as this interviewer was asked to put it.
  prompt       text not null,
  note         text check (note is null or length(note) <= 10000),
  created_at   timestamptz not null default now(),
  updated_at   timestamptz not null default now(),
  unique (scorecard_id, question_id)
);
create index on interview_question_note (scorecard_id);
create index on interview_question_note (question_id);

create trigger interview_question_note_updated_at before update on interview_question_note
  for each row execute function set_updated_at();

alter table interview_question_note enable row level security;
alter table interview_question_note force row level security;
create policy tenant_isolation on interview_question_note
  using (org_id = current_org_id()) with check (org_id = current_org_id());
create policy interview_question_note_read on interview_question_note
  as restrictive for select using (
    exists (
      select 1 from scorecard s join application a on a.id = s.application_id
       where s.id = interview_question_note.scorecard_id and can_view_job(a.job_id)
    )
  );
create policy interview_question_note_write on interview_question_note
  as restrictive for insert with check (
    exists (select 1 from scorecard s where s.id = interview_question_note.scorecard_id
              and s.submitted_by = current_user_id())
  );
create policy interview_question_note_update on interview_question_note
  as restrictive for update
  using (exists (select 1 from scorecard s where s.id = interview_question_note.scorecard_id
                   and s.submitted_by = current_user_id()))
  with check (exists (select 1 from scorecard s where s.id = interview_question_note.scorecard_id
                        and s.submitted_by = current_user_id()));
create policy interview_question_note_delete on interview_question_note
  as restrictive for delete using (
    exists (select 1 from scorecard s where s.id = interview_question_note.scorecard_id
              and s.submitted_by = current_user_id())
  );
grant select, insert, update, delete on interview_question_note to ats_app;

-- ---------------------------------------------------------------------------
-- Retiring rather than deleting
-- ---------------------------------------------------------------------------

-- A question that has been asked, or that a kit still lists, must not leave a
-- note pointing at nothing. The foreign keys above are already `restrict`, so
-- the delete fails; this turns that into an error an administrator can act on.
create function interview_question_delete_guard() returns trigger
language plpgsql as $$
begin
  if exists (select 1 from interview_question_note n where n.question_id = old.id) then
    raise exception 'question has been asked: retire it instead of deleting it'
      using errcode = 'restrict_violation';
  end if;
  if exists (select 1 from interview_question_set_item i where i.question_id = old.id) then
    raise exception 'question is still in a kit: remove it from the kit first'
      using errcode = 'restrict_violation';
  end if;
  return old;
end $$;
revoke all on function interview_question_delete_guard() from public;

create trigger interview_question_delete_guard before delete on interview_question
  for each row execute function interview_question_delete_guard();
