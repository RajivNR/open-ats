-- 0067_faster_access_checks.sql
-- The same access rules, planned once per session instead of once per row.
--
-- 0059 moved can_access_candidate to PL/pgSQL for this reason, but the helpers
-- it calls, and the ones the other row-level policies call, stayed SQL
-- functions. A SQL function marked security definer, or carrying its own
-- search_path, can be neither inlined nor planned once on PostgreSQL 16: every
-- call parses and plans its body again, about 0.3ms. Policies call these once
-- or twice for every row they filter, so with 200 candidates the Overview took
-- 1.8 seconds and Reports 9, nearly all of it planning the same few queries.
--
-- As PL/pgSQL their plans are cached for the session. Every rule is unchanged.
-- Most bodies are wrapped as they were; can_manage_job and can_view_job, which
-- run most often, are restated to look up the caller's role once and answer
-- owners and administrators first, as can_access_candidate does:
--   - owners and administrators manage and view every job in the organization;
--   - a recruiter or hiring manager manages a job they created, are the hiring
--     manager for, or are on the team of as recruiter or hiring manager;
--   - anyone on a job's team, in any team role, views it, and so does anyone
--     who can manage it;
-- each for an active member of the organization only.

create or replace function is_org_admin()
returns boolean
language plpgsql stable security definer
set search_path = public, pg_temp
as $$
begin
  return exists (
    select 1 from membership
     where org_id = current_org_id() and user_id = current_user_id()
       and is_active and role in ('owner', 'admin'));
end;
$$;

create or replace function can_manage_job(p_job uuid)
returns boolean
language plpgsql stable security definer
set search_path = public, pg_temp
as $$
declare
  v_org  uuid := current_org_id();
  v_user uuid := current_user_id();
  v_role membership_role;
begin
  select m.role into v_role
    from membership m
   where m.org_id = v_org and m.user_id = v_user and m.is_active;
  if v_role is null then
    return false;
  end if;

  if v_role in ('owner', 'admin') then
    return exists (select 1 from job j where j.id = p_job and j.org_id = v_org);
  end if;

  if v_role not in ('recruiter', 'hiring_manager') then
    return false;
  end if;

  return exists (
    select 1 from job j
     where j.id = p_job and j.org_id = v_org
       and (j.created_by = v_user or j.hiring_manager_id = v_user or exists (
         select 1 from job_team_member t
          where t.job_id = j.id and t.user_id = v_user
            and t.role in ('recruiter', 'hiring_manager'))));
end;
$$;

create or replace function can_view_job(p_job uuid)
returns boolean
language plpgsql stable security definer
set search_path = public, pg_temp
as $$
declare
  v_org  uuid := current_org_id();
  v_user uuid := current_user_id();
  v_role membership_role;
begin
  select m.role into v_role
    from membership m
   where m.org_id = v_org and m.user_id = v_user and m.is_active;
  if v_role is null then
    return false;
  end if;

  if v_role in ('owner', 'admin') then
    return exists (select 1 from job j where j.id = p_job and j.org_id = v_org);
  end if;

  -- Being on the team in any role covers the team half of can_manage_job, so
  -- what is left of it is the creator and the named hiring manager.
  return exists (
    select 1 from job j
     where j.id = p_job and j.org_id = v_org
       and (exists (select 1 from job_team_member t
                     where t.job_id = j.id and t.user_id = v_user)
            or (v_role in ('recruiter', 'hiring_manager')
                and (j.created_by = v_user or j.hiring_manager_id = v_user))));
end;
$$;

create or replace function is_public_job(p_job uuid)
returns boolean
language plpgsql stable security definer
set search_path = public, pg_temp
as $$
begin
  return exists (
    select 1 from job j
      join job_posting p on p.job_id = j.id
      join posting_channel ch on ch.id = p.channel_id
     where j.id = p_job and j.org_id = current_org_id() and j.status = 'open'
       and not j.is_confidential and p.status = 'published'
       and ch.kind = 'careers_site' and ch.is_active);
end;
$$;

create or replace function canonical_candidate(p_candidate uuid)
returns uuid
language plpgsql stable security definer
set search_path = public, pg_temp
as $$
begin
  return coalesce(
    (select winner_id from candidate_merge
      where loser_id = p_candidate and org_id = current_org_id()),
    p_candidate);
end;
$$;

create or replace function candidate_family(p_candidate uuid)
returns uuid[]
language plpgsql stable security definer
set search_path = public, pg_temp
as $$
declare
  v_root uuid := canonical_candidate(p_candidate);
begin
  return array[v_root] || array(
    select loser_id from candidate_merge
     where winner_id = v_root and org_id = current_org_id());
end;
$$;

create or replace function can_access_document(p_document uuid, p_write boolean default false)
returns boolean
language plpgsql stable security definer
set search_path = public, pg_temp
as $$
begin
  return exists (
    select 1 from document d
     where d.id = p_document and d.org_id = current_org_id()
       and (
         (d.candidate_id is not null and can_access_candidate(d.candidate_id, p_write)) or
         (d.application_id is not null and exists (
           select 1 from application a
            where a.id = d.application_id
              and case when p_write then can_manage_job(a.job_id)
                       else can_view_job(a.job_id) end)) or
         (d.candidate_id is null and d.application_id is null and current_user_id() is null)
       ));
end;
$$;

create or replace function can_manage_talent_pools()
returns boolean
language plpgsql stable security definer
set search_path = public, pg_temp
as $$
begin
  return exists (
    select 1 from membership m
     where m.org_id = current_org_id() and m.user_id = current_user_id() and m.is_active
       and m.role in ('owner', 'admin', 'recruiter'));
end;
$$;

create or replace function can_read_feedback_summary(p_application uuid, p_stage uuid)
returns boolean
language plpgsql stable security definer
set search_path = public, pg_temp
as $$
begin
  return exists (
      select 1 from application a
       where a.id = p_application and can_view_job(a.job_id)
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
             and can_view_job(a.job_id)))
    or (p_candidate is not null and can_access_candidate(p_candidate))
    or (p_document is not null and can_access_document(p_document));
end;
$$;
