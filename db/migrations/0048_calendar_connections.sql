-- 0048_calendar_connections.sql
-- Members connect their own Google or Microsoft calendar.
--
-- ATS reads when a connected member is busy, so self-scheduling cannot offer a
-- time that clashes with a meeting ATS has never seen. A connection can also
-- allow ATS to write interviews into that calendar.
--
-- Tokens arrive already encrypted by the application with keys the database
-- never holds. Even so, the application role cannot select the token columns:
-- they leave only through functions that hand them to the code that uses them.

create type calendar_provider as enum ('google', 'microsoft');
create type calendar_connection_status as enum ('active', 'error', 'revoked');

create table calendar_connection (
  id                uuid primary key default uuid_generate_v7(),
  org_id            uuid not null references organization(id) on delete cascade,
  user_id           uuid not null references app_user(id) on delete cascade,
  provider          calendar_provider not null,
  -- The calendar account, which need not be the member's ATS address.
  account_email     text not null check (length(account_email) between 3 and 320),
  -- Whether interviews may be written into the calendar, not only busy time read.
  can_write         boolean not null default false,
  scopes            text not null,
  refresh_token_ct  text not null,
  access_token_ct   text,
  access_expires_at timestamptz,
  -- 'error' is transient and retried; 'revoked' needs the member to reconnect.
  status            calendar_connection_status not null default 'active',
  last_error        text,
  last_error_at     timestamptz,
  last_read_at      timestamptz,
  created_at        timestamptz not null default now(),
  updated_at        timestamptz not null default now(),
  -- One calendar per member per organization.
  unique (org_id, user_id)
);

create trigger calendar_connection_updated_at before update on calendar_connection
  for each row execute function set_updated_at();

alter table calendar_connection enable row level security;
alter table calendar_connection force row level security;
create policy tenant_isolation on calendar_connection
  using (org_id = current_org_id()) with check (org_id = current_org_id());
-- Members see their own; administrators see whose calendars are connected and
-- whether they work, which is what they need to support people.
create policy calendar_connection_read on calendar_connection as restrictive for select using (
  user_id = current_user_id() or is_org_admin()
);
create policy calendar_connection_remove on calendar_connection as restrictive for delete using (
  user_id = current_user_id()
);
grant select (id, org_id, user_id, provider, account_email, can_write, scopes, status,
              last_error, last_error_at, last_read_at, created_at, updated_at)
  on calendar_connection to ats_app;
grant delete on calendar_connection to ats_app;

-- ---------------------------------------------------------------------------
-- One round trip to the provider
-- ---------------------------------------------------------------------------

-- Bound to the member who started it: the callback completes only in their own
-- session, once, within ten minutes. The state is stored hashed.
create table calendar_oauth_request (
  id            uuid primary key default uuid_generate_v7(),
  org_id        uuid not null references organization(id) on delete cascade,
  user_id       uuid not null references app_user(id) on delete cascade,
  provider      calendar_provider not null,
  state_hash    text not null unique,
  code_verifier text not null,
  can_write     boolean not null,
  created_at    timestamptz not null default now(),
  expires_at    timestamptz not null,
  consumed_at   timestamptz
);
create index on calendar_oauth_request (expires_at) where consumed_at is null;

alter table calendar_oauth_request enable row level security;
alter table calendar_oauth_request force row level security;
create policy tenant_isolation on calendar_oauth_request
  using (org_id = current_org_id()) with check (org_id = current_org_id());
create policy calendar_oauth_own on calendar_oauth_request as restrictive
  using (user_id = current_user_id()) with check (user_id = current_user_id());
grant select, insert, update (consumed_at) on calendar_oauth_request to ats_app;

-- ---------------------------------------------------------------------------
-- Tokens, only through these
-- ---------------------------------------------------------------------------

