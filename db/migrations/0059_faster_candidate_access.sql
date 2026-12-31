-- 0059_faster_candidate_access.sql
-- The same candidate access rule, about fifteen times faster for anyone who is
-- not an owner or administrator.
--
-- can_access_candidate runs once per candidate row in every row-level policy
-- that asks it (candidates, their emails, skills, history). As a SQL function
-- marked security definer it can be neither inlined nor planned once, so each
-- call re-planned its nested queries: about 12ms a row. An interviewer's
-- candidate search over 49 people took 2.5 seconds, and the Overview waited
-- for it.
--
-- As PL/pgSQL its plans are cached for the session, and it now answers the
-- cheap questions first: who the caller is, once, then owners and admins
-- straight away. The rule itself is unchanged:
--   - owners and administrators see every candidate in the organization;
--   - a recruiter sees the candidates they added;
--   - anyone sees a candidate with an application on a job they can view
--     (or manage, when writing);
-- each applied across a merged candidate's whole family.

create or replace function can_access_candidate(p_candidate uuid, p_write boolean default false)
returns boolean
language plpgsql stable security definer
set search_path = public, pg_temp
as $$
declare
  v_org    uuid := current_org_id();
  v_user   uuid := current_user_id();
  v_role   membership_role;
  v_family uuid[];
begin
  select m.role into v_role
    from membership m
   where m.org_id = v_org and m.user_id = v_user and m.is_active;
  if v_role is null then
    return false;
  end if;

  v_family := candidate_family(p_candidate);

  if v_role in ('owner', 'admin') then
    return exists (select 1 from candidate c where c.id = any(v_family) and c.org_id = v_org);
  end if;

  if v_role = 'recruiter' and exists (
    select 1 from candidate c
     where c.id = any(v_family) and c.org_id = v_org and c.created_by = v_user
  ) then
    return true;
  end if;

  return exists (
    select 1 from application a
     where a.candidate_id = any(v_family) and a.org_id = v_org
       and case when p_write then can_manage_job(a.job_id) else can_view_job(a.job_id) end
  );
end;
$$;
