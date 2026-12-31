-- 0012_authentication.sql
-- Credentials and sessions.
--
-- Both tables are deliberately global rather than organization-scoped, and that
-- is not an oversight. app_user is already global because one person may work
-- across several organizations. Authentication happens before we know which
-- organization is in play, so a session cannot be tenant data: resolving it is
-- the step that decides the tenant.
--
-- Note the column is named current_org_id, not org_id. Migration 0008 finds
-- every table carrying org_id and applies tenant isolation to it, and a session
-- caught by that policy could never be read, because reading it is what sets
-- the context the policy checks.

-- ---------------------------------------------------------------------------
-- Credentials
-- ---------------------------------------------------------------------------

create type credential_kind as enum ('password', 'oidc', 'saml');

-- A separate table rather than columns on app_user, so adding single sign-on
-- later does not mean a wide row of mostly-null authentication columns, and so
-- a password can be removed without touching the person's record.
create table user_credential (
  id             uuid primary key default uuid_generate_v7(),
  user_id        uuid not null references app_user(id) on delete cascade,
  kind           credential_kind not null default 'password',
  -- Argon2id, which carries its own salt and parameters in the encoded string.
  -- Never a bare hash, never anything reversible.
  secret         text,
  -- For federated credentials: the issuer and the subject it asserts.
  provider       text,
  provider_subject text,
  -- Throttling. Without it a password field is an open guessing game.
  failed_attempts integer not null default 0,
  locked_until   timestamptz,
  last_used_at   timestamptz,
  created_at     timestamptz not null default now(),
  updated_at     timestamptz not null default now(),
  constraint credential_password_has_secret check (
    kind <> 'password' or secret is not null
  ),
  constraint credential_federated_has_subject check (
    kind = 'password' or (provider is not null and provider_subject is not null)
  )
);

-- One password per person; federated identities are unique per issuer.
create unique index user_credential_one_password
  on user_credential (user_id) where kind = 'password';
create unique index user_credential_federated_identity
  on user_credential (provider, provider_subject) where kind <> 'password';

-- ---------------------------------------------------------------------------
-- Sessions
-- ---------------------------------------------------------------------------

create table user_session (
  id             uuid primary key default uuid_generate_v7(),
  user_id        uuid not null references app_user(id) on delete cascade,
  -- Which organization this session is acting in. A person in several
  -- organizations gets one session and switches, rather than juggling several.
  current_org_id uuid not null references organization(id) on delete cascade,
  -- SHA-256 of the token we issued, never the token itself. A dump of this
  -- table therefore yields nothing usable: the client presents the secret and
  -- we compare hashes.
  token_hash     char(64) not null unique,
  -- Two clocks. Absolute caps the lifetime of a stolen token; idle logs out a
  -- forgotten browser. Whichever comes first ends the session.
  expires_at     timestamptz not null,
  idle_expires_at timestamptz not null,
  revoked_at     timestamptz,
  revoked_reason text,
  ip_address     inet,
  user_agent     text,
  created_at     timestamptz not null default now(),
  last_seen_at   timestamptz not null default now()
);

create index on user_session (user_id) where revoked_at is null;
create index on user_session (expires_at) where revoked_at is null;

-- Row-level security on both, with a permissive policy, and the reasoning
-- stated rather than assumed. These tables are not tenant-scoped, so the
-- organization test that protects candidate data does not apply. What protects
-- a session row is that it can only be found by the hash of a secret the client
-- holds, and what protects a credential is Argon2id. Reading either table
-- wholesale yields no way to authenticate as anyone.
alter table user_credential enable row level security;
alter table user_credential force row level security;
create policy app_access on user_credential using (true) with check (true);

alter table user_session enable row level security;
alter table user_session force row level security;
create policy app_access on user_session using (true) with check (true);

grant select, insert, update, delete on user_credential to ats_app;
grant select, insert, update, delete on user_session to ats_app;

create trigger user_credential_updated_at before update on user_credential
  for each row execute function set_updated_at();

comment on table user_session is
  'Opaque server-side sessions. token_hash is SHA-256 of the issued token; the token itself is never stored.';
