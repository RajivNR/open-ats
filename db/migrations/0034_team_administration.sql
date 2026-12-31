create table team_invitation (
 id uuid primary key default uuid_generate_v7(),
 org_id uuid not null references organization(id),
 email citext not null,
 role membership_role not null check(role<>'owner'),
 token_hash char(64) not null unique,
 invited_by uuid not null references app_user(id),
 expires_at timestamptz not null default now()+interval '7 days',
 accepted_at timestamptz,
 revoked_at timestamptz,
 created_at timestamptz not null default now()
);
alter table team_invitation enable row level security;
alter table team_invitation force row level security;
create policy tenant_isolation on team_invitation using(org_id=current_org_id()) with check(org_id=current_org_id());
create policy invitation_admin on team_invitation as restrictive using(is_org_admin()) with check(is_org_admin());
grant select,insert,update on team_invitation to ats_app;

create function invitation_info(p_hash text)
returns table(id uuid,org_id uuid,org_name text,email text,role text,existing_user_id uuid)
language sql stable security definer set search_path=public,pg_temp as $$
 select i.id,i.org_id,o.name,i.email::text,i.role::text,u.id from team_invitation i
 join organization o on o.id=i.org_id left join app_user u on u.email=i.email
 where i.token_hash=p_hash and i.expires_at>now() and i.accepted_at is null and i.revoked_at is null
 and exists(select 1 from membership m where m.org_id=i.org_id and m.user_id=i.invited_by
   and m.is_active and m.role in ('owner','admin'));
$$;

create function accept_invitation(p_hash text,p_existing uuid,p_name text,p_password_hash text)
returns uuid language plpgsql security definer set search_path=public,pg_temp as $$
declare i team_invitation; u app_user;
begin
 select * into i from team_invitation where token_hash=p_hash for update;
 if not found or i.accepted_at is not null or i.revoked_at is not null or i.expires_at<=now()
    or not exists(select 1 from invitation_info(p_hash)) then
   raise exception 'Invitation expired or unavailable' using errcode='restrict_violation';
 end if;
 perform pg_advisory_xact_lock(hashtextextended(lower(i.email::text),0));
 select * into u from app_user where email=i.email;
 if found then
   if p_existing is distinct from u.id or not u.is_active then
     raise exception 'Sign in as the invited account' using errcode='restrict_violation';
   end if;
 else
   if p_password_hash is null then raise exception 'A password is required'; end if;
   insert into app_user(email,full_name) values(i.email,p_name) returning * into u;
   insert into user_credential(user_id,kind,secret) values(u.id,'password',p_password_hash);
 end if;
 insert into membership(org_id,user_id,role,invited_by,joined_at)
 values(i.org_id,u.id,i.role,i.invited_by,now())
 on conflict(org_id,user_id) do update set is_active=true,
 role=case when membership.is_active then membership.role else excluded.role end;
 update team_invitation set accepted_at=now() where id=i.id;
 return u.id;
end $$;

create table password_recovery (
 id uuid primary key default uuid_generate_v7(),
 user_id uuid not null references app_user(id),
 token_hash char(64) not null unique,
 expires_at timestamptz not null default now()+interval '30 minutes',
 consumed_at timestamptz,
 created_at timestamptz not null default now()
);
alter table password_recovery enable row level security;
create policy recovery_app on password_recovery using(true) with check(true);
grant select,insert,update on password_recovery to ats_app;

create function recovery_user(p_email text) returns uuid language sql stable security definer
set search_path=public,pg_temp as $$
 select u.id from app_user u where u.email=p_email and u.is_active
 and exists(select 1 from user_credential c where c.user_id=u.id and c.kind='password');
$$;

-- Role editing cannot remove the final active owner. The organization row
-- serializes concurrent membership changes.
create function protect_last_owner() returns trigger language plpgsql security definer
set search_path=public,pg_temp as $$
begin
 perform 1 from organization where id=old.org_id for update;
 if old.role='owner' and old.is_active and
    (tg_op='DELETE' or new.role<>'owner' or not new.is_active) and
    not exists(select 1 from membership where org_id=old.org_id and id<>old.id
      and role='owner' and is_active) then
   raise exception 'The last active owner cannot be removed' using errcode='restrict_violation';
 end if;
 return coalesce(new,old);
end $$;
create trigger membership_owner_guard before update or delete on membership
 for each row execute function protect_last_owner();
create policy membership_admin_insert on membership as restrictive for insert with check(is_org_admin());
create policy membership_admin_update on membership as restrictive for update using(is_org_admin()) with check(is_org_admin());
create policy membership_admin_delete on membership as restrictive for delete using(is_org_admin());
revoke all on function invitation_info(text),accept_invitation(text,uuid,text,text),recovery_user(text),protect_last_owner() from public;
grant execute on function invitation_info(text),accept_invitation(text,uuid,text,text),recovery_user(text) to ats_app;
