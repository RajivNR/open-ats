-- 0052_requisition_approvals.sql
-- Approving a requisition before it opens.
--
-- Administrators decide whether jobs need approval and set a default, ordered
-- chain of approvers. Whoever submits a draft job can adjust the chain for that
-- job. Approvers decide one at a time, in order. The last approval opens the
-- job; any rejection sends it back to draft with the reason. Every round keeps
-- what was put in front of the approvers, so a later edit cannot rewrite what
-- they agreed to.
--
-- The rules are enforced by a trigger on job rather than in the API, so no path
-- opens an unapproved job, and nothing an approver is looking at changes under
-- them. requisition_approval (migration 0002) held steps no code ever wrote;
-- it now belongs to a round.

-- ---------------------------------------------------------------------------
-- The organization's rule
-- ---------------------------------------------------------------------------

create table requisition_approval_policy (
  org_id            uuid primary key references organization(id) on delete cascade,
  require_approval  boolean not null default false,
  -- The chain a submission starts from, in order.
  default_approvers uuid[] not null default '{}',
  updated_by        uuid references app_user(id) on delete set null,
  updated_at        timestamptz not null default now(),
  constraint requisition_policy_chain check (cardinality(default_approvers) <= 10)
);

alter table requisition_approval_policy enable row level security;
alter table requisition_approval_policy force row level security;
create policy tenant_isolation on requisition_approval_policy
  using (org_id = current_org_id()) with check (org_id = current_org_id());
-- Every member reads it, because submitting a job starts from the default chain.
grant select on requisition_approval_policy to ats_app;

-- ---------------------------------------------------------------------------
-- Rounds and their steps
-- ---------------------------------------------------------------------------

create type requisition_round_outcome as enum ('pending', 'approved', 'rejected', 'withdrawn');

create table requisition_approval_round (
  id           uuid primary key default uuid_generate_v7(),
  org_id       uuid not null references organization(id) on delete cascade,
  job_id       uuid not null references job(id) on delete cascade,
  round        integer not null,
  submitted_by uuid references app_user(id) on delete set null,
  submitted_at timestamptz not null default now(),
  note         text check (note is null or length(note) <= 2000),
  -- The terms the approvers were asked to agree to.
  snapshot     jsonb not null,
  outcome      requisition_round_outcome not null default 'pending',
  decided_at   timestamptz,
  unique (job_id, round),
  constraint requisition_round_decided check ((outcome = 'pending') = (decided_at is null))
);
-- One round in progress per job.
create unique index requisition_round_one_pending
  on requisition_approval_round (job_id) where outcome = 'pending';

alter table requisition_approval_round enable row level security;
alter table requisition_approval_round force row level security;
create policy tenant_isolation on requisition_approval_round
  using (org_id = current_org_id()) with check (org_id = current_org_id());
create policy requisition_round_read on requisition_approval_round as restrictive for select
  using (can_view_job(job_id));
grant select on requisition_approval_round to ats_app;

alter table requisition_approval
  add column round_id uuid not null references requisition_approval_round(id) on delete cascade;
alter table requisition_approval drop constraint requisition_approval_job_id_position_key;
alter table requisition_approval add constraint requisition_approval_step unique (round_id, position);
alter table requisition_approval add constraint requisition_approval_note
  check (note is null or length(note) <= 2000);

create policy requisition_approval_read on requisition_approval as restrictive for select
  using (can_view_job(job_id));
-- Steps change only through the functions below.
revoke insert, update, delete on requisition_approval from ats_app;

-- ---------------------------------------------------------------------------
-- What the job itself may do
-- ---------------------------------------------------------------------------

