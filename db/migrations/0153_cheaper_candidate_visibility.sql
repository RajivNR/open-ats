-- 0153_cheaper_candidate_visibility.sql
-- Work out who may see which candidates for less, without changing the answer.
--
-- The load test of 22 November (docs/reports/2026-11-22-search-and-reports-load.md)
-- found candidate search spending a third of its time building
-- readable_candidate_ids(): every candidate the caller may see, collected into
-- a set before a single row is read. At 100,000 profiles that is 100,000 IDs
-- per search, and text search builds it twice (once in the match function,
-- once in the candidate policy).
--
-- Owners and administrators may read every candidate in their organization;
-- readable_candidate_ids() already returned all of them. The policies now ask
-- that one question first, once per statement, and only build the set for
-- everyone else, so nobody's access widens or narrows. For an administrator a
-- 100,000-profile visibility check goes from about 260 ms to about 10 ms.
--
-- Not done: a leaner readable_candidate_ids() for recruiters (a union of the
-- two grants) read candidates once per application and measured slower.

create function reads_all_candidates() returns boolean
language plpgsql stable security definer set search_path = public, pg_temp as $$
begin
  return exists (
    select 1 from membership
     where org_id = current_org_id() and user_id = current_user_id()
       and is_active and role in ('owner', 'admin')
  );
end;
$$;
revoke all on function reads_all_candidates() from public;
grant execute on function reads_all_candidates() to ats_app;

-- The rest of the rule (people a recruiter added) is unchanged from 0111.
alter policy candidate_read on candidate using (
  (select reads_all_candidates()) or
  id in (select readable_candidate_ids()) or
  (created_by = (select current_user_id()) and exists (
    select 1 from membership where org_id = (select current_org_id())
     and user_id = (select current_user_id()) and is_active
     and role in ('owner','admin','recruiter')))
);

do $$
declare t text;
begin
  for t in select tablename from pg_policies where schemaname = 'public'
             and policyname = 'profile_read'
             and qual = '(candidate_id IN ( SELECT readable_candidate_ids() AS readable_candidate_ids))'
  loop
    execute format('alter policy profile_read on %I using
      ((select reads_all_candidates()) or candidate_id in (select readable_candidate_ids()))', t);
  end loop;
  if exists (select 1 from pg_policies where schemaname = 'public'
               and qual like '%readable_candidate_ids()%'
               and qual not like '%reads_all_candidates()%') then
    raise exception 'a candidate visibility policy was not given the administrator check';
  end if;
end $$;

-- As 0112, but an owner or administrator's matches are not checked against a
-- set that holds every candidate anyway. The visible set is only built when
-- the first match needs it.
create or replace function candidate_search_matches(p_tsq text, p_like text, p_digits text)
returns table(candidate_id uuid, rank real)
language plpgsql stable security definer set search_path = public, pg_temp as $$
declare
  v_all boolean := reads_all_candidates();
begin
  if p_tsq is null and p_like is null and p_digits is null then return; end if;
  return query
  with visible as materialized (select readable_candidate_ids() as id),
  scores as (
    select c.id, false as alias_match,
           1.0 + ts_rank(c.search_document, to_tsquery('simple', p_tsq)) as score
      from candidate c
     where c.org_id = current_org_id() and p_tsq is not null
       and c.search_document @@ to_tsquery('simple', p_tsq)
    union all
    select e.candidate_id, true, 3.0 from candidate_email e
     where e.org_id=current_org_id() and p_like is not null and e.email ilike p_like
    union all
    select p.candidate_id, true, 3.0 from candidate_phone p
     where p.org_id=current_org_id() and p_digits is not null
       and regexp_replace(p.phone, '[^0-9]', '', 'g') like '%' || p_digits || '%'
    union all
    select cs.candidate_id, true, 1.5 from candidate_skill cs
      join skill s on s.id=cs.skill_id
     where cs.org_id=current_org_id() and s.org_id=current_org_id()
       and p_like is not null and s.name ilike p_like
    union all
    select w.candidate_id, true, 1.2 from candidate_work_experience w
     where w.org_id=current_org_id() and p_like is not null
       and (w.company ilike p_like or w.title ilike p_like)
    union all
    select e.candidate_id, true, 0.8 from candidate_education e
     where e.org_id=current_org_id() and p_like is not null and e.institution ilike p_like
  )
  select coalesce(cm.winner_id, s.id), max(s.score)::real
    from scores s left join candidate_merge cm
      on s.alias_match and cm.loser_id=s.id and cm.org_id=current_org_id()
   where v_all or s.id in (select v.id from visible v)
   group by coalesce(cm.winner_id, s.id);
end;
$$;
revoke all on function candidate_search_matches(text,text,text) from public;
grant execute on function candidate_search_matches(text,text,text) to ats_app;
