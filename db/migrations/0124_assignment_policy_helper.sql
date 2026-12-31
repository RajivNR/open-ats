-- 0120's helper for who manages an application's assignments was a SQL
-- function marked security definer. Row-level policies call it for every row,
-- and such a function is planned again on each call (see 0059 and 0067).
-- PL/pgSQL keeps its plan for the session.

create or replace function can_manage_assignment_application(p_application uuid) returns boolean
language plpgsql stable security definer set search_path = public, pg_temp as $$
begin
  return exists (select 1 from application a
                  where a.id = p_application and a.org_id = current_org_id()
                    and can_manage_job(a.job_id));
end $$;
