-- Candidate application visibility is distinct from job/approval metadata.
-- No historical membership rows are deleted or reclassified. Interviewer team
-- membership alone is not a job-wide applicant grant: live panel assignments
-- supply application access. A separate observer/coordinator/recruiting role
-- explicitly grants job-wide reads. Approvers retain their approval workflows.

create function can_read_job_applications(p_job uuid) returns boolean
language plpgsql stable security definer set search_path = public, pg_temp as $$
begin
  return can_manage_job(p_job) or exists (
    select 1 from job j
    join membership m on m.org_id=j.org_id and m.user_id=current_user_id() and m.is_active
    join job_team_member t on t.job_id=j.id and t.user_id=m.user_id
    where j.id=p_job and j.org_id=current_org_id()
      and t.role in ('recruiter','hiring_manager','coordinator','observer')
  );
end;
$$;

create function can_view_application(p_application uuid) returns boolean
language plpgsql stable security definer set search_path = public, pg_temp as $$
begin
  return exists (
    select 1 from application a where a.id=p_application and a.org_id=current_org_id()
      and (can_read_job_applications(a.job_id) or exists (
        select 1 from interview i
        join interview_participant p on p.interview_id=i.id
        join membership m on m.org_id=i.org_id and m.user_id=p.user_id and m.is_active
        where i.application_id=a.id and i.org_id=current_org_id()
          and p.user_id=current_user_id() and p.role in ('interviewer','shadow')
          and i.status not in ('cancelled','no_show')
      ))
  );
end;
$$;

create function readable_application_job_ids() returns setof uuid
language plpgsql stable security definer set search_path = public, pg_temp as $$
declare
  v_org uuid := current_org_id();
  v_user uuid := current_user_id();
  v_role membership_role;
begin
  select role into v_role from membership
    where org_id=v_org and user_id=v_user and is_active;
  if v_role is null then return; end if;
  return query select j.id from job j where j.org_id=v_org and (
    v_role in ('owner','admin')
    or (v_role in ('recruiter','hiring_manager')
      and (j.created_by=v_user or j.hiring_manager_id=v_user))
    or exists (select 1 from job_team_member t where t.job_id=j.id
      and t.user_id=v_user and t.role in ('recruiter','hiring_manager','coordinator','observer'))
  );
end;
$$;

create function readable_application_ids() returns setof uuid
language plpgsql stable security definer set search_path = public, pg_temp as $$
declare
  v_org uuid := current_org_id();
  v_user uuid := current_user_id();
  v_role membership_role;
begin
  select role into v_role from membership
    where org_id=v_org and user_id=v_user and is_active;
  if v_role is null then return; end if;
  if v_role in ('owner','admin') then
    return query select a.id from application a where a.org_id=v_org;
    return;
  end if;
  return query
    select a.id from application a where a.org_id=v_org and a.job_id in (
      select j.id from job j where j.org_id=v_org and (
        (v_role in ('recruiter','hiring_manager')
          and (j.created_by=v_user or j.hiring_manager_id=v_user))
        or exists (select 1 from job_team_member t where t.job_id=j.id
          and t.user_id=v_user
          and t.role in ('recruiter','hiring_manager','coordinator','observer'))
      )
    )
    union
    select i.application_id from interview i
      join interview_participant p on p.interview_id=i.id
      where i.org_id=v_org and p.user_id=v_user and p.role in ('interviewer','shadow')
        and i.status not in ('cancelled','no_show');
end;
$$;

revoke all on function can_read_job_applications(uuid), can_view_application(uuid),
  readable_application_ids(), readable_application_job_ids() from public;
grant execute on function can_read_job_applications(uuid), can_view_application(uuid),
  readable_application_ids(), readable_application_job_ids() to ats_app;

alter policy application_read on application
  using (job_id in (select readable_application_job_ids())
         or id in (select readable_application_ids()));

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
       and case when p_write then can_manage_job(a.job_id) else can_view_application(a.id) end
  );
end;
$$;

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
         where a.org_id = v_org and a.id in (select readable_application_ids())));
    return;
  end if;
  return query with direct as materialized (
    select c.id from candidate c where c.org_id = v_org and (
      (v_role = 'recruiter' and c.created_by = v_user) or c.id in (
        select a.candidate_id from application a
         where a.org_id = v_org and a.id in (select readable_application_ids())))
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

create or replace function can_access_document(p_document uuid, p_write boolean default false)
returns boolean language plpgsql stable security definer set search_path=public,pg_temp as $$
begin
  return exists (select 1 from document d
    where d.id=p_document and d.org_id=current_org_id() and case
      when d.application_id is not null then exists (
        select 1 from application a where a.id=d.application_id and a.org_id=current_org_id()
          and case when p_write then can_manage_job(a.job_id)
                   else can_view_application(a.id) end)
      when d.candidate_id is not null then can_access_candidate(d.candidate_id,p_write)
      else current_user_id() is null end
  );
end;
$$;

-- Check the row fields directly: INSERT ... RETURNING evaluates this policy
-- before a STABLE helper can look the newly inserted document up by ID.
alter policy document_read on document using (case
  when application_id is not null then can_view_application(application_id)
  when candidate_id is not null then can_access_candidate(candidate_id)
  else current_user_id() is null end);

create or replace function can_read_feedback_summary(p_application uuid, p_stage uuid)
returns boolean
language plpgsql stable security definer
set search_path = public, pg_temp
as $$
begin
  return exists (
      select 1 from application a
       where a.id = p_application and can_view_application(a.id)
    )
    and not exists (
      select 1 from interview i
        join interview_participant p on p.interview_id = i.id
       where i.application_id = p_application
         and (p_stage is null or i.job_stage_id = p_stage)
         and p.user_id = current_user_id()
         and p.role in ('interviewer', 'shadow')
         and i.status not in ('cancelled', 'no_show')
         and not exists (
           select 1 from scorecard s
            where s.interview_id = i.id
              and s.submitted_by = current_user_id()
              and s.submitted_at is not null
         )
    );
end;
$$;

create or replace function can_view_model_run(p_application uuid, p_candidate uuid, p_document uuid)
returns boolean
language plpgsql stable security definer
set search_path = public, pg_temp
as $$
begin
  return is_org_admin()
    or (p_application is not null and exists (
          select 1 from application a
           where a.id = p_application and a.org_id = current_org_id()
             and can_view_application(a.id)))
    or (p_application is null and p_document is null and p_candidate is not null
         and can_access_candidate(p_candidate))
    or (p_application is null and p_document is not null and can_access_document(p_document));
end;
$$;
