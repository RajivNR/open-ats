-- SCIM 2.0 user provisioning, for identity providers such as Okta, Microsoft
-- Entra ID and Google: they add people to the team, keep their names and
-- emails current, and switch them off when they leave.
--
-- An owner or administrator makes a SCIM token under Integrations; only its
-- hash is stored, as for API keys (0044). The identity provider sends it with
-- every request. The SCIM endpoints act through the functions below, which
-- take the organization from the token, never from the request.
--
-- A person the provider adds joins with the role chosen for SCIM, and signs in
-- through single sign-on. Removing someone in the provider deactivates them
-- here rather than deleting them, so the hiring record keeps who did what; the
-- owner guard (0034) still refuses to deactivate the last active owner.

create table scim_token (
  id           uuid primary key default uuid_generate_v7(),
  org_id       uuid not null references organization(id) on delete cascade,
  token_hash   text not null unique,
  prefix       text not null,
  default_role membership_role not null default 'interviewer'
               check (default_role <> 'owner'),
  created_by   uuid references app_user(id) on delete set null,
  created_at   timestamptz not null default now(),
  last_used_at timestamptz,
  revoked_at   timestamptz
);
-- One live token per organization: making a new one revokes the old.
create unique index scim_token_one_live on scim_token (org_id) where revoked_at is null;

-- Which provider record each person came from, for its externalId.
create table scim_identity (
  org_id      uuid not null references organization(id) on delete cascade,
  user_id     uuid not null references app_user(id) on delete cascade,
  external_id text check (external_id is null or length(external_id) <= 300),
  created_at  timestamptz not null default now(),
  primary key (org_id, user_id),
  unique (org_id, external_id)
);

alter table scim_token enable row level security;
alter table scim_token force row level security;
create policy tenant_isolation on scim_token
  using (org_id = current_org_id()) with check (org_id = current_org_id());
create policy scim_admin on scim_token as restrictive
  using (is_org_admin()) with check (is_org_admin());
grant select, insert, update on scim_token to ats_app;

alter table scim_identity enable row level security;
alter table scim_identity force row level security;
create policy tenant_isolation on scim_identity
  using (org_id = current_org_id()) with check (org_id = current_org_id());
grant select on scim_identity to ats_app;

-- The organization a token belongs to, and the role new people get.
create function scim_auth(p_token_hash text)
returns table (org_id uuid, default_role text)
language plpgsql security definer set search_path = public, pg_temp as $$
begin
  return query
    update scim_token t set last_used_at = now()
     where t.token_hash = p_token_hash and t.revoked_at is null
    returning t.org_id, t.default_role::text;
end $$;

-- People in the organization, as SCIM lists them. Service identities behind
-- API keys are never shown.
create function scim_users(p_org uuid, p_user uuid, p_email text, p_external_id text,
                           p_offset integer, p_limit integer)
returns table (user_id uuid, email text, full_name text, active boolean, external_id text,
               created_at timestamptz, updated_at timestamptz, total bigint)
language sql stable security definer set search_path = public, pg_temp as $$
  select u.id, u.email::text, u.full_name, m.is_active, s.external_id,
         m.created_at, greatest(m.updated_at, u.updated_at), count(*) over ()
    from membership m
    join app_user u on u.id = m.user_id and not u.is_service
    left join scim_identity s on s.org_id = m.org_id and s.user_id = m.user_id
   where m.org_id = p_org
     and (p_user is null or u.id = p_user)
     and (p_email is null or u.email = p_email::citext)
     and (p_external_id is null or s.external_id = p_external_id)
   order by m.created_at, u.id
  offset greatest(p_offset, 0) limit least(greatest(p_limit, 0), 200);
$$;

-- Add someone. An existing account elsewhere is joined to this organization;
-- someone already in it is refused, as SCIM expects (uniqueness).
create function scim_create_user(p_org uuid, p_email text, p_full_name text, p_active boolean,
                                 p_external_id text, p_role text)
returns uuid language plpgsql security definer set search_path = public, pg_temp as $$
declare v_user uuid;
begin
  if p_role = 'owner' then
    raise exception 'SCIM cannot make owners' using errcode = 'check_violation';
  end if;
  select id into v_user from app_user where email = p_email::citext;
  if v_user is null then
    insert into app_user (email, full_name) values (p_email, p_full_name) returning id into v_user;
  elsif exists (select 1 from app_user where id = v_user and is_service) then
    raise exception 'That address belongs to an API key' using errcode = 'unique_violation';
  end if;
  if exists (select 1 from membership where org_id = p_org and user_id = v_user) then
    raise exception 'Already a member' using errcode = 'unique_violation';
  end if;
  insert into membership (org_id, user_id, role, is_active, joined_at)
  values (p_org, v_user, p_role::membership_role, p_active, case when p_active then now() end);
  insert into scim_identity (org_id, user_id, external_id) values (p_org, v_user, p_external_id)
  on conflict (org_id, user_id) do update set external_id = excluded.external_id;
  return v_user;
end $$;

-- Change someone. A null leaves that part alone. A name or email is changed
-- only for someone who belongs to this organization alone, since the account
-- is theirs everywhere; for anyone else they are left as they are.
create function scim_update_user(p_org uuid, p_user uuid, p_email text, p_full_name text,
                                 p_active boolean, p_external_id text)
returns boolean language plpgsql security definer set search_path = public, pg_temp as $$
declare v_only_here boolean;
begin
  if not exists (
       select 1 from membership m join app_user u on u.id = m.user_id and not u.is_service
        where m.org_id = p_org and m.user_id = p_user) then
    return false;
  end if;
  select not exists (select 1 from membership where user_id = p_user and org_id <> p_org)
    into v_only_here;
  if v_only_here then
    update app_user set full_name = coalesce(p_full_name, full_name),
                        email = coalesce(p_email::citext, email)
     where id = p_user;
  end if;
  if p_active is not null then
    update membership set is_active = p_active,
                          joined_at = coalesce(joined_at, case when p_active then now() end)
     where org_id = p_org and user_id = p_user and is_active is distinct from p_active;
  end if;
  if p_external_id is not null then
    insert into scim_identity (org_id, user_id, external_id) values (p_org, p_user, p_external_id)
    on conflict (org_id, user_id) do update set external_id = excluded.external_id;
  end if;
  return true;
end $$;

revoke all on function scim_auth(text), scim_users(uuid, uuid, text, text, integer, integer),
  scim_create_user(uuid, text, text, boolean, text, text),
  scim_update_user(uuid, uuid, text, text, boolean, text) from public;
grant execute on function scim_auth(text), scim_users(uuid, uuid, text, text, integer, integer),
  scim_create_user(uuid, text, text, boolean, text, text),
  scim_update_user(uuid, uuid, text, text, boolean, text) to ats_app;
