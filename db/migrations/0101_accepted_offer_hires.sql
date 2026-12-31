-- An accepted offer is a hire.
--
-- Signing the letter accepted the offer and started the new starter's
-- checklist, but the application waited at the offer stage until someone
-- pressed "Mark as hired", so reports, the job's openings and the candidate's
-- own status all lagged behind what had happened. Now an offer accepted by
-- any route (the candidate signing, a counter-signature completing it, or the
-- team recording the answer) moves the application to the job's Hired stage,
-- as the candidate's act when they signed and as the member's otherwise.
--
-- A hire the decision rules refuse leaves the acceptance standing and the
-- team can still record the hire; the acceptance never fails for it.

create function offer_accepted_hires() returns trigger
language plpgsql security definer set search_path = public, pg_temp as $$
declare
  v_app   application;
  v_stage uuid;
  v_actor uuid := current_user_id();
begin
  if new.status <> 'accepted' or old.status = 'accepted' then
    return null;
  end if;
  select * into v_app from application where id = new.application_id;
  if v_app.status is distinct from 'active' then
    return null;
  end if;
  select s.id into v_stage from job_stage s
   where s.job_id = v_app.job_id and s.kind = 'hired'
   order by s.position limit 1;
  if v_stage is null then
    return null;
  end if;
  begin
    insert into decision (org_id, application_id, decision_type, to_stage_id, note,
                          actor_kind, actor_user_id)
    values (new.org_id, v_app.id, 'hire', v_stage, 'Hired when the offer was accepted.',
            (case when v_actor is null then 'candidate' else 'user' end)::actor_kind, v_actor);
  exception when restrict_violation or check_violation then
    raise warning 'Accepted offer % was not recorded as a hire: %', new.id, sqlerrm;
  end;
  return null;
end $$;
revoke all on function offer_accepted_hires() from public;

create trigger offer_accepted_hires after update of status on offer
  for each row execute function offer_accepted_hires();
