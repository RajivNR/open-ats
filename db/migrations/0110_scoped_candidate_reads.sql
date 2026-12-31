-- A point profile or selected search page needs only a few permission IDs.
-- The optional transaction-local hint narrows work; it never supplies identity
-- or bypasses authorization. Broad reads keep the existing set-based strategy.
create or replace function readable_candidate_ids() returns setof uuid
language plpgsql stable security definer set search_path = public, pg_temp as $$
declare
  v_org uuid := current_org_id();
  v_user uuid := current_user_id();
  v_role membership_role;
  v_requested uuid[] := nullif(current_setting('ats.candidate_read_ids', true), '')::uuid[];
begin
  select role into v_role from membership
   where org_id = v_org and user_id = v_user and is_active;
  if v_role is null then return; end if;
  if v_requested is not null then
    return query
      select distinct c.id
        from unnest(v_requested) requested(id)
        cross join lateral unnest(candidate_family(requested.id)) family(id)
        join candidate c on c.id = family.id
       where c.org_id = v_org and can_access_candidate(c.id);
    return;
  end if;
  if v_role in ('owner', 'admin') then
    return query select c.id from candidate c where c.org_id = v_org;
    return;
  end if;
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
      left join candidate_merge cm on cm.loser_id = d.id and cm.org_id = v_org
  )
  select id from roots
  union
  select cm.loser_id from candidate_merge cm
   where cm.org_id = v_org and cm.winner_id in (select id from roots);
end;
$$;

revoke all on function readable_candidate_ids() from public;
grant execute on function readable_candidate_ids() to ats_app;
