-- Private, autosaved working notes for a member of an interview panel.
-- Submitted scorecards remain the shared record of feedback.
create table interview_note (
  id uuid primary key default uuid_generate_v7(),
  org_id uuid not null references organization(id) on delete cascade,
  interview_id uuid not null references interview(id) on delete cascade,
  author_id uuid not null references app_user(id) on delete cascade,
  content text not null default '' check (length(content) <= 20000),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique (interview_id, author_id)
);

create trigger interview_note_updated_at before update on interview_note
  for each row execute function set_updated_at();

alter table interview_note enable row level security;
alter table interview_note force row level security;
create policy tenant_isolation on interview_note
  using (org_id = current_org_id()) with check (org_id = current_org_id());
create policy interview_note_read on interview_note as restrictive for select using (
  author_id = current_user_id()
  and exists (
    select 1 from interview i
    join application a on a.id = i.application_id
    join interview_participant p on p.interview_id = i.id
    where i.id = interview_note.interview_id
      and p.user_id = current_user_id() and can_view_job(a.job_id)
  )
);
create policy interview_note_insert on interview_note as restrictive for insert with check (
  author_id = current_user_id()
  and exists (
    select 1 from interview i
    join application a on a.id = i.application_id
    join interview_participant p on p.interview_id = i.id
    where i.id = interview_note.interview_id
      and p.user_id = current_user_id() and can_view_job(a.job_id)
  )
);
create policy interview_note_update on interview_note as restrictive for update
  using (author_id = current_user_id()) with check (author_id = current_user_id());
-- Erasure runs in a privileged transaction with this flag. Ordinary members
-- cannot delete drafts, including another interviewer's draft.
create policy interview_note_erase on interview_note as restrictive for delete
  using (current_setting('ats.erasure', true) = 'on');
grant select, insert, update, delete on interview_note to ats_app;

-- The existing candidate erasure routine sets redacted_at after clearing the
-- shared interview record. Remove working drafts in that same transaction.
create function erase_interview_notes_on_candidate_redaction() returns trigger
language plpgsql security definer set search_path = public, pg_temp as $$
begin
  if old.redacted_at is null and new.redacted_at is not null then
    delete from interview_note n using interview i, application a
     where n.interview_id = i.id and i.application_id = a.id
       and a.candidate_id = new.id;
  end if;
  return new;
end $$;
revoke all on function erase_interview_notes_on_candidate_redaction() from public;
create trigger candidate_erase_interview_notes after update of redacted_at on candidate
  for each row execute function erase_interview_notes_on_candidate_redaction();
