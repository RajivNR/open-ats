-- 0014_single_sign_on.sql
-- Identity providers, domain routing, and the transient state a login needs.
--
-- Same shape as migration 0013 and for the same reason: single sign-on runs
-- before the tenant context exists, because working out which organization the
-- person belongs to is the whole point of the flow. So the tables carry
-- identity_provider_id rather than org_id where they can, and everything the
-- pre-authentication path needs to read is exposed through SECURITY DEFINER
-- functions rather than by weakening a policy.

create type sso_protocol as enum ('oidc', 'saml');

create table identity_provider (
  id            uuid primary key default uuid_generate_v7(),
  org_id        uuid not null references organization(id) on delete cascade,
  protocol      sso_protocol not null default 'oidc',
  name          text not null,
  is_active     boolean not null default false,

  -- OpenID Connect. issuer is authoritative: the discovery document is fetched
  -- from it and the id_token's iss claim is checked against it.
  issuer        text,
  client_id     text,
  -- One of these two. Naming an environment variable keeps the secret out of
  -- the database entirely, which is what a self-hoster should prefer; the
  -- column is the fallback for deployments configuring through the interface.
  client_secret text,
  client_secret_env text,
  scopes        text not null default 'openid email profile',

  -- SAML 2.0. Columns exist so adding the protocol is a code change rather
  -- than a migration; nothing reads them yet.
  entity_id     text,
  sso_url       text,
  x509_cert     text,

  -- Which claim carries what. Providers disagree, and Entra in particular does
  -- not always put the address in `email`.
  claim_email   text not null default 'email',
  claim_name    text not null default 'name',

  -- Create people on first sign-in, or require them to exist already. Off by
  -- default: turning it on means anyone your identity provider will
  -- authenticate can obtain an account here.
  jit_provisioning boolean not null default false,
  default_role  membership_role not null default 'interviewer',

  created_at    timestamptz not null default now(),
  updated_at    timestamptz not null default now(),
  unique (org_id, name),

  constraint oidc_requires_issuer_and_client check (
    protocol <> 'oidc' or (issuer is not null and client_id is not null)
  ),
  constraint oidc_requires_one_secret_source check (
    protocol <> 'oidc'
    or (client_secret is not null) <> (client_secret_env is not null)
  ),
  constraint saml_requires_endpoint check (
    protocol <> 'saml' or (entity_id is not null and sso_url is not null
                           and x509_cert is not null)
  ),
  constraint provider_activation check (
    not is_active or protocol <> 'oidc' or issuer is not null
  )
);

create index on identity_provider (org_id) where is_active;

-- Routes an email domain to the provider that should authenticate it.
--
-- Globally unique on purpose. Two organizations claiming the same domain would
-- make the routing ambiguous, and resolving that ambiguity by picking one is
-- how a person ends up signed into the wrong tenant.
create table sso_domain (
  id            uuid primary key default uuid_generate_v7(),
  org_id        uuid not null references organization(id) on delete cascade,
  identity_provider_id uuid not null references identity_provider(id) on delete cascade,
  domain        citext not null unique,
  -- Unverified domains never route. Otherwise anyone could claim gmail.com and
  -- capture every sign-in from it.
  verified_at   timestamptz,
  verification_token text,
  created_at    timestamptz not null default now(),
  constraint domain_shape check (domain ~ '^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$')
);

create index on sso_domain (identity_provider_id);

-- ---------------------------------------------------------------------------
-- Transient login state
-- ---------------------------------------------------------------------------

-- state, nonce and the PKCE verifier, held server-side for one round trip.
--
-- Keeping these in the database rather than in a cookie is what makes them
-- single-use: consumed_at is set on first exchange, so replaying a callback
-- URL from a browser history or a proxy log does nothing.
create table sso_login_request (
  id            uuid primary key default uuid_generate_v7(),
  identity_provider_id uuid not null references identity_provider(id) on delete cascade,
  state         text not null unique,
  nonce         text not null,
  code_verifier text not null,
  redirect_to   text,
  created_at    timestamptz not null default now(),
  expires_at    timestamptz not null,
  consumed_at   timestamptz,
  ip_address    inet
);

create index on sso_login_request (expires_at) where consumed_at is null;

alter table sso_login_request enable row level security;
alter table sso_login_request force row level security;
create policy app_access on sso_login_request using (true) with check (true);
grant select, insert, update, delete on sso_login_request to ats_app;

create trigger identity_provider_updated_at before update on identity_provider
  for each row execute function set_updated_at();

-- ---------------------------------------------------------------------------
-- Pre-authentication lookups
-- ---------------------------------------------------------------------------

