-- Passkeys: signing in with a fingerprint, face or device PIN instead of a
-- password (WebAuthn).
--
-- A passkey is a key pair made by the person's device or password manager.
-- ATS keeps only the public key; the private key never leaves the device, and
-- a passkey works only on the site it was made for, so it cannot be phished.
-- Every passkey here is made and used with user verification (the fingerprint,
-- face or PIN), so a passkey sign-in counts as two factors: it skips the
-- authenticator code and satisfies an organization that requires two-factor
-- sign-in.
--
-- Like user_totp (0050), passkeys belong to a person, not an organization:
-- sign-in happens before a tenant is known. Adding and removing go through the
-- functions below, which write the audit log in the same transaction.

create table user_passkey (
  id            uuid primary key default uuid_generate_v7(),
  user_id       uuid not null references app_user(id) on delete cascade,
  credential_id bytea not null unique check (length(credential_id) between 16 and 1023),
  public_key    bytea not null check (length(public_key) <= 2048),
  -- The authenticator's own counter. Most synced passkeys always send 0; one
  -- that counts and goes backwards has been cloned, and is refused.
  sign_count    bigint not null default 0 check (sign_count >= 0),
  transports    text[] not null default '{}',
  -- Whether the passkey is synced between devices (iCloud Keychain, Google
  -- Password Manager, 1Password and the like) rather than bound to one.
  backed_up     boolean not null default false,
  name          text not null check (length(name) between 1 and 60),
  created_at    timestamptz not null default now(),
  last_used_at  timestamptz
);
create index on user_passkey (user_id);

-- The random challenge an authenticator signs. Single use and short lived.
-- A registration names its user; a sign-in does not, because the passkey
-- itself says whose it is.
create table passkey_challenge (
  id          uuid primary key default uuid_generate_v7(),
  user_id     uuid references app_user(id) on delete cascade,
  purpose     text not null check (purpose in ('register', 'sign_in')),
  challenge   bytea not null check (length(challenge) between 16 and 64),
  expires_at  timestamptz not null,
  consumed_at timestamptz,
  created_at  timestamptz not null default now()
);
create index on passkey_challenge (expires_at) where consumed_at is null;

alter table user_passkey enable row level security;
alter table user_passkey force row level security;
create policy app_access on user_passkey using (true) with check (true);
alter table passkey_challenge enable row level security;
alter table passkey_challenge force row level security;
create policy app_access on passkey_challenge using (true) with check (true);

grant select on user_passkey to ats_app;
grant update (sign_count, last_used_at) on user_passkey to ats_app;
grant select, insert, update (consumed_at) on passkey_challenge to ats_app;
grant delete on passkey_challenge to ats_app;

-- Called once the device's answer has been checked against a challenge made
-- for the person signed in.
create function add_passkey(
  p_credential_id bytea, p_public_key bytea, p_sign_count bigint, p_transports text[],
  p_backed_up boolean, p_name text
) returns uuid language plpgsql security definer set search_path = public, pg_temp as $$
declare
  a record;
  v_id uuid;
begin
  select * into a from two_factor_actor();
  if (select count(*) from user_passkey where user_id = a.user_id) >= 20 then
    raise exception 'You already have 20 passkeys. Remove one you no longer use first.'
      using errcode = 'check_violation';
  end if;
  insert into user_passkey (user_id, credential_id, public_key, sign_count, transports,
                            backed_up, name)
  values (a.user_id, p_credential_id, p_public_key, p_sign_count,
          coalesce(p_transports, '{}'), p_backed_up, left(trim(p_name), 60))
  returning id into v_id;
  insert into audit_log (org_id, actor_kind, actor_user_id, action, entity_type, entity_id)
  values (a.org_id, 'user', a.user_id, 'passkey_added', 'app_user', a.user_id);
  return v_id;
end $$;

create function remove_passkey(p_id uuid) returns void
language plpgsql security definer set search_path = public, pg_temp as $$
declare a record;
begin
  select * into a from two_factor_actor();
  delete from user_passkey where id = p_id and user_id = a.user_id;
  if not found then
    raise exception 'No such passkey' using errcode = 'no_data_found';
  end if;
  insert into audit_log (org_id, actor_kind, actor_user_id, action, entity_type, entity_id)
  values (a.org_id, 'user', a.user_id, 'passkey_removed', 'app_user', a.user_id);
end $$;

create function rename_passkey(p_id uuid, p_name text) returns void
language plpgsql security definer set search_path = public, pg_temp as $$
declare a record;
begin
  select * into a from two_factor_actor();
  update user_passkey set name = left(trim(p_name), 60) where id = p_id and user_id = a.user_id;
  if not found then
    raise exception 'No such passkey' using errcode = 'no_data_found';
  end if;
end $$;

revoke all on function add_passkey(bytea, bytea, bigint, text[], boolean, text),
  remove_passkey(uuid), rename_passkey(uuid, text) from public;
grant execute on function add_passkey(bytea, bytea, bigint, text[], boolean, text),
  remove_passkey(uuid), rename_passkey(uuid, text) to ats_app;
