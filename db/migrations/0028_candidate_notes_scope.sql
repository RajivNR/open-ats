-- The note table (0006) predates per-candidate/job authorization and so far
-- has only the blanket tenant_isolation policy every org-scoped table gets:
-- any active member of the organization could read or write any note,
-- including one on a confidential job or a candidate they cannot otherwise
-- see. Exposing notes over the API for the first time, scope them the same
-- way the record they are attached to is scoped, and respect the visibility
-- a person chose when they wrote one.
--
-- 'restricted' (mention-gated) visibility is schema-supported but nothing
-- writes it through the API yet; it is treated the same as 'team' until a
-- mentions UI exists, so it is never more open than intended in the meantime.
create policy note_target_scope on note as restrictive using (
  (candidate_id is not null and can_access_candidate(candidate_id)) or
  (application_id is not null and exists(
    select 1 from application a where a.id = application_id and can_view_job(a.job_id)
  )) or
  (job_id is not null and can_view_job(job_id))
);

create policy note_visibility on note as restrictive using (
  visibility <> 'private' or author_id = current_user_id()
);

-- A note is a person's own working note, unlike a decision or a message: it
-- may be corrected. Only its author may, and only while they still have
-- access to what it is attached to (note_target_scope still applies).
create policy note_author_write on note as restrictive for update
  using (author_id = current_user_id()) with check (author_id = current_user_id());

-- No delete policy is added deliberately: RLS denies by default, so the
-- blanket delete grant from 0008 has no effect on this table.
