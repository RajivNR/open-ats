-- Compute read permissions once per statement, rather than calling nested
-- permission functions for every profile, application and history row.
-- These helpers accept no caller-supplied identity and never expose another
-- organization's IDs. Write policies and their permission helpers stay intact.
create function readable_job_ids() returns setof uuid
language plpgsql stable security definer set search_path = public, pg_temp as $$
begin
  return query select j.id
    from job j
    join membership m on m.org_id = j.org_id
   where j.org_id = current_org_id() and m.user_id = current_user_id() and m.is_active
     and (m.role in ('owner', 'admin')
          or exists (select 1 from job_team_member t
                      where t.job_id = j.id and t.user_id = m.user_id)
          or (m.role in ('recruiter', 'hiring_manager')
              and (j.created_by = m.user_id or j.hiring_manager_id = m.user_id)));
end;
$$;

create function readable_candidate_ids() returns setof uuid
language plpgsql stable security definer set search_path = public, pg_temp as $$
declare
  v_org uuid := current_org_id();
  v_user uuid := current_user_id();
  v_role membership_role;
begin
  select role into v_role from membership
   where org_id = v_org and user_id = v_user and is_active;
  if v_role is null then return; end if;
  if v_role in ('owner', 'admin') then
    return query select c.id from candidate c where c.org_id = v_org;
    return;
  end if;
  -- Without aliases, avoid merge expansion and duplicate elimination.
  if not exists (select 1 from candidate_merge where org_id = v_org) then
    return query select c.id from candidate c where c.org_id = v_org and (
      (v_role = 'recruiter' and c.created_by = v_user) or c.id in (
        select a.candidate_id from application a
         where a.org_id = v_org and a.job_id in (select readable_job_ids())));
    return;
  end if;
  return query with direct as materialized (
    select c.id from candidate c where c.org_id = v_org and (
      (v_role = 'recruiter' and c.created_by = v_user) or c.id in (
        select a.candidate_id from application a
         where a.org_id = v_org and a.job_id in (select readable_job_ids())))
  ), roots as materialized (
    select coalesce(cm.winner_id, d.id) as id from direct d
      left join candidate_merge cm on cm.loser_id = d.id and cm.org_id = current_org_id()
  )
  select id from roots
  union
  select cm.loser_id from candidate_merge cm
   where cm.org_id = current_org_id() and cm.winner_id in (select id from roots);
end;
$$;

revoke all on function readable_job_ids(), readable_candidate_ids() from public;
grant execute on function readable_job_ids(), readable_candidate_ids() to ats_app;

alter policy application_read on application
  using (job_id in (select readable_job_ids()));
alter policy candidate_read on candidate
  using (id in (select readable_candidate_ids()) or
    (created_by = current_user_id() and exists (
      select 1 from membership where org_id = current_org_id()
       and user_id = current_user_id() and is_active and role in ('owner','admin','recruiter'))));

do $$
declare t text;
begin
  for t in select tablename from pg_policies where schemaname = 'public'
             and policyname = 'profile_read' and qual = 'can_access_candidate(candidate_id)'
  loop
    execute format('alter policy profile_read on %I using
      (candidate_id in (select readable_candidate_ids()))', t);
  end loop;
end $$;

alter policy stage_history_read on application_stage_entry
  using (application_id in (select id from application));
alter policy decision_read on decision
  using (application_id in (select id from application));
alter policy interview_read on interview
  using (application_id in (select id from application));

-- Matching needs the same candidate visibility set across six child tables.
-- Keep that set inside one statement rather than rebuilding it in each RLS
-- subplan. The function returns only IDs and scores and applies the identical
-- profile read rule plus an explicit tenant condition to every source table.
create function candidate_search_matches(p_tsq text, p_like text, p_digits text)
returns table(candidate_id uuid, rank real)
language plpgsql stable security definer set search_path = public, pg_temp as $$
begin
  if p_tsq is null and p_like is null and p_digits is null then return; end if;
  return query
  with visible as materialized (select readable_candidate_ids() as id),
  scores as (
    select c.id, false as alias_match,
           1.0 + ts_rank(c.search_document, to_tsquery('simple', p_tsq)) as score
      from candidate c join visible v on v.id = c.id
     where c.org_id = current_org_id() and p_tsq is not null
       and c.search_document @@ to_tsquery('simple', p_tsq)
    union all
    select e.candidate_id, true, 3.0 from candidate_email e join visible v on v.id=e.candidate_id
     where e.org_id=current_org_id() and p_like is not null and e.email ilike p_like
    union all
    select p.candidate_id, true, 3.0 from candidate_phone p join visible v on v.id=p.candidate_id
     where p.org_id=current_org_id() and p_digits is not null
       and regexp_replace(p.phone, '[^0-9]', '', 'g') like '%' || p_digits || '%'
    union all
    select cs.candidate_id, true, 1.5 from candidate_skill cs
      join visible v on v.id=cs.candidate_id join skill s on s.id=cs.skill_id
     where cs.org_id=current_org_id() and s.org_id=current_org_id()
       and p_like is not null and s.name ilike p_like
    union all
    select w.candidate_id, true, 1.2 from candidate_work_experience w
      join visible v on v.id=w.candidate_id
     where w.org_id=current_org_id() and p_like is not null
       and (w.company ilike p_like or w.title ilike p_like)
    union all
    select e.candidate_id, true, 0.8 from candidate_education e
      join visible v on v.id=e.candidate_id
     where e.org_id=current_org_id() and p_like is not null and e.institution ilike p_like
  )
  select coalesce(cm.winner_id, s.id), max(s.score)::real
    from scores s left join candidate_merge cm
      on s.alias_match and cm.loser_id=s.id and cm.org_id=current_org_id()
   group by coalesce(cm.winner_id, s.id);
end;
$$;
revoke all on function candidate_search_matches(text,text,text) from public;
grant execute on function candidate_search_matches(text,text,text) to ats_app;
