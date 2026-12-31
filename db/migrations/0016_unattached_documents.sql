-- 0016_unattached_documents.sql
-- A document may now exist before it belongs to anyone.
--
-- Migration 0004 required every document to name a candidate or an application.
-- That was right when the only way a document arrived was a recruiter attaching
-- it to somebody who already existed.
--
-- The public careers site broke the assumption, and correctly. Someone uploads a
-- CV, is shown what we read from it, and may then close the tab. Creating a
-- candidate record at upload time would mean manufacturing a person out of an
-- abandoned form, and holding their personal data on the basis of an
-- application they never made.
--
-- So ownership becomes eventual rather than immediate. What stops that
-- degenerating into a pile of orphaned resumes is not a constraint, because a
-- CHECK cannot see another table; it is the draft's expiry plus a job that
-- deletes what expired. The view below is what that job reads.

alter table document drop constraint document_has_owner;

comment on column document.candidate_id is
  'Null while a careers-site upload is still a draft. Set when the applicant submits. Anything still null past the draft window is an abandonment: see v_orphaned_documents.';

-- Uploads nobody ever attached to an application. These are the residue of
-- abandoned forms and should be deleted, not retained: there is no lawful basis
-- for keeping a CV from someone who decided not to apply.
create view v_orphaned_documents with (security_invoker = true) as
select d.id            as document_id,
       d.org_id,
       d.storage_key,
       d.filename,
       d.byte_size,
       d.created_at,
       dr.expires_at   as draft_expires_at,
       dr.id is null   as never_had_a_draft
  from document d
  left join careers_draft dr on dr.document_id = d.id
 where d.candidate_id is null
   and d.application_id is null
   and (dr.id is null or (dr.consumed_at is null and dr.expires_at < now()))
   -- A grace period beyond the draft window, so a slow applicant who is still
   -- typing does not have the file deleted from under them.
   and d.created_at < now() - interval '1 day';

grant select on v_orphaned_documents to ats_app;

comment on view v_orphaned_documents is
  'Careers-site uploads from applications that were never submitted. The retention job deletes these; keeping a CV from someone who did not apply has no lawful basis.';