create function job_approval_rules() returns trigger
language plpgsql security definer set search_path = public, pg_temp as $$
begin
  -- Opening a new or draft job needs an approved round when the organization
  -- requires approval. A job already opened once can come back from hold.
  if new.status = 'open'
     and (tg_op = 'INSERT' or old.status in ('draft', 'pending_approval'))
     and exists (select 1 from requisition_approval_policy p
                  where p.org_id = new.org_id and p.require_approval)
     and not exists (select 1 from requisition_approval_round r
                      where r.job_id = new.id and r.outcome = 'approved') then
    raise exception 'This job needs approval before it opens. Submit it for approval'
      using errcode = 'restrict_violation';
  end if;

  if new.status = 'pending_approval'
     and (tg_op = 'INSERT' or old.status <> 'pending_approval')
     and not exists (select 1 from requisition_approval_round r
                      where r.job_id = new.id and r.outcome = 'pending') then
    raise exception 'Submit the job for approval rather than setting its status'
      using errcode = 'restrict_violation';
  end if;

  if tg_op = 'UPDATE' and exists (select 1 from requisition_approval_round r
                                   where r.job_id = new.id and r.outcome = 'pending') then
    if new.status <> 'pending_approval' then
      raise exception 'Withdraw the approval request before changing this job''s status'
        using errcode = 'restrict_violation';
    end if;
    if (new.title, new.openings, new.employment_type, new.department_id, new.is_confidential,
        new.salary_min, new.salary_max, new.salary_currency, new.salary_interval)
       is distinct from
       (old.title, old.openings, old.employment_type, old.department_id, old.is_confidential,
        old.salary_min, old.salary_max, old.salary_currency, old.salary_interval) then
      raise exception 'Withdraw the approval request before changing what approvers are reviewing'
        using errcode = 'restrict_violation';
    end if;
  end if;
  return new;
end $$;

create trigger job_approval_rules before insert or update of status, title, openings,
  employment_type, department_id, is_confidential, salary_min, salary_max, salary_currency,
  salary_interval on job for each row execute function job_approval_rules();

-- ---------------------------------------------------------------------------
-- Changes, each recorded in the audit log
-- ---------------------------------------------------------------------------

create function requisition_actor() returns table (user_id uuid, org_id uuid)
language plpgsql stable security definer set search_path = public, pg_temp as $$
begin
  if current_user_id() is null or current_org_id() is null then
    raise exception 'Sign in first' using errcode = 'insufficient_privilege';
  end if;
  return query select current_user_id(), current_org_id();
end $$;
revoke all on function requisition_actor() from public;

-- Approvers must be distinct, active people in the organization.
create function requisition_check_approvers(p_org uuid, p_approvers uuid[]) returns void
language plpgsql stable security definer set search_path = public, pg_temp as $$
begin
  if cardinality(coalesce(p_approvers, '{}')) > 10 then
    raise exception 'A chain can have at most ten approvers' using errcode = 'check_violation';
  end if;
  if (select count(distinct a) from unnest(p_approvers) a) <> cardinality(p_approvers) then
    raise exception 'Each approver can appear once' using errcode = 'check_violation';
  end if;
  if exists (select 1 from unnest(p_approvers) a
              where not exists (select 1 from membership m join app_user u on u.id = m.user_id
                                 where m.org_id = p_org and m.user_id = a and m.is_active
                                   and u.is_active and not u.is_service)) then
    raise exception 'Every approver must be an active member of the organization'
      using errcode = 'check_violation';
  end if;
end $$;
revoke all on function requisition_check_approvers(uuid, uuid[]) from public;

create function set_requisition_approval_policy(p_require boolean, p_approvers uuid[])
returns void language plpgsql security definer set search_path = public, pg_temp as $$
declare a record;
begin
  select * into a from requisition_actor();
  if not is_org_admin() then
    raise exception 'Only owners and administrators change approval rules'
      using errcode = 'insufficient_privilege';
  end if;
  p_approvers := coalesce(p_approvers, '{}');
  perform requisition_check_approvers(a.org_id, p_approvers);
  if p_require and cardinality(p_approvers) = 0 then
    raise exception 'Name at least one default approver to require approval'
      using errcode = 'check_violation';
  end if;
  insert into requisition_approval_policy (org_id, require_approval, default_approvers, updated_by)
  values (a.org_id, p_require, p_approvers, a.user_id)
  on conflict (org_id) do update
    set require_approval = excluded.require_approval,
        default_approvers = excluded.default_approvers,
        updated_by = excluded.updated_by, updated_at = now();
  insert into audit_log (org_id, actor_kind, actor_user_id, action, entity_type, entity_id, after)
  values (a.org_id, 'user', a.user_id, 'requisition_policy_changed', 'organization', a.org_id,
          jsonb_build_object('require_approval', p_require, 'default_approvers', p_approvers));
