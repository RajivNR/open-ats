-- 0050_two_factor.sql
-- Two-factor sign-in: a time-based one-time password (RFC 6238) from an
-- authenticator app, with single-use recovery codes for a lost device.
--
-- It protects password sign-in. Single sign-on leaves the second factor to the
-- identity provider, which is where an organization using it enforces MFA.
--
-- Like user_credential and user_session (migration 0012), these tables are
-- global rather than organization-scoped: one person signs in once, across
-- every organization they belong to, and the check happens before a tenant is
-- known. None of them carries an org_id column, so the tenant policy generated
-- by migration 0008 does not apply, and the pending sign-in names its
-- organization chosen_org_id for the same reason user_session says current_org_id.
--
-- What protects the rows: the secret arrives encrypted by the application with
-- keys the database never holds, recovery codes are stored as SHA-256 of a
-- high-entropy value, and a pending sign-in is found only by the hash of a
-- token in the browser's cookie. Every change a person or administrator makes
-- goes through a function below, which records it in the audit log in the same
-- transaction; the application role cannot write the audit log itself.

create table user_totp (
  user_id         uuid primary key references app_user(id) on delete cascade,
  -- Fernet ciphertext of the base32 secret, under TWO_FACTOR_SECRET_KEYS.
  secret_ct       text not null,
  -- Null while setup waits for the first code from the app.
  confirmed_at    timestamptz,
  -- The last time step accepted. A code is refused unless its step is later,
  -- so a code seen over someone's shoulder cannot be used a second time.
  last_used_step  bigint,
  -- Counted here, not on the password credential: a correct password resets
  -- that counter, and an attacker holding the password would otherwise get a
  -- fresh set of guesses at the code with every sign-in.
  failed_attempts integer not null default 0,
  locked_until    timestamptz,
  created_at      timestamptz not null default now(),
  updated_at      timestamptz not null default now()
);

create trigger user_totp_updated_at before update on user_totp
  for each row execute function set_updated_at();

create table user_recovery_code (
  id         uuid primary key default uuid_generate_v7(),
  user_id    uuid not null references app_user(id) on delete cascade,
  code_hash  char(64) not null,
  used_at    timestamptz,
  created_at timestamptz not null default now(),
  unique (user_id, code_hash)
);

-- A password that was right, waiting for the second factor. Single use, short
-- lived, and bound to the browser that entered the password by a cookie.
create table two_factor_challenge (
  id            uuid primary key default uuid_generate_v7(),
  user_id       uuid not null references app_user(id) on delete cascade,
  chosen_org_id uuid not null references organization(id) on delete cascade,
  token_hash    char(64) not null unique,
  expires_at    timestamptz not null,
  consumed_at   timestamptz,
  created_at    timestamptz not null default now()
);
create index on two_factor_challenge (user_id) where consumed_at is null;
create index on two_factor_challenge (expires_at) where consumed_at is null;

alter table user_totp enable row level security;
alter table user_totp force row level security;
create policy app_access on user_totp using (true) with check (true);

alter table user_recovery_code enable row level security;
alter table user_recovery_code force row level security;
create policy app_access on user_recovery_code using (true) with check (true);

alter table two_factor_challenge enable row level security;
alter table two_factor_challenge force row level security;
create policy app_access on two_factor_challenge using (true) with check (true);

-- The application starts setup, records accepted steps and failures, and runs
-- pending sign-ins. Confirming, removing and replacing go through functions.
grant select, insert on user_totp to ats_app;
grant update (secret_ct, created_at, last_used_step, failed_attempts, locked_until)
  on user_totp to ats_app;
grant select on user_recovery_code to ats_app;
grant select, insert, update on two_factor_challenge to ats_app;

-- ---------------------------------------------------------------------------
-- Changes a person makes to their own two-factor sign-in
-- ---------------------------------------------------------------------------

