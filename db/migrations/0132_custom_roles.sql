-- 0132_custom_roles.sql
-- Custom roles, and access scoped to departments and locations.
--
-- A custom role is a named bundle of permissions ATS already understands: a
-- base account role (recruiter, hiring manager, interviewer or limited), access
-- to equal opportunity data, and optionally a scope: a hiring-team role on
-- every job in some departments (and their sub-departments) and/or locations.
-- It never invents a permission, so every existing check keeps working.
--
-- A scope is kept as hiring-team rows marked via_scope, maintained here as
-- jobs, locations, roles and members change. That way the dozens of read and
-- write checks that already understand hiring teams apply to scoped access
-- without each one being rewritten, and the job's hiring team shows who has
-- access and why. Owners and administrators cannot hold a custom role: their
-- access is already organization-wide, and a role must never demote the last
-- owner.

create table access_role (
  id              uuid primary key default uuid_generate_v7(),
  org_id          uuid not null references organization(id) on delete cascade,
  name            text not null check (length(trim(name)) between 1 and 100),
  description     text check (description is null or length(description) <= 500),
  base_role       membership_role not null
                  check (base_role in ('recruiter', 'hiring_manager', 'interviewer', 'limited')),
  can_view_eeo    boolean not null default false,
  -- The hiring-team role a scope grants on matching jobs; null means no scope.
  scope_team_role job_team_role
                  check (scope_team_role is null
                         or scope_team_role in ('recruiter', 'coordinator', 'hiring_manager', 'observer')),
  department_ids  uuid[] not null default '{}',
  location_ids    uuid[] not null default '{}',
  created_by      uuid references app_user(id) on delete set null,
  created_at      timestamptz not null default now(),
  updated_at      timestamptz not null default now(),
  unique (org_id, name)
);
create trigger access_role_updated_at before update on access_role
  for each row execute function set_updated_at();

alter table access_role enable row level security;
alter table access_role force row level security;
create policy tenant_isolation on access_role using (org_id = current_org_id())
  with check (org_id = current_org_id());
-- Everyone may read the roles (the team page names them); administrators change them.
create policy access_role_write on access_role as restrictive for insert
  with check (is_org_admin());
create policy access_role_update on access_role as restrictive for update
  using (is_org_admin()) with check (is_org_admin());
create policy access_role_delete on access_role as restrictive for delete
  using (is_org_admin());
grant select, insert, update, delete on access_role to ats_app;

alter table membership add column access_role_id uuid references access_role(id) on delete set null;
alter table job_team_member add column via_scope boolean not null default false;

-- The jobs a role's scope covers. Departments include their sub-departments.
-- Both lists empty means every job in the organization.
create function access_role_jobs(p_role uuid) returns setof uuid
language plpgsql stable security definer set search_path = public, pg_temp as $$
declare
  r access_role;
begin
  select * into r from access_role where id = p_role;
  if not found or r.scope_team_role is null then
    return;
  end if;
  return query
    with recursive depts as (
      select d.id from department d where d.org_id = r.org_id and d.id = any(r.department_ids)
      union
      select d.id from department d join depts p on d.parent_id = p.id where d.org_id = r.org_id
    )
    select j.id from job j
     where j.org_id = r.org_id
       and (cardinality(r.department_ids) = 0 or j.department_id in (select id from depts))
       and (cardinality(r.location_ids) = 0
            or exists (select 1 from job_location jl
                        where jl.job_id = j.id and jl.location_id = any(r.location_ids)));
end $$;
revoke all on function access_role_jobs(uuid) from public;
grant execute on function access_role_jobs(uuid) to ats_app;

-- The hiring-team rows scopes call for, optionally for one member or one job.
create function access_scope_grants(p_org uuid, p_user uuid, p_job uuid)
returns table (user_id uuid, job_id uuid, role job_team_role)
language sql stable security definer set search_path = public, pg_temp as $$
  select m.user_id, g.job_id, r.scope_team_role
    from membership m
    join access_role r on r.id = m.access_role_id
    cross join lateral access_role_jobs(r.id) as g(job_id)
   where m.org_id = p_org and m.is_active and r.scope_team_role is not null
     and (p_user is null or m.user_id = p_user)
     and (p_job is null or g.job_id = p_job);
$$;
revoke all on function access_scope_grants(uuid, uuid, uuid) from public;

-- Bring scoped hiring-team rows in line, for an organization, optionally
-- narrowed to one member or one job. Idempotent.
create function access_scope_sync(p_org uuid, p_user uuid default null, p_job uuid default null)
returns void language plpgsql security definer set search_path = public, pg_temp as $$
declare
  v_prev text := current_setting('ats.org_id', true);
