-- 0139_open_roles_for_employees.sql
-- Employees browse the roles that are open, not only pick one from a list.
--
-- Referring has been open to every member since 0047, including people invited
-- with the 'limited' role purely for that. What they were given to choose from
-- was a title and a reference. To know whom to refer, or to pass a role on to
-- someone, they need where it is, what kind of work it is, and whether there
-- is a public post to read and share.
--
-- The same roles as before: open ones, confidential only for members who can
-- already see them. Nothing about candidates, pay or the hiring team.

drop function referable_jobs();

create function referable_jobs()
returns table (job_id uuid, title text, reference text, department text, is_remote boolean,
               employment_type text, locations text[], is_published boolean, opened_at timestamptz)
language sql stable security definer set search_path = public, pg_temp as $$
 select j.id, j.title, j.reference, d.name, j.is_remote, j.employment_type::text,
        coalesce((select array_agg(l.name order by l.name)
                    from job_location jl join location l on l.id = jl.location_id
                   where jl.job_id = j.id), '{}'),
        is_public_job(j.id),
        j.opened_at
   from job j
   left join department d on d.id = j.department_id
  where j.org_id = current_org_id() and j.status = 'open'
    and (not j.is_confidential or can_view_job(j.id))
    and is_referring_member()
    and exists (select 1 from job_stage s where s.job_id = j.id and not s.is_terminal)
  order by j.title, j.reference;
$$;
revoke all on function referable_jobs() from public;
grant execute on function referable_jobs() to ats_app;