create function two_factor_actor() returns table (user_id uuid, org_id uuid)
language plpgsql stable security definer set search_path = public, pg_temp as $$
begin
  if current_user_id() is null or current_org_id() is null then
    raise exception 'Sign in first' using errcode = 'insufficient_privilege';
  end if;
  return query select current_user_id(), current_org_id();
end $$;
revoke all on function two_factor_actor() from public;

create function replace_recovery_codes_for(p_user uuid, p_code_hashes text[])
returns void language plpgsql security definer set search_path = public, pg_temp as $$
begin
  if coalesce(array_length(p_code_hashes, 1), 0) <> 10
     or exists (select 1 from unnest(p_code_hashes) h where h !~ '^[0-9a-f]{64}$') then
    raise exception 'Expected ten recovery code hashes' using errcode = 'check_violation';
  end if;
  delete from user_recovery_code where user_id = p_user;
  insert into user_recovery_code (user_id, code_hash)
  select p_user, h from unnest(p_code_hashes) h;
end $$;
revoke all on function replace_recovery_codes_for(uuid, text[]) from public;

-- Called once the first code from the app has been checked. Signs out every
-- other session: one opened by someone who had the password should not
-- outlive the owner turning on the protection against exactly that.
create function enable_two_factor(p_step bigint, p_code_hashes text[], p_keep_session uuid)
returns void language plpgsql security definer set search_path = public, pg_temp as $$
declare a record;
begin
  select * into a from two_factor_actor();
  update user_totp
     set confirmed_at = now(), last_used_step = p_step, failed_attempts = 0, locked_until = null
   where user_id = a.user_id and confirmed_at is null;
  if not found then
    raise exception 'Start two-factor setup first' using errcode = 'no_data_found';
  end if;
  perform replace_recovery_codes_for(a.user_id, p_code_hashes);
  update user_session set revoked_at = now(), revoked_reason = 'two-factor enabled'
   where user_id = a.user_id and revoked_at is null and id is distinct from p_keep_session;
  insert into audit_log (org_id, actor_kind, actor_user_id, action, entity_type, entity_id)
  values (a.org_id, 'user', a.user_id, 'two_factor_enabled', 'app_user', a.user_id);
end $$;

create function disable_two_factor() returns void
language plpgsql security definer set search_path = public, pg_temp as $$
declare a record;
begin
  select * into a from two_factor_actor();
  delete from user_totp where user_id = a.user_id and confirmed_at is not null;
  if not found then
    raise exception 'Two-factor sign-in is not on' using errcode = 'no_data_found';
  end if;
  delete from user_recovery_code where user_id = a.user_id;
  insert into audit_log (org_id, actor_kind, actor_user_id, action, entity_type, entity_id)
  values (a.org_id, 'user', a.user_id, 'two_factor_disabled', 'app_user', a.user_id);
end $$;

create function replace_recovery_codes(p_code_hashes text[]) returns void
language plpgsql security definer set search_path = public, pg_temp as $$
declare a record;
begin
  select * into a from two_factor_actor();
  if not exists (select 1 from user_totp where user_id = a.user_id and confirmed_at is not null) then
    raise exception 'Two-factor sign-in is not on' using errcode = 'no_data_found';
  end if;
  perform replace_recovery_codes_for(a.user_id, p_code_hashes);
  insert into audit_log (org_id, actor_kind, actor_user_id, action, entity_type, entity_id)
  values (a.org_id, 'user', a.user_id, 'recovery_codes_replaced', 'app_user', a.user_id);
end $$;

-- Spends a recovery code, during sign-in (before there is a session, so the
-- person and organization are passed in) or to confirm a change. Returns how
-- many codes remain, or null when the code does not match an unused one.
create function use_recovery_code(p_user uuid, p_org uuid, p_code_hash text) returns integer
language plpgsql security definer set search_path = public, pg_temp as $$
declare v_remaining integer;
begin
  if not exists (select 1 from membership m join app_user u on u.id = m.user_id
                  where m.user_id = p_user and m.org_id = p_org and m.is_active and u.is_active) then
    raise exception 'Not an active member of that organization' using errcode = 'insufficient_privilege';
  end if;
  update user_recovery_code set used_at = now()
   where user_id = p_user and code_hash = p_code_hash and used_at is null;
  if not found then
    return null;
  end if;
  select count(*) into v_remaining from user_recovery_code where user_id = p_user and used_at is null;
  insert into audit_log (org_id, actor_kind, actor_user_id, action, entity_type, entity_id, after)
  values (p_org, 'user', p_user, 'recovery_code_used', 'app_user', p_user,
          jsonb_build_object('remaining', v_remaining));
  return v_remaining;
