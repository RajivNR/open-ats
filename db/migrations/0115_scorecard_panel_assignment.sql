-- A submitted interview assessment must come from an assigned interviewer or
-- shadow, after the interview starts. Job visibility alone is insufficient.
create function can_submit_interview_feedback(p_interview uuid) returns boolean
language plpgsql stable security definer set search_path=public,pg_temp as $$
begin
  return exists (
    select 1 from interview i
    join interview_participant p on p.interview_id=i.id
    join membership m on m.org_id=i.org_id and m.user_id=p.user_id
    where i.id=p_interview and i.org_id=current_org_id()
      and p.user_id=current_user_id() and m.is_active
      and p.role in ('interviewer','shadow')
      and i.status not in ('cancelled','no_show')
      and (i.status='completed' or i.scheduled_start <= now())
  );
end;
$$;
revoke all on function can_submit_interview_feedback(uuid) from public;
grant execute on function can_submit_interview_feedback(uuid) to ats_app;

alter policy scorecard_write on scorecard with check (
  submitted_by=current_user_id()
  and can_submit_interview_feedback(interview_id)
  and exists (select 1 from interview i where i.id=scorecard.interview_id
               and i.application_id=scorecard.application_id)
);
