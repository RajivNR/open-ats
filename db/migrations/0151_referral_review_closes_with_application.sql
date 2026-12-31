-- 0151_referral_review_closes_with_application.sql
-- "Review this referral" stops waiting once there is nothing left to review.
--
-- A referral leaves a follow-up on the job's responsible member (0086). When
-- the candidate then withdrew, or was turned down or hired some other way,
-- that follow-up stayed open on the Overview and in the team notice email,
-- asking someone to review a person who was no longer in the running. The
-- workflow walk of 7 November found exactly that.
--
-- The task now knows which referral it is about, and closes itself when the
-- application it belongs to closes. Only that kind: a withdrawal's own
-- follow-up ("Kavya withdrew ...") is raised by the closing and must stay.

alter table follow_up_task
  add column referral_id uuid references referral(id) on delete set null;

-- The same follow-up as before, written here rather than through
-- portal_follow_up() so it can carry the referral it is about.
create or replace function referral_follow_up()
returns trigger
language plpgsql security definer
set search_path = public, pg_temp
as $$
declare
  v_referrer text;
  v_app      application;
  v_member   uuid;
begin
  if new.application_id is null then
    return new;
  end if;
  select * into v_app from application where id = new.application_id;
  if not found then
    return new;
  end if;
  v_member := portal_responsible_member(v_app.job_id);
  if v_member is null then
    return new;
  end if;
  select coalesce(nullif(u.full_name, ''), 'A colleague') into v_referrer
    from app_user u where u.id = new.referred_by;
  insert into follow_up_task (org_id, application_id, assignee_id, title, due_at, referral_id)
  values (v_app.org_id, v_app.id, v_member,
          left(format('Review %s''s referral: %s', coalesce(v_referrer, 'A colleague'),
                      coalesce(nullif(new.candidate_name, ''), 'someone they know')), 200),
          now(), new.id);
  return new;
end;
$$;

-- Closed by the closing, not by a person: completed_by stays empty.
create function application_closed_settles_referral_review() returns trigger
language plpgsql security definer set search_path = public, pg_temp as $$
begin
  update follow_up_task
     set completed_at = now()
   where application_id = new.id
     and referral_id is not null
     and completed_at is null;
  return null;
end $$;
revoke all on function application_closed_settles_referral_review() from public;

create trigger application_closed_settles_referral_review
  after update of status on application
  for each row
  when (new.status not in ('active', 'on_hold') and old.status in ('active', 'on_hold'))
  execute function application_closed_settles_referral_review();

-- Follow-ups raised before this: tie them to their referral by the
-- application and the wording 0086 used, then settle the ones whose
-- application has already closed.
update follow_up_task t
   set referral_id = r.id
  from referral r
 where t.referral_id is null and t.rule_id is null
   and r.application_id = t.application_id
   and t.title like 'Review %''s referral: %';

update follow_up_task t
   set completed_at = now()
  from application a
 where a.id = t.application_id
   and t.referral_id is not null and t.completed_at is null
   and a.status not in ('active', 'on_hold');
