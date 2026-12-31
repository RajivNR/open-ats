-- 0149_decision_checks_read_the_row.sql
-- A decision's integrity checks read the application; whether the caller may
-- decide is row-level security's answer, not theirs.
--
-- validate_decision() (0021) begins by reading the application the decision is
-- about, for its organization and its current stage, and locks it so that two
-- decisions cannot race. It read it as the caller, which made its first
-- sentence wrong for anyone who may insert nothing: a caller who cannot see
-- the application got "not found", and was told
--
--   Decision application is outside this organization
--
-- about a row that is inside it. A sourcer is exactly that caller (0144,
-- 0145): they are on the hiring team, so they can see the job, and they are
-- deliberately not among the roles that may read its applications (0116), so
-- the arrival is theirs and everything after it is the hiring team's. Trying
-- to advance someone is refused either way -- the restrictive decision_insert
-- policy requires can_manage_job -- but refused with a message that sends
-- whoever reads it hunting a tenancy bug that does not exist.
--
-- So the function now reads as its owner. The split is the one the schema
-- already draws everywhere else: integrity is the trigger's business, and
-- permission is the policy's. Nothing is widened by it. A caller who passes
-- decision_insert can already see the application -- that policy's own
-- subquery reads `application` under row-level security -- so for every
-- insert that was going to be allowed the function sees exactly what it saw
-- before. What changes is the one it was never going to allow: the row is
-- found, the organization is checked honestly against it, and the insert is
-- then refused by the policy, as a privilege refusal rather than a lie.
--
-- Cross-tenant references stay impossible, and the check that stops them
-- matters more now that the read is not scoped for us: decision.org_id must
-- equal current_org_id() (tenant_isolation, 0008), and the application's
-- org_id must equal decision.org_id (below). An application in another
-- organization still raises, as it did when it was merely invisible.
--
-- The body is 0021's, unchanged except for the two lines at the top. It is
-- repeated in full because that is what replacing a function means.

create or replace function validate_decision() returns trigger
language plpgsql security definer set search_path = public, pg_temp as $$
declare a application; s job_stage; r reason_code;
begin
 select * into a from application where id = new.application_id for update;
 if not found or a.org_id <> new.org_id then
   raise exception 'Decision application is outside this organization' using errcode = 'restrict_violation';
 end if;
 if new.actor_kind = 'user' and current_user_id() is not null
    and new.actor_user_id is distinct from current_user_id() then
   raise exception 'Decision actor does not match session' using errcode = 'restrict_violation';
 end if;
 -- The serialized state, rather than a stale client read, supplies the source.
 new.from_stage_id := a.current_stage_id;
 if new.to_stage_id is not null then
   select * into s from job_stage where id = new.to_stage_id;
   if not found or s.job_id <> a.job_id or s.org_id <> a.org_id then
     raise exception 'Target stage must belong to this job' using errcode = 'restrict_violation';
   end if;
   if s.kind = 'hired' and new.decision_type = 'advance' then new.decision_type := 'hire'; end if;
 end if;
 if new.decision_type in ('apply','advance') and new.to_stage_id is null then
   raise exception 'This decision needs a target stage' using errcode = 'restrict_violation';
 end if;
 if a.status in ('hired','rejected','withdrawn') and new.decision_type <> 'reopen' then
   raise exception 'Reopen a closed application before changing it' using errcode = 'restrict_violation';
 end if;
 if new.decision_type = 'reopen' and a.status not in ('hired','rejected','withdrawn') then
   raise exception 'Only a closed application can be reopened' using errcode = 'restrict_violation';
 end if;
 if new.reason_code_id is not null then
   select * into r from reason_code where id = new.reason_code_id;
   if not found or r.org_id <> a.org_id or not r.is_active then
     raise exception 'Reason code is not active in this organization' using errcode = 'restrict_violation';
   end if;
   if r.requires_note and nullif(trim(new.note), '') is null then
     raise exception 'This reason requires a note' using errcode = 'restrict_violation';
   end if;
   if (new.decision_type = 'reject' and r.category <> 'rejection') or
      (new.decision_type = 'withdraw' and r.category <> 'withdrawal') or
      (new.decision_type = 'hold' and r.category <> 'hold') or
      (new.decision_type = 'offer_decline' and r.category <> 'offer_declined') then
     raise exception 'Reason category does not match decision' using errcode = 'restrict_violation';
   end if;
 end if;
 return new;
end $$;

revoke all on function validate_decision() from public;
comment on function validate_decision() is
  'Integrity checks for a decision, read as the owner so they describe the row rather '
  'than the caller''s view of it (0149). Who may decide is decision_insert''s answer.';