end $$;

-- ---------------------------------------------------------------------------
-- An administrator resetting a member who lost their device
-- ---------------------------------------------------------------------------

-- Removes the member's second factor so they can sign in with their password
-- and set it up again, and signs them out everywhere. Owners may reset anyone
-- else; administrators may reset anyone but an owner. A person's second factor
-- protects every organization they belong to, so an administrator may only
-- reset someone whose other active memberships they also administer.
create function reset_member_two_factor(p_user uuid) returns void
language plpgsql security definer set search_path = public, pg_temp as $$
declare a record; v_actor_role membership_role; v_target_role membership_role;
begin
  select * into a from two_factor_actor();
  select role into v_actor_role from membership
   where org_id = a.org_id and user_id = a.user_id and is_active and role in ('owner', 'admin');
  if not found then
    raise exception 'Only owners and administrators can reset two-factor sign-in'
      using errcode = 'insufficient_privilege';
  end if;
  if p_user = a.user_id then
    raise exception 'Turn off your own two-factor sign-in from your account'
      using errcode = 'restrict_violation';
  end if;
  select role into v_target_role from membership where org_id = a.org_id and user_id = p_user;
  if not found then
    raise exception 'No such team member' using errcode = 'no_data_found';
  end if;
  if v_target_role = 'owner' and v_actor_role <> 'owner' then
    raise exception 'Only owners can reset an owner''s two-factor sign-in'
      using errcode = 'insufficient_privilege';
  end if;
  if exists (
    select 1 from membership m
     where m.user_id = p_user and m.is_active and m.org_id <> a.org_id
       and not exists (select 1 from membership mine
                        where mine.org_id = m.org_id and mine.user_id = a.user_id
                          and mine.is_active and mine.role in ('owner', 'admin'))
  ) then
    raise exception 'This person also belongs to an organization you do not administer'
      using errcode = 'restrict_violation';
  end if;
  delete from user_totp where user_id = p_user;
  if not found then
    raise exception 'That member does not use two-factor sign-in' using errcode = 'no_data_found';
  end if;
  delete from user_recovery_code where user_id = p_user;
  update two_factor_challenge set consumed_at = now() where user_id = p_user and consumed_at is null;
  update user_session set revoked_at = now(), revoked_reason = 'two-factor reset'
   where user_id = p_user and revoked_at is null;
  insert into audit_log (org_id, actor_kind, actor_user_id, action, entity_type, entity_id)
  values (a.org_id, 'user', a.user_id, 'two_factor_reset', 'app_user', p_user);
end $$;

revoke all on function enable_two_factor(bigint, text[], uuid) from public;
revoke all on function disable_two_factor() from public;
revoke all on function replace_recovery_codes(text[]) from public;
revoke all on function use_recovery_code(uuid, uuid, text) from public;
revoke all on function reset_member_two_factor(uuid) from public;
grant execute on function enable_two_factor(bigint, text[], uuid) to ats_app;
grant execute on function disable_two_factor() to ats_app;
grant execute on function replace_recovery_codes(text[]) to ats_app;
grant execute on function use_recovery_code(uuid, uuid, text) to ats_app;
grant execute on function reset_member_two_factor(uuid) to ats_app;

comment on table user_totp is
  'Authenticator-app secret per person, encrypted by the application. confirmed_at is null during setup.';
comment on table two_factor_challenge is
  'A correct password awaiting its second factor. token_hash is SHA-256 of a cookie; the token is never stored.';
