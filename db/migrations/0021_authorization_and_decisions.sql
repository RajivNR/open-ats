-- Explicit job permissions. SECURITY DEFINER avoids recursive RLS evaluation;
-- every lookup checks both tenant and active membership.
create function can_manage_job(p_job uuid) returns boolean
language sql stable security definer set search_path = public, pg_temp as $$
 select exists (
   select 1 from job j join membership m on m.org_id = j.org_id
    where j.id = p_job and j.org_id = current_org_id()
      and m.user_id = current_user_id() and m.is_active
      and (m.role in ('owner','admin') or
        (m.role in ('recruiter','hiring_manager') and
          (j.created_by = m.user_id or j.hiring_manager_id = m.user_id or exists (
            select 1 from job_team_member t where t.job_id = j.id
             and t.user_id = m.user_id and t.role in ('recruiter','hiring_manager','coordinator')
          ))))
 );
$$;
create function can_view_job(p_job uuid) returns boolean
language sql stable security definer set search_path = public, pg_temp as $$
 select can_manage_job(p_job) or exists (
   select 1 from job j join membership m on m.org_id = j.org_id
   join job_team_member t on t.job_id = j.id and t.user_id = m.user_id
   where j.id = p_job and j.org_id = current_org_id()
     and m.user_id = current_user_id() and m.is_active
 );
$$;
create function can_access_candidate(p_candidate uuid, p_write boolean default false)
returns boolean language sql stable security definer set search_path = public, pg_temp as $$
 select exists (
   select 1 from candidate c join membership m on m.org_id = c.org_id
    where c.id = p_candidate and c.org_id = current_org_id()
      and m.user_id = current_user_id() and m.is_active and (
        m.role in ('owner','admin') or
        (m.role = 'recruiter' and c.created_by = m.user_id) or exists (
          select 1 from application a where a.candidate_id = c.id
            and case when p_write then can_manage_job(a.job_id) else can_view_job(a.job_id) end
        )
      )
 );
$$;

create policy job_access on job as restrictive for select using (
 can_view_job(id) or (current_user_id() is null and not is_confidential and status = 'open'
   and exists (select 1 from job_posting p where p.job_id = job.id and p.status = 'published'))
);
create policy job_update_access on job as restrictive for update
 using (can_manage_job(id)) with check (can_manage_job(id));
create policy job_delete_access on job as restrictive for delete using (can_manage_job(id));
create policy application_read on application as restrictive for select using (can_view_job(job_id));
create policy application_write on application as restrictive for update
 using (can_manage_job(job_id)) with check (can_manage_job(job_id));
create policy application_insert on application as restrictive for insert with check (can_manage_job(job_id));
create policy application_delete on application as restrictive for delete using (can_manage_job(job_id));
create policy candidate_read on candidate as restrictive for select using (can_access_candidate(id));
create policy candidate_write on candidate as restrictive for update
 using (can_access_candidate(id, true)) with check (can_access_candidate(id, true));
create policy candidate_delete on candidate as restrictive for delete using (can_access_candidate(id, true));
create policy decision_read on decision as restrictive for select using (
 exists (select 1 from application a where a.id = application_id and can_view_job(a.job_id))
);
create policy decision_insert on decision as restrictive for insert with check (
 exists (select 1 from application a where a.id = application_id and can_manage_job(a.job_id))
);

-- The role is never allowed to change cached application state directly.
create function protect_application_projection() returns trigger language plpgsql as $$
begin
 if pg_trigger_depth() < 2 and
    (new.status, new.current_stage_id, new.closed_at) is distinct from
    (old.status, old.current_stage_id, old.closed_at) then
   raise exception 'Application state must be changed through a decision' using errcode = 'restrict_violation';
 end if;
 return new;
end $$;
create trigger application_projection_guard before update on application
 for each row execute function protect_application_projection();

