-- A job_team_member assigned as 'coordinator' is a scheduling/support
-- assignment, not a mandate to manage the requisition: it should grant
-- viewing (already true, can_view_job admits any team member) but not
-- publishing, editing or deleting. Only 'recruiter' and 'hiring_manager'
-- team assignments carry management rights, matching the direct
-- created_by/hiring_manager_id checks already in this function.
create or replace function can_manage_job(p_job uuid) returns boolean
language sql stable security definer set search_path = public, pg_temp as $$
 select exists (
   select 1 from job j join membership m on m.org_id = j.org_id
    where j.id = p_job and j.org_id = current_org_id()
      and m.user_id = current_user_id() and m.is_active
      and (m.role in ('owner','admin') or
        (m.role in ('recruiter','hiring_manager') and
          (j.created_by = m.user_id or j.hiring_manager_id = m.user_id or exists (
            select 1 from job_team_member t where t.job_id = j.id
             and t.user_id = m.user_id and t.role in ('recruiter','hiring_manager')
          ))))
 );
$$;
