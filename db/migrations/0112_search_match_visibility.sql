-- Apply the same visibility set once after collecting tenant-scoped matches,
-- before canonicalizing aliases. This preserves child-profile permissions
-- without rebuilding a visible-ID join for every source table.
create or replace function candidate_search_matches(p_tsq text, p_like text, p_digits text)
returns table(candidate_id uuid, rank real)
language plpgsql stable security definer set search_path = public, pg_temp as $$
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
    from scores s join visible v on v.id=s.id left join candidate_merge cm
      on s.alias_match and cm.loser_id=s.id and cm.org_id=current_org_id()
   group by coalesce(cm.winner_id, s.id);
end;
$$;
revoke all on function candidate_search_matches(text,text,text) from public;
grant execute on function candidate_search_matches(text,text,text) to ats_app;