create function validate_decision() returns trigger language plpgsql as $$
declare a application; s job_stage; r reason_code;
begin
 select * into a from application where id = new.application_id for update;
 if not found or a.org_id <> new.org_id then
   raise exception 'Decision application is outside this organization' using errcode = 'restrict_violation';
 end if;
 if new.actor_kind = 'user' and current_user_id() is not null
    and new.actor_user_id is distinct from current_user_id() then
   raise exception 'Decision actor does not match session' using errcode = 'restrict_violation';
 end if;
 -- The serialized state, rather than a stale client read, supplies the source.
 new.from_stage_id := a.current_stage_id;
 if new.to_stage_id is not null then
   select * into s from job_stage where id = new.to_stage_id;
   if not found or s.job_id <> a.job_id or s.org_id <> a.org_id then
     raise exception 'Target stage must belong to this job' using errcode = 'restrict_violation';
   end if;
   if s.kind = 'hired' and new.decision_type = 'advance' then new.decision_type := 'hire'; end if;
 end if;
 if new.decision_type in ('apply','advance') and new.to_stage_id is null then
   raise exception 'This decision needs a target stage' using errcode = 'restrict_violation';
 end if;
 if a.status in ('hired','rejected','withdrawn') and new.decision_type <> 'reopen' then
   raise exception 'Reopen a closed application before changing it' using errcode = 'restrict_violation';
 end if;
 if new.decision_type = 'reopen' and a.status not in ('hired','rejected','withdrawn') then
   raise exception 'Only a closed application can be reopened' using errcode = 'restrict_violation';
 end if;
 if new.reason_code_id is not null then
   select * into r from reason_code where id = new.reason_code_id;
   if not found or r.org_id <> a.org_id or not r.is_active then
     raise exception 'Reason code is not active in this organization' using errcode = 'restrict_violation';
   end if;
   if r.requires_note and nullif(trim(new.note), '') is null then
     raise exception 'This reason requires a note' using errcode = 'restrict_violation';
   end if;
   if (new.decision_type = 'reject' and r.category <> 'rejection') or
      (new.decision_type = 'withdraw' and r.category <> 'withdrawal') or
      (new.decision_type = 'hold' and r.category <> 'hold') or
      (new.decision_type = 'offer_decline' and r.category <> 'offer_declined') then
     raise exception 'Reason category does not match decision' using errcode = 'restrict_violation';
   end if;
 end if;
 return new;
end $$;
create trigger decision_00_validate before insert on decision
 for each row execute function validate_decision();

-- Cross-tenant references must fail even if the caller knows another UUID.
do $$ declare r record; begin
 for r in select c.relname from pg_class c join pg_namespace n on n.oid=c.relnamespace
 where n.nspname='public' and c.relkind='r'
 and exists(select 1 from pg_attribute a where a.attrelid=c.oid and a.attname='org_id')
 and exists(select 1 from pg_attribute a where a.attrelid=c.oid and a.attname='id') loop
   execute format('create unique index %I on %I (org_id,id)', r.relname || '_tenant_id', r.relname);
 end loop;
 for r in
 select child.relname as child, parent.relname as parent, a.attname as col, fk.conname
 from pg_constraint fk join pg_class child on child.oid=fk.conrelid
 join pg_class parent on parent.oid=fk.confrelid
 join pg_namespace n on n.oid=child.relnamespace
 join pg_attribute a on a.attrelid=child.oid and a.attnum=fk.conkey[1]
 join pg_attribute b on b.attrelid=parent.oid and b.attnum=fk.confkey[1]
 where fk.contype='f' and cardinality(fk.conkey)=1 and b.attname='id'
 and n.nspname='public' and child.relkind='r' and parent.relkind='r'
 and exists(select 1 from pg_attribute x where x.attrelid=child.oid and x.attname='org_id')
 and exists(select 1 from pg_attribute x where x.attrelid=parent.oid and x.attname='org_id')
 loop
  execute format('alter table %I add constraint %I foreign key (org_id,%I) references %I(org_id,id)',
   r.child, left(r.conname,55) || '_tenant', r.col, r.parent);
 end loop;
end $$;

-- Tables created after 0008 need their own policies.
alter table identity_provider enable row level security;
alter table identity_provider force row level security;
alter table sso_domain enable row level security;
alter table sso_domain force row level security;
create policy tenant_isolation on identity_provider using (org_id=current_org_id());
create policy tenant_isolation on sso_domain using (org_id=current_org_id());

revoke all on function can_manage_job(uuid), can_view_job(uuid), can_access_candidate(uuid,boolean) from public;
grant execute on function can_manage_job(uuid), can_view_job(uuid), can_access_candidate(uuid,boolean) to ats_app;