end $$;

create function submit_requisition_for_approval(p_job uuid, p_approvers uuid[], p_note text)
returns uuid language plpgsql security definer set search_path = public, pg_temp as $$
declare
  a        record;
  v_job    job;
  v_round  uuid;
  v_number integer;
begin
  select * into a from requisition_actor();
  select * into v_job from job where id = p_job and org_id = a.org_id for update;
  if not found then
    raise exception 'No such requisition' using errcode = 'no_data_found';
  end if;
  if not can_manage_job(p_job) then
    raise exception 'You cannot manage this requisition' using errcode = 'insufficient_privilege';
  end if;
  if v_job.status <> 'draft' then
    raise exception 'Only a draft job can be submitted for approval'
      using errcode = 'restrict_violation';
  end if;
  p_approvers := coalesce(p_approvers, '{}');
  if cardinality(p_approvers) = 0 then
    raise exception 'Choose at least one approver' using errcode = 'check_violation';
  end if;
  if a.user_id = any(p_approvers) then
    raise exception 'Someone else must approve a job you submit' using errcode = 'check_violation';
  end if;
  perform requisition_check_approvers(a.org_id, p_approvers);

  select coalesce(max(round), 0) + 1 into v_number from requisition_approval_round where job_id = p_job;
  insert into requisition_approval_round (org_id, job_id, round, submitted_by, note, snapshot)
  values (a.org_id, p_job, v_number, a.user_id, nullif(trim(p_note), ''),
          jsonb_build_object(
            'title', v_job.title, 'reference', v_job.reference, 'openings', v_job.openings,
            'employment_type', v_job.employment_type,
            'department', (select name from department where id = v_job.department_id),
            'is_confidential', v_job.is_confidential, 'is_remote', v_job.is_remote,
            'salary_min', v_job.salary_min, 'salary_max', v_job.salary_max,
            'salary_currency', v_job.salary_currency, 'salary_interval', v_job.salary_interval))
  returning id into v_round;

  insert into requisition_approval (org_id, job_id, round_id, position, approver_id)
  select a.org_id, p_job, v_round, ord - 1, approver
    from unnest(p_approvers) with ordinality as t(approver, ord);
  -- Seeing the job is part of being asked to approve it.
  insert into job_team_member (org_id, job_id, user_id, role)
  select a.org_id, p_job, approver, 'approver' from unnest(p_approvers) approver
  on conflict (job_id, user_id, role) do nothing;

  update job set status = 'pending_approval' where id = p_job;
  insert into audit_log (org_id, actor_kind, actor_user_id, action, entity_type, entity_id, after)
  values (a.org_id, 'user', a.user_id, 'requisition_submitted', 'job', p_job,
          jsonb_build_object('round', v_number, 'approvers', p_approvers));
  return v_round;
end $$;

create function decide_requisition(p_job uuid, p_approve boolean, p_note text)
returns text language plpgsql security definer set search_path = public, pg_temp as $$
declare
  a       record;
  v_round requisition_approval_round;
  v_step  requisition_approval;
  v_note  text := nullif(trim(p_note), '');
