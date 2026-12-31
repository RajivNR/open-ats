-- 0064_require_two_factor.sql
-- An organization can require two-factor sign-in on password accounts.
--
-- Two-factor sign-in has been each person's own choice since migration 0050.
-- An organization that needs it everywhere had no way to say so, and no way to
-- see who had turned it on.
--
-- The requirement is enforced where the password is checked: someone without a
-- second factor is not refused, they are made to set one up before a session
-- exists. Nobody is locked out by a setting someone else changed, and no
-- account sits inside the organization without the protection the organization
-- asked for.
--
-- Single sign-on is deliberately untouched, as it was in 0050: an organization
-- using an identity provider enforces MFA there, and this product has no way to
-- check what the provider did.
--
-- The tables here are global rather than org-scoped (see 0050), so these
-- functions take the organization explicitly and do their own checks.

alter table organization add column require_two_factor boolean not null default false;
comment on column organization.require_two_factor is
  'Password accounts must set up two-factor sign-in before a session is issued. SSO is unaffected.';

-- Asked during sign-in, before there is a session or a tenant.
create function org_requires_two_factor(p_org uuid) returns boolean
language sql stable security definer set search_path = public, pg_temp as $$
  select coalesce((select require_two_factor from organization where id = p_org), false);
$$;
revoke all on function org_requires_two_factor(uuid) from public;
grant execute on function org_requires_two_factor(uuid) to ats_app;

-- Every organization this person belongs to that requires it. What makes
-- turning two-factor off a refusal rather than a quiet lockout next sign-in.
create function organizations_requiring_two_factor(p_user uuid) returns text[]
language sql stable security definer set search_path = public, pg_temp as $$
  select coalesce(array_agg(o.name order by o.name), '{}')
    from membership m join organization o on o.id = m.org_id
   where m.user_id = p_user and m.is_active and o.require_two_factor;
$$;
revoke all on function organizations_requiring_two_factor(uuid) from public;
grant execute on function organizations_requiring_two_factor(uuid) to ats_app;

-- ---------------------------------------------------------------------------
-- Making it the rule
-- ---------------------------------------------------------------------------

-- Owners and administrators only, and only someone who already uses it: a
-- person who has not set it up cannot know the requirement works, and would be
-- the first one it stops.
create function set_two_factor_requirement(p_required boolean) returns boolean
language plpgsql security definer set search_path = public, pg_temp as $$
declare a record;
begin
  select * into a from two_factor_actor();
  if not exists (select 1 from membership
                  where org_id = a.org_id and user_id = a.user_id and is_active
                    and role in ('owner', 'admin')) then
    raise exception 'Only owners and administrators can change this'
      using errcode = 'insufficient_privilege';
  end if;
  if p_required and not exists (select 1 from user_totp
                                 where user_id = a.user_id and confirmed_at is not null) then
    raise exception 'Turn on your own two-factor sign-in before requiring it of everyone else'
      using errcode = 'restrict_violation';
  end if;
  update organization set require_two_factor = p_required, updated_at = now()
   where id = a.org_id and require_two_factor is distinct from p_required;
  if found then
    insert into audit_log (org_id, actor_kind, actor_user_id, action, entity_type, entity_id, after)
    values (a.org_id, 'user', a.user_id,
            case when p_required then 'two_factor_required' else 'two_factor_requirement_removed' end,
            'organization', a.org_id, jsonb_build_object('require_two_factor', p_required));
  end if;
  return p_required;
end $$;
revoke all on function set_two_factor_requirement(boolean) from public;
grant execute on function set_two_factor_requirement(boolean) to ats_app;

-- Who in this organization signs in with a password, and who among them has a
-- second factor. Nothing about anyone's secret leaves; only the count.
create function two_factor_adoption()
returns table (members integer, password_members integer, with_two_factor integer,
               without_two_factor integer, required boolean)
language plpgsql stable security definer set search_path = public, pg_temp as $$
declare a record;
begin
  select * into a from two_factor_actor();
  if not exists (select 1 from membership
                  where org_id = a.org_id and user_id = a.user_id and is_active
                    and role in ('owner', 'admin')) then
    raise exception 'Only owners and administrators can see this'
      using errcode = 'insufficient_privilege';
  end if;
  return query
    with people as (
      select m.user_id,
             exists (select 1 from user_credential c where c.user_id = m.user_id) as has_password,
             exists (select 1 from user_totp t
                      where t.user_id = m.user_id and t.confirmed_at is not null) as has_totp
        from membership m join app_user u on u.id = m.user_id
       where m.org_id = a.org_id and m.is_active and u.is_active
    )
    select count(*)::integer,
           count(*) filter (where has_password)::integer,
           count(*) filter (where has_password and has_totp)::integer,
           count(*) filter (where has_password and not has_totp)::integer,
           (select require_two_factor from organization where id = a.org_id)
      from people;