-- Saves the signed-in member's connection, replacing any earlier one.
create function calendar_connection_save(
  p_provider calendar_provider, p_email text, p_can_write boolean, p_scopes text,
  p_refresh_ct text, p_access_ct text, p_access_expires timestamptz
) returns uuid
language plpgsql security definer set search_path = public, pg_temp as $$
declare v_id uuid;
begin
  if current_user_id() is null or not exists (
    select 1 from membership where org_id = current_org_id()
       and user_id = current_user_id() and is_active
  ) then
    raise exception 'calendar connections belong to an active member' using errcode = '42501';
  end if;
  insert into calendar_connection (org_id, user_id, provider, account_email, can_write, scopes,
                                   refresh_token_ct, access_token_ct, access_expires_at)
  values (current_org_id(), current_user_id(), p_provider, p_email, p_can_write, p_scopes,
          p_refresh_ct, p_access_ct, p_access_expires)
  on conflict (org_id, user_id) do update set
    provider = excluded.provider, account_email = excluded.account_email,
    can_write = excluded.can_write, scopes = excluded.scopes,
    refresh_token_ct = excluded.refresh_token_ct, access_token_ct = excluded.access_token_ct,
    access_expires_at = excluded.access_expires_at, status = 'active',
    last_error = null, last_error_at = null
  returning id into v_id;
  return v_id;
end $$;

-- Connections of these members that can be used, with their tokens, for code
-- acting in the organization as an active member: working out a panel's busy
-- time needs the panel's calendars, not only the caller's own.
create function calendar_tokens_for(p_users uuid[])
returns table (connection_id uuid, user_id uuid, provider text, account_email text,
               can_write boolean, refresh_token_ct text, access_token_ct text,
               access_expires_at timestamptz)
language sql stable security definer set search_path = public, pg_temp as $$
  select c.id, c.user_id, c.provider::text, c.account_email, c.can_write,
         c.refresh_token_ct, c.access_token_ct, c.access_expires_at
    from calendar_connection c
    join membership m on m.org_id = c.org_id and m.user_id = c.user_id and m.is_active
   where c.org_id = current_org_id()
     and c.user_id = any(p_users)
     and c.status <> 'revoked'
     and exists (select 1 from membership me where me.org_id = current_org_id()
                  and me.user_id = current_user_id() and me.is_active);
$$;

-- The token a connection holds, for the member removing it.
create function calendar_connection_take(p_connection uuid)
returns table (provider text, refresh_token_ct text)
language sql security definer set search_path = public, pg_temp as $$
  select c.provider::text, c.refresh_token_ct from calendar_connection c
   where c.id = p_connection and c.org_id = current_org_id() and c.user_id = current_user_id();
$$;

create function calendar_connection_refreshed(
  p_connection uuid, p_access_ct text, p_access_expires timestamptz, p_refresh_ct text
) returns void
language sql security definer set search_path = public, pg_temp as $$
  update calendar_connection
     set access_token_ct = p_access_ct, access_expires_at = p_access_expires,
         refresh_token_ct = p_refresh_ct
   where id = p_connection and org_id = current_org_id();
$$;

create function calendar_connection_failed(p_connection uuid, p_reason text, p_revoked boolean)
returns void
language sql security definer set search_path = public, pg_temp as $$
  update calendar_connection
     set status = case when p_revoked then 'revoked'::calendar_connection_status
                       else 'error'::calendar_connection_status end,
         last_error = left(p_reason, 300), last_error_at = now()
   where id = p_connection and org_id = current_org_id();
$$;

create function calendar_connections_read(p_connections uuid[]) returns void
language sql security definer set search_path = public, pg_temp as $$
  update calendar_connection
     set last_read_at = now(), status = 'active', last_error = null, last_error_at = null
   where id = any(p_connections) and org_id = current_org_id();
$$;

revoke all on function calendar_connection_save(calendar_provider, text, boolean, text, text, text, timestamptz),
  calendar_tokens_for(uuid[]), calendar_connection_take(uuid),
  calendar_connection_refreshed(uuid, text, timestamptz, text),
  calendar_connection_failed(uuid, text, boolean), calendar_connections_read(uuid[]) from public;
grant execute on function calendar_connection_save(calendar_provider, text, boolean, text, text, text, timestamptz),
  calendar_tokens_for(uuid[]), calendar_connection_take(uuid),
  calendar_connection_refreshed(uuid, text, timestamptz, text),
  calendar_connection_failed(uuid, text, boolean), calendar_connections_read(uuid[]) to ats_app;
