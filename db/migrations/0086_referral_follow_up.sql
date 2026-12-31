-- A referral is someone a colleague vouched for, and it arrived with nobody told:
-- no email, nothing on anyone's Overview, only a row in a list a recruiter had
-- to think to open. It now leaves a follow-up on the job's responsible member,
-- the way a candidate's message does (0062), which their Overview lists and the
-- team notice emails (0072).

create function referral_follow_up()
returns trigger
language plpgsql security definer
set search_path = public, pg_temp
as $$
declare
  v_referrer text;
begin
  if new.application_id is null then
    return new;
  end if;
  select coalesce(nullif(u.full_name, ''), 'A colleague') into v_referrer
    from app_user u where u.id = new.referred_by;
  perform portal_follow_up(
    new.application_id,
    format('Review %s''s referral: %s', coalesce(v_referrer, 'A colleague'),
           coalesce(nullif(new.candidate_name, ''), 'someone they know'))
  );
  return new;
end;
$$;

revoke all on function referral_follow_up() from public;

create trigger referral_follow_up
  after insert on referral
  for each row execute function referral_follow_up();