create or replace function sso_provider_for_domain(p_domain citext)
returns table (
  provider_id       uuid,
  org_id            uuid,
  org_slug          citext,
  protocol          sso_protocol,
  issuer            text,
  client_id         text,
  client_secret     text,
  client_secret_env text,
  scopes            text,
  claim_email       text,
  claim_name        text,
  jit_provisioning  boolean,
  default_role      membership_role
)
language sql security definer set search_path = public, pg_temp stable as $$
  select p.id, p.org_id, o.slug, p.protocol, p.issuer, p.client_id,
         p.client_secret, p.client_secret_env, p.scopes,
         p.claim_email, p.claim_name, p.jit_provisioning, p.default_role
    from sso_domain d
    join identity_provider p on p.id = d.identity_provider_id
    join organization o on o.id = p.org_id
   where d.domain = p_domain
     and d.verified_at is not null
     and p.is_active;
$$;

create or replace function sso_provider(p_provider uuid)
returns table (
  provider_id       uuid,
  org_id            uuid,
  org_slug          citext,
  protocol          sso_protocol,
  issuer            text,
  client_id         text,
  client_secret     text,
  client_secret_env text,
  scopes            text,
  claim_email       text,
  claim_name        text,
  jit_provisioning  boolean,
  default_role      membership_role
)
language sql security definer set search_path = public, pg_temp stable as $$
  select p.id, p.org_id, o.slug, p.protocol, p.issuer, p.client_id,
         p.client_secret, p.client_secret_env, p.scopes,
         p.claim_email, p.claim_name, p.jit_provisioning, p.default_role
    from identity_provider p
    join organization o on o.id = p.org_id
   where p.id = p_provider and p.is_active;
$$;

-- ---------------------------------------------------------------------------
-- Provisioning
-- ---------------------------------------------------------------------------

-- Turns a verified assertion into a user, in one place that can be audited.
--
-- Three cases, in order. An existing federated credential is the returning
-- user. An existing account with that email gets the credential linked, so
-- enabling single sign-on does not orphan people who already had passwords.
-- Anyone else is created only if the provider allows it.
create or replace function sso_provision_user(
  p_provider uuid,
  p_subject  text,
  p_email    citext,
  p_name     text
) returns uuid
language plpgsql security definer set search_path = public, pg_temp as $$
declare
  v_org      uuid;
  v_jit      boolean;
  v_role     membership_role;
  v_user     uuid;
  v_protocol sso_protocol;
  v_kind     credential_kind;
begin
  select p.org_id, p.jit_provisioning, p.default_role, p.protocol
    into v_org, v_jit, v_role, v_protocol
    from identity_provider p
   where p.id = p_provider and p.is_active;

  if v_org is null then
    raise exception 'No active identity provider %', p_provider
      using errcode = 'restrict_violation';
  end if;

  -- 1. Known federated identity.
  select c.user_id into v_user
    from user_credential c
   where c.provider = p_provider::text and c.provider_subject = p_subject;

  -- 2. Existing account with this address.
  if v_user is null then
    select u.id into v_user from app_user u where u.email = p_email;

    if v_user is null then
      -- 3. New person.
      if not v_jit then
        raise exception 'No account for % and this provider does not create them', p_email
          using errcode = 'restrict_violation';
      end if;
      insert into app_user (email, full_name)
      values (p_email, coalesce(nullif(p_name, ''), split_part(p_email::text, '@', 1)))
      returning id into v_user;
    end if;

    -- The credential kind follows the provider's protocol, so the row says how
    -- this person actually authenticates rather than guessing.
    v_kind := v_protocol::text::credential_kind;
    insert into user_credential (user_id, kind, provider, provider_subject)
    values (v_user, v_kind, p_provider::text, p_subject)
    on conflict (provider, provider_subject) where kind <> 'password' do nothing;
  end if;

  -- Membership is granted on every sign-in rather than only at creation, so
  -- adding someone to the group in the identity provider is enough to let them
  -- in. Removing them here is still a deliberate act in this application.
  insert into membership (org_id, user_id, role)
  values (v_org, v_user, v_role)
  on conflict (org_id, user_id) do nothing;

  update app_user set last_login_at = now() where id = v_user;
  return v_user;
end $$;

revoke all on function sso_provider_for_domain(citext) from public;
revoke all on function sso_provider(uuid) from public;
revoke all on function sso_provision_user(uuid, text, citext, text) from public;

grant execute on function sso_provider_for_domain(citext) to ats_app;
grant execute on function sso_provider(uuid) to ats_app;
grant execute on function sso_provision_user(uuid, text, citext, text) to ats_app;