begin
  select * into a from requisition_actor();
  perform 1 from job where id = p_job and org_id = a.org_id for update;
  select * into v_round from requisition_approval_round
   where job_id = p_job and org_id = a.org_id and outcome = 'pending' for update;
  if not found then
    raise exception 'Nothing on this job is awaiting approval' using errcode = 'no_data_found';
  end if;
  select * into v_step from requisition_approval
   where round_id = v_round.id and status = 'pending' order by position limit 1 for update;
  if v_step.approver_id <> a.user_id then
    raise exception 'This job is waiting for another approver'
      using errcode = 'insufficient_privilege';
  end if;
  if not p_approve and v_note is null then
    raise exception 'Say why you are sending it back' using errcode = 'check_violation';
  end if;

  update requisition_approval
     set status = case when p_approve then 'approved' else 'rejected' end::approval_status,
         decided_at = now(), note = v_note
   where id = v_step.id;

  if not p_approve then
    update requisition_approval set status = 'skipped', decided_at = now()
     where round_id = v_round.id and status = 'pending';
    update requisition_approval_round set outcome = 'rejected', decided_at = now()
     where id = v_round.id;
    update job set status = 'draft' where id = p_job;
    insert into audit_log (org_id, actor_kind, actor_user_id, action, entity_type, entity_id, after)
    values (a.org_id, 'user', a.user_id, 'requisition_rejected', 'job', p_job,
            jsonb_build_object('round', v_round.round, 'note', v_note));
    return 'draft';
  end if;

  if exists (select 1 from requisition_approval where round_id = v_round.id and status = 'pending') then
    insert into audit_log (org_id, actor_kind, actor_user_id, action, entity_type, entity_id, after)
    values (a.org_id, 'user', a.user_id, 'requisition_step_approved', 'job', p_job,
            jsonb_build_object('round', v_round.round, 'position', v_step.position));
    return 'pending_approval';
  end if;

  update requisition_approval_round set outcome = 'approved', decided_at = now()
   where id = v_round.id;
  update job set status = 'open', opened_at = coalesce(opened_at, now()), closed_at = null
   where id = p_job;
  insert into audit_log (org_id, actor_kind, actor_user_id, action, entity_type, entity_id, after)
  values (a.org_id, 'user', a.user_id, 'requisition_approved', 'job', p_job,
          jsonb_build_object('round', v_round.round));
  return 'open';
end $$;

create function withdraw_requisition_approval(p_job uuid, p_note text)
returns void language plpgsql security definer set search_path = public, pg_temp as $$
declare a record; v_round requisition_approval_round;
begin
  select * into a from requisition_actor();
  perform 1 from job where id = p_job and org_id = a.org_id for update;
  if not can_manage_job(p_job) then
    raise exception 'You cannot manage this requisition' using errcode = 'insufficient_privilege';
  end if;
  select * into v_round from requisition_approval_round
   where job_id = p_job and org_id = a.org_id and outcome = 'pending' for update;
  if not found then
    raise exception 'Nothing on this job is awaiting approval' using errcode = 'no_data_found';
  end if;
  update requisition_approval set status = 'skipped', decided_at = now()
   where round_id = v_round.id and status = 'pending';
  update requisition_approval_round set outcome = 'withdrawn', decided_at = now()
   where id = v_round.id;
  update job set status = 'draft' where id = p_job;
  insert into audit_log (org_id, actor_kind, actor_user_id, action, entity_type, entity_id, after)
  values (a.org_id, 'user', a.user_id, 'requisition_withdrawn', 'job', p_job,
          jsonb_build_object('round', v_round.round, 'note', nullif(trim(p_note), '')));
end $$;

-- Jobs waiting on the caller, oldest first. An approver sees these even
-- before they have another reason to open the job.
create function my_requisition_approvals()
returns table (job_id uuid, reference text, title text, round integer, submitted_by_name text,
               submitted_at timestamptz, step_position integer, steps integer)
language sql stable security definer set search_path = public, pg_temp as $$
  select j.id, j.reference, j.title, r.round, u.full_name, r.submitted_at, s.position,
         (select count(*)::int from requisition_approval x where x.round_id = r.id)
    from requisition_approval s
    join requisition_approval_round r on r.id = s.round_id and r.outcome = 'pending'
    join job j on j.id = r.job_id
    left join app_user u on u.id = r.submitted_by
   where s.org_id = current_org_id() and s.approver_id = current_user_id() and s.status = 'pending'
     and s.position = (select min(position) from requisition_approval x
                        where x.round_id = r.id and x.status = 'pending')
   order by r.submitted_at;
$$;

revoke all on function job_approval_rules() from public;
revoke all on function set_requisition_approval_policy(boolean, uuid[]) from public;
revoke all on function submit_requisition_for_approval(uuid, uuid[], text) from public;
revoke all on function decide_requisition(uuid, boolean, text) from public;
revoke all on function withdraw_requisition_approval(uuid, text) from public;
revoke all on function my_requisition_approvals() from public;
grant execute on function set_requisition_approval_policy(boolean, uuid[]) to ats_app;
grant execute on function submit_requisition_for_approval(uuid, uuid[], text) to ats_app;
grant execute on function decide_requisition(uuid, boolean, text) to ats_app;
grant execute on function withdraw_requisition_approval(uuid, text) to ats_app;
grant execute on function my_requisition_approvals() to ats_app;
