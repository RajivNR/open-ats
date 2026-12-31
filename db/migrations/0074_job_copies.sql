-- 0074_job_copies.sql
-- A job can start as a copy of another.
--
-- Most requisitions repeat one the team has run before: the same pipeline,
-- scorecards, interview kits, application questions, places and hiring team.
-- A copy keeps a pointer back to its original, so the job page can say where
-- it came from and the approval panel can start from the chain that approved
-- the original. In every other respect it is a new requisition: a draft, not
-- published anywhere, with no applications, and approved on its own when the
-- organization requires approval.
--
-- The pointer is only a pointer. Deleting the original clears it, and a person
-- who cannot see the original is not shown it: the job row it names is still
-- behind the original's own row-level policy.

alter table job add column copied_from_job_id uuid;
alter table job add constraint job_copied_from_fkey
  foreign key (org_id, copied_from_job_id) references job (org_id, id)
  on delete set null (copied_from_job_id);
create index on job (copied_from_job_id) where copied_from_job_id is not null;
