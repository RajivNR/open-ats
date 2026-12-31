-- 0013_auth_lookups.sql
-- The identity lookups authentication needs, as a narrow, audited exception to
-- row-level security.
--
-- The conflict this resolves: migration 0008 makes app_user visible only to
-- someone who shares an organization with it, and organization and membership
-- visible only within the current organization. Every one of those policies
-- reads the tenant context. Authentication runs before that context exists,
-- because resolving the identity is what decides it. So the login path could
-- never see the user it was trying to authenticate.
--
-- The wrong fixes are to relax those policies, or to let the application
-- connect as a role that bypasses them. Both trade a permanent widening of
-- access for a problem that occurs in three specific queries.
--
-- Instead: three SECURITY DEFINER functions, each returning exactly the columns
-- one step of authentication needs and nothing else. They run as the owner, so
-- they see through row-level security, and they are the only such exception in
-- the schema. search_path is pinned on each, because a SECURITY DEFINER
-- function with a caller-controlled search_path is a privilege escalation.

-- ---------------------------------------------------------------------------
-- Step 1: email and password
-- ---------------------------------------------------------------------------

create or replace function auth_credential(p_email citext)
returns table (
  user_id         uuid,
  is_active       boolean,
  credential_id   uuid,
  secret          text,
  failed_attempts integer,
  locked_until    timestamptz
)
language sql
security definer
set search_path = public, pg_temp
stable
as $$
  select u.id, u.is_active, c.id, c.secret, c.failed_attempts, c.locked_until
    from app_user u
    left join user_credential c on c.user_id = u.id and c.kind = 'password'
   where u.email = p_email;
$$;

comment on function auth_credential(citext) is
  'Password lookup for login. Returns the hash, never a decision about it.';

-- ---------------------------------------------------------------------------
-- Step 2: token to principal
-- ---------------------------------------------------------------------------

create or replace function auth_session(p_token_hash char(64))
returns table (
  session_id      uuid,
  user_id         uuid,
  current_org_id  uuid,
  expires_at      timestamptz,
  idle_expires_at timestamptz,
  revoked_at      timestamptz,
  email           citext,
  full_name       text,
  is_active       boolean,
  role            membership_role,
  can_view_eeo    boolean
)
language sql
security definer
set search_path = public, pg_temp
stable
as $$
  select s.id, s.user_id, s.current_org_id, s.expires_at, s.idle_expires_at,
         s.revoked_at, u.email, u.full_name, u.is_active, m.role, m.can_view_eeo
    from user_session s
    join app_user u on u.id = s.user_id
    -- Left join, not inner: a session whose membership has been revoked must
    -- come back with a null role so the caller can say why, rather than
    -- vanishing and looking like a bad token.
    left join membership m
           on m.user_id = s.user_id and m.org_id = s.current_org_id and m.is_active
   where s.token_hash = p_token_hash;
$$;

comment on function auth_session(char) is
  'Resolves a session token hash to a principal. Membership is re-read here on every request, so revoking a member takes effect immediately rather than when their session expires.';

-- ---------------------------------------------------------------------------
-- Step 3: which organizations
-- ---------------------------------------------------------------------------

create or replace function auth_memberships(p_user uuid)
returns table (
  org_id   uuid,
  org_name text,
  org_slug citext,
  role     membership_role
)
language sql
security definer
set search_path = public, pg_temp
stable
as $$
  select m.org_id, o.name, o.slug, m.role
    from membership m
    join organization o on o.id = m.org_id
   where m.user_id = p_user and m.is_active
   order by o.name;
$$;

comment on function auth_memberships(uuid) is
  'The organizations a user may act in. Also the membership check when issuing or repointing a session.';

-- Execute only. The application cannot read the underlying tables unscoped;
-- it can only ask these three questions.
revoke all on function auth_credential(citext) from public;
revoke all on function auth_session(char) from public;
revoke all on function auth_memberships(uuid) from public;

grant execute on function auth_credential(citext) to ats_app;
grant execute on function auth_session(char) to ats_app;
grant execute on function auth_memberships(uuid) to ats_app;
