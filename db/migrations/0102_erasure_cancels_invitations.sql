-- Erasing someone takes their interviews off the panel's calendars.
--
-- Erasure withdraws a person's open applications, which since 0100 cancels
-- their interviews still to come, but it also deleted every invitation about
-- those interviews (0043), so the worker had nothing to cancel and each
-- interviewer kept a calendar event for an interview that would never happen.
-- Now the candidate's own invitations and anything not yet sent still go; an
-- invitation an interviewer already holds stays, emptied of the person, so its
-- cancellation can follow. The cancellation names nobody: an erased candidate
-- is "a candidate".

create or replace function forget_interview_invites() returns trigger
language plpgsql security definer set search_path = public, pg_temp as $$
begin
  if new.redacted_at is not null and old.redacted_at is null then
    delete from interview_invite v
     using interview i, application a
     where v.interview_id = i.id and i.application_id = a.id and a.candidate_id = new.id
       and (v.recipient_kind = 'candidate' or v.status not in ('sent', 'delivered'));
    update interview_invite v
       set subject = 'Interview', body_text = 'Removed when the candidate''s data was erased.',
           ics = ''
      from interview i, application a
     where v.interview_id = i.id and i.application_id = a.id and a.candidate_id = new.id;
  end if;
  return new;
end $$;
