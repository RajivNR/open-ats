-- A referrer saw how their referral was going only by opening Referrals. Now
-- they are emailed when it moves: when the hiring team starts on it, and how it
-- ends. Each step is told once, in the same broad terms as my_referrals (0047):
-- never the stage, the feedback or the reason.

create table referral_update (
  referral_id uuid not null references referral(id) on delete cascade,
  status      text not null check (status in ('in_process', 'hired', 'not_progressing')),
  org_id      uuid not null references organization(id) on delete cascade,
  sent_at     timestamptz not null default now(),
  primary key (referral_id, status)
);
alter table referral_update enable row level security;
alter table referral_update force row level security;
create policy tenant_isolation on referral_update
  using (org_id = current_org_id()) with check (org_id = current_org_id());

-- What has happened so far is not news: only changes from now on are emailed.
insert into referral_update (referral_id, status, org_id)
select r.id,
       case when a.status = 'hired' then 'hired'
            when a.status in ('rejected', 'withdrawn') then 'not_progressing'
            else 'in_process' end,
       r.org_id
  from referral r
  join application a on a.id = r.application_id
 where a.status in ('hired', 'rejected', 'withdrawn')
    or exists (select 1 from decision d
                where d.application_id = a.id and d.decision_type <> 'apply');

-- Referrals whose progress has moved since the referrer was last told. The
-- step is recorded even for someone who switched email notifications off, so
-- switching them on later does not send old news. Erased candidates and
-- former members are left alone.
create function referral_updates(p_base text, p_limit integer) returns integer
language plpgsql security definer set search_path = public, pg_temp as $$
declare
  r record;
  n integer := 0;
  v_subject text;
  v_body text;
begin
  if coalesce(p_base, '') = '' then return 0; end if;
  for r in
    select * from (
      select f.id as referral_id, f.org_id, o.name as org_name, j.title as job_title,
             u.email::text as email, u.email_notifications,
             coalesce(nullif(split_part(btrim(u.full_name), ' ', 1), ''), 'there') as first_name,
             coalesce(f.candidate_name, nullif(trim(concat_ws(' ', c.first_name, c.last_name)), ''),
                      'the person you referred') as person,
             case
               when a.status = 'hired' then 'hired'
               when a.status in ('rejected', 'withdrawn') then 'not_progressing'
               when exists (select 1 from decision d
                             where d.application_id = a.id and d.decision_type <> 'apply')
                 then 'in_process'
             end as progress
        from referral f
        join application a on a.id = f.application_id
        join job j on j.id = f.job_id
        join organization o on o.id = f.org_id
        join candidate c on c.id = f.candidate_id
        join app_user u on u.id = f.referred_by
       where c.redacted_at is null and u.is_active and not u.is_service
         and exists (select 1 from membership m
                      where m.user_id = u.id and m.org_id = f.org_id and m.is_active)
    ) due
     where due.progress is not null
       and not exists (select 1 from referral_update x
                        where x.referral_id = due.referral_id and x.status = due.progress)
     limit p_limit
  loop
    insert into referral_update (referral_id, status, org_id)
    values (r.referral_id, r.progress, r.org_id)
    on conflict do nothing;
    continue when not found or not r.email_notifications;
    v_subject := case r.progress
      when 'in_process' then 'Your referral: ' || r.person || ' is being considered for ' || r.job_title
      when 'hired' then 'Your referral: ' || r.person || ' was hired as ' || r.job_title
      else 'Your referral: ' || r.person || ' is not going ahead for ' || r.job_title end;
    v_body := 'Hello ' || r.first_name || ',' || E'\n\n'
      || case r.progress
           when 'in_process' then 'The hiring team at ' || r.org_name || ' has started on your referral of '
             || r.person || ' for ' || r.job_title || '.'
           when 'hired' then r.person || ', whom you referred, has been hired as ' || r.job_title
             || ' at ' || r.org_name || '. Thank you for the introduction.'
           else r.person || ', whom you referred for ' || r.job_title
             || ', is not going ahead this time. Thank you for putting them forward. '
             || 'The reasons stay with the hiring team, as they would for anyone.' end
      || E'\n\nAll your referrals: ' || p_base || '/referrals';
    insert into system_email (org_id, purpose, to_address, subject, body_text, send_before)
    values (r.org_id, 'referral_update', r.email, left(v_subject, 300), v_body, now() + interval '2 days');
    n := n + 1;
  end loop;
  return n;
end $$;
revoke all on function referral_updates(text, integer) from public;
grant execute on function referral_updates(text, integer) to ats_app;