begin
  perform set_config('ats.org_id', p_org::text, true);
  delete from job_team_member t
   where t.org_id = p_org and t.via_scope
     and (p_user is null or t.user_id = p_user)
     and (p_job is null or t.job_id = p_job)
     and not exists (select 1 from access_scope_grants(p_org, p_user, p_job) g
                      where g.user_id = t.user_id and g.job_id = t.job_id and g.role = t.role);
  insert into job_team_member (org_id, job_id, user_id, role, via_scope)
  select p_org, g.job_id, g.user_id, g.role, true from access_scope_grants(p_org, p_user, p_job) g
  on conflict (job_id, user_id, role) do nothing;
  perform set_config('ats.org_id', coalesce(v_prev, ''), true);
end $$;
revoke all on function access_scope_sync(uuid, uuid, uuid) from public;

-- A member given a custom role takes its base role and EEO access with it.
create function membership_apply_access_role() returns trigger
language plpgsql security definer set search_path = public, pg_temp as $$
declare
  r access_role;
begin
  if new.access_role_id is null then
    return new;
  end if;
  select * into r from access_role where id = new.access_role_id and org_id = new.org_id;
  if not found then
    raise exception 'No such role in this organization' using errcode = 'foreign_key_violation';
  end if;
  if tg_op = 'UPDATE' and old.role in ('owner', 'admin') then
    raise exception 'Owners and administrators already see everything; change their account role first'
      using errcode = 'check_violation';
  end if;
  new.role := r.base_role;
  new.can_view_eeo := r.can_view_eeo;
  return new;
end $$;
create trigger membership_access_role before insert or update of access_role_id
  on membership for each row execute function membership_apply_access_role();

create function membership_scope_changed() returns trigger
language plpgsql security definer set search_path = public, pg_temp as $$
begin
  if tg_op = 'INSERT' or new.access_role_id is distinct from old.access_role_id
     or new.is_active is distinct from old.is_active then
    perform access_scope_sync(new.org_id, new.user_id);
  end if;
  return null;
end $$;
create trigger membership_scope_sync after insert or update of access_role_id, is_active
  on membership for each row execute function membership_scope_changed();

-- Editing a role re-applies it to everyone holding it.
create function access_role_changed() returns trigger
language plpgsql security definer set search_path = public, pg_temp as $$
begin
  if tg_op = 'UPDATE' then
    update membership set role = new.base_role, can_view_eeo = new.can_view_eeo
     where access_role_id = new.id
       and (role <> new.base_role or can_view_eeo <> new.can_view_eeo);
    perform access_scope_sync(new.org_id);
  end if;
  return null;
end $$;
create trigger access_role_reapply after update on access_role
  for each row execute function access_role_changed();

-- A deleted role leaves its members with its base role but no scope.
create function access_role_removed() returns trigger
language plpgsql security definer set search_path = public, pg_temp as $$
begin
  perform access_scope_sync(old.org_id);
  return null;
end $$;
create trigger access_role_deleted after delete on access_role
  for each row execute function access_role_removed();

-- New jobs, moved jobs and changed locations pick up scoped access.
create function job_scope_changed() returns trigger
language plpgsql security definer set search_path = public, pg_temp as $$
begin
  if tg_table_name = 'job' then
    if tg_op = 'INSERT' or new.department_id is distinct from old.department_id then
      perform access_scope_sync(new.org_id, null, new.id);
    end if;
  elsif tg_op = 'DELETE' then
    perform access_scope_sync(old.org_id, null, old.job_id);
  else
    perform access_scope_sync(new.org_id, null, new.job_id);
  end if;
  return null;
end $$;
create trigger job_scope_sync after insert or update of department_id on job
  for each row execute function job_scope_changed();
create trigger job_location_scope_sync after insert or delete on job_location
  for each row execute function job_scope_changed();

-- Removing someone's explicit place on a team restores any scoped one it hid.
create function team_member_removed() returns trigger
language plpgsql security definer set search_path = public, pg_temp as $$
begin
  if exists (select 1 from job j where j.id = old.job_id) then
    perform access_scope_sync(old.org_id, old.user_id, old.job_id);
  end if;
  return null;
end $$;
create trigger team_member_scope_restore after delete on job_team_member
  for each row when (not old.via_scope) execute function team_member_removed();

-- Fix: changing a member's account role failed with "infinite recursion
-- detected in policy for relation membership", because the policy keeping API
-- key identities out of team edits read app_user, whose own policy reads
-- membership. The same check through a definer helper reads app_user once.
create function is_service_user(p_user uuid) returns boolean
language plpgsql stable security definer set search_path = public, pg_temp as $$
begin
  return exists (select 1 from app_user u where u.id = p_user and u.is_service);
end $$;
revoke all on function is_service_user(uuid) from public;
grant execute on function is_service_user(uuid) to ats_app;
alter policy membership_not_service_update on membership using (not is_service_user(user_id));