end $$;
revoke all on function two_factor_adoption() from public;
grant execute on function two_factor_adoption() to ats_app;

-- ---------------------------------------------------------------------------
-- Turning it off, where it is not yours to turn off
-- ---------------------------------------------------------------------------

-- Replaces the version in 0050, which is otherwise unchanged. A person's
-- second factor protects every organization they belong to, so one that
-- requires it holds the whole thing in place. Refusing here is kinder than
-- letting them remove it and meet the requirement again at their next sign-in.
create or replace function disable_two_factor() returns void
language plpgsql security definer set search_path = public, pg_temp as $$
declare a record; v_required text[];
begin
  select * into a from two_factor_actor();
  v_required := organizations_requiring_two_factor(a.user_id);
  if cardinality(v_required) > 0 then
    raise exception 'Two-factor sign-in is required by %', array_to_string(v_required, ', ')
      using errcode = 'restrict_violation';
  end if;
  delete from user_totp where user_id = a.user_id and confirmed_at is not null;
  if not found then
    raise exception 'Two-factor sign-in is not on' using errcode = 'no_data_found';
  end if;
  delete from user_recovery_code where user_id = a.user_id;
  insert into audit_log (org_id, actor_kind, actor_user_id, action, entity_type, entity_id)
  values (a.org_id, 'user', a.user_id, 'two_factor_disabled', 'app_user', a.user_id);
end $$;

-- ---------------------------------------------------------------------------
-- Setting it up during a sign-in, before there is a session
-- ---------------------------------------------------------------------------

-- The counterpart of enable_two_factor for someone who has entered the right
-- password into an organization that requires a second factor. The pending
-- sign-in stands in for the session that does not exist yet, so the actor is
-- the challenge's own user rather than current_user_id().
create function enable_two_factor_for_challenge(
  p_challenge uuid, p_step bigint, p_code_hashes text[]
) returns void
language plpgsql security definer set search_path = public, pg_temp as $$
declare c two_factor_challenge;
begin
  select * into c from two_factor_challenge
   where id = p_challenge and consumed_at is null and expires_at > now() for update;
  if not found then
    raise exception 'That sign-in expired. Enter your password again'
      using errcode = 'insufficient_privilege';
  end if;
  if not org_requires_two_factor(c.chosen_org_id) then
    raise exception 'Set up two-factor sign-in from your account instead'
      using errcode = 'restrict_violation';
  end if;
  update user_totp
     set confirmed_at = now(), last_used_step = p_step, failed_attempts = 0, locked_until = null
   where user_id = c.user_id and confirmed_at is null;
  if not found then
    raise exception 'Start two-factor setup first' using errcode = 'no_data_found';
  end if;
  perform replace_recovery_codes_for(c.user_id, p_code_hashes);
  -- Every session opened before the second factor existed ends here: this is
  -- the moment the account gains the protection, and nothing older kept it.
  update user_session set revoked_at = now(), revoked_reason = 'two-factor enabled'
   where user_id = c.user_id and revoked_at is null;
  insert into audit_log (org_id, actor_kind, actor_user_id, action, entity_type, entity_id, after)
  values (c.chosen_org_id, 'user', c.user_id, 'two_factor_enabled', 'app_user', c.user_id,
          jsonb_build_object('required_by_organization', true));
end $$;
revoke all on function enable_two_factor_for_challenge(uuid, bigint, text[]) from public;
grant execute on function enable_two_factor_for_challenge(uuid, bigint, text[]) to ats_app;

-- Starting a setup for the same pending sign-in. The secret is written by the
-- application, which holds the keys that encrypt it; this only says whether the
-- pending sign-in is real and whose it is.
create function two_factor_challenge_user(p_challenge uuid)
returns table (user_id uuid, org_id uuid)
language plpgsql stable security definer set search_path = public, pg_temp as $$
begin
  return query
    select c.user_id, c.chosen_org_id from two_factor_challenge c
     where c.id = p_challenge and c.consumed_at is null and c.expires_at > now();
  if not found then
    raise exception 'That sign-in expired. Enter your password again'
      using errcode = 'insufficient_privilege';
  end if;
end $$;
revoke all on function two_factor_challenge_user(uuid) from public;
grant execute on function two_factor_challenge_user(uuid) to ats_app;
