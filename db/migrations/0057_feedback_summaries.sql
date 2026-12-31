-- 0057_feedback_summaries.sql
-- A synthesis of what a panel said about one candidate at one stage.
--
-- This is the highest-risk thing in the repository, so it is the most fenced.
-- Three rules are enforced here rather than left to the interface:
--
-- 1. It never decides. A summary is an aid to reading feedback that already
--    exists; the decision log stays where it is, written by a person. Nothing
--    in this migration touches `decision`.
--
-- 2. It is not visible until a person has reviewed it. A summary is written
--    pending_review, and releasing it requires a human_review row against the
--    model_run, the same rule question drafts follow.
--
-- 3. It is never visible to an interviewer who still owes feedback at this
--    stage. Independent assessments are the entire reason structured
--    scorecards exist; a synthesis read before submitting would anchor the
--    interviewer to the panel's view, which is the specific harm the format
--    was designed to prevent. can_read_feedback_summary enforces it, so the
--    guarantee does not depend on a query remembering to filter.
--
-- The summary records exactly which scorecards it read. Feedback submitted
-- afterwards makes it stale, and stale is computable rather than guessed.

create type feedback_summary_status as enum ('pending_review', 'released', 'rejected');

create table feedback_summary (
  id             uuid primary key default uuid_generate_v7(),
  org_id         uuid not null references organization(id) on delete cascade,
  application_id uuid not null references application(id) on delete cascade,
  job_stage_id   uuid references job_stage(id) on delete set null,
  model_run_id   uuid not null references model_run(id) on delete restrict,
  -- What the panel said, in the model's words.
  summary        text not null check (length(trim(summary)) between 1 and 8000),
  -- Where interviewers agreed, and where they did not. Split is kept apart
  -- from summary on purpose: a synthesis that averages four interviewers into
  -- 'generally positive' buries the one dissent that mattered, and burying it
  -- is the failure mode worth designing against.
  agreed         jsonb not null default '[]',
  split          jsonb not null default '[]',
  unresolved     jsonb not null default '[]',
  -- Exactly the scorecards this read, so staleness is a fact rather than a guess.
  scorecard_ids  uuid[] not null default '{}',
  status         feedback_summary_status not null default 'pending_review',
  reviewed_by    uuid references app_user(id) on delete set null,
  reviewed_at    timestamptz,
  review_note    text check (review_note is null or length(review_note) <= 2000),
  created_at     timestamptz not null default now(),
  constraint feedback_summary_reviewed check (
    (status = 'pending_review') = (reviewed_at is null)
    and (status = 'pending_review') = (reviewed_by is null)
  ),
  -- A rejected summary must say why. A released one need not: the release is
  -- the statement.
  constraint feedback_summary_rejection check (
    status <> 'rejected' or review_note is not null
  ),
  constraint feedback_summary_shape check (
    jsonb_typeof(agreed) = 'array'
    and jsonb_typeof(split) = 'array'
    and jsonb_typeof(unresolved) = 'array'
  )
);
create index on feedback_summary (application_id, created_at desc);
create index on feedback_summary (model_run_id);
create index on feedback_summary (org_id) where status = 'pending_review';

-- ---------------------------------------------------------------------------
-- Who may read one
-- ---------------------------------------------------------------------------

-- View access to the job, and no unsubmitted scorecard of your own at this
-- stage. The second half is the anchoring guard: an interviewer who has not
-- yet written their own assessment must not read the panel's.
create function can_read_feedback_summary(p_application uuid, p_stage uuid)
returns boolean
language sql stable security definer set search_path = public, pg_temp as $$
  select exists (
      select 1 from application a
       where a.id = p_application and can_view_job(a.job_id)
    )
    and not exists (
      select 1 from interview i
        join interview_participant p on p.interview_id = i.id
       where i.application_id = p_application
         and (p_stage is null or i.job_stage_id = p_stage)
         and p.user_id = current_user_id()
         and p.role in ('interviewer', 'shadow')
         and i.status not in ('cancelled', 'no_show')
         and not exists (
           select 1 from scorecard s
            where s.interview_id = i.id
              and s.submitted_by = current_user_id()
              and s.submitted_at is not null
         )
    );
$$;
revoke all on function can_read_feedback_summary(uuid, uuid) from public;
-- The policy below is evaluated as ats_app, so ats_app has to be able to call
-- this. Revoking from public without granting here makes every read fail with
-- a permission error rather than an empty result.
grant execute on function can_read_feedback_summary(uuid, uuid) to ats_app;

alter table feedback_summary enable row level security;
alter table feedback_summary force row level security;
create policy tenant_isolation on feedback_summary
  using (org_id = current_org_id()) with check (org_id = current_org_id());

-- Released summaries to whoever may read one; a pending summary only to
-- whoever can manage the job, since reviewing it is their job -- and the
-- anchoring guard applies to them too, manager or not.
create policy feedback_summary_read on feedback_summary as restrictive for select using (
  can_read_feedback_summary(application_id, job_stage_id)
  and (
    status = 'released'
    or exists (
      select 1 from application a
       where a.id = feedback_summary.application_id and can_manage_job(a.job_id)
    )
  )
);
create policy feedback_summary_insert on feedback_summary as restrictive for insert with check (
  exists (
    select 1 from application a
     where a.id = feedback_summary.application_id and can_manage_job(a.job_id)
  )
);
create policy feedback_summary_update on feedback_summary as restrictive for update using (
  exists (
    select 1 from application a
     where a.id = feedback_summary.application_id and can_manage_job(a.job_id)
  )
) with check (
  exists (
    select 1 from application a
     where a.id = feedback_summary.application_id and can_manage_job(a.job_id)
  )
);
grant select, insert, update on feedback_summary to ats_app;

-- ---------------------------------------------------------------------------
-- Review before release
-- ---------------------------------------------------------------------------

create function feedback_summary_decisions_are_final() returns trigger
language plpgsql as $$
begin
  if old.status <> 'pending_review' then
    raise exception 'this summary has already been reviewed'
      using errcode = 'restrict_violation';
  end if;
  return new;
end $$;
revoke all on function feedback_summary_decisions_are_final() from public;

create trigger feedback_summary_decisions_are_final before update on feedback_summary
  for each row execute function feedback_summary_decisions_are_final();

create function feedback_summary_requires_review() returns trigger
language plpgsql as $$
begin
  if new.status = 'pending_review' then
    return new;
  end if;
  if not exists (
    select 1 from human_review r
     where r.model_run_id = new.model_run_id and r.reviewer_id = new.reviewed_by
  ) then
    raise exception 'record the human review before releasing this summary'
      using errcode = 'restrict_violation';
  end if;
  return new;
end $$;
revoke all on function feedback_summary_requires_review() from public;

create constraint trigger feedback_summary_requires_review
  after update on feedback_summary
  deferrable initially deferred
  for each row execute function feedback_summary_requires_review();

create trigger feedback_summary_audit after insert or update on feedback_summary
  for each row execute function audit_product_change();
