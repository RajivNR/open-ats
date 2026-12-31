-- 0070_calendar_provider_settings.sql
-- Administrators set up Google Workspace and Microsoft 365 calendars from
-- Integrations, instead of an operator setting environment variables.
--
-- One row per provider per organization, holding the OAuth application the
-- organization registered with that provider. Without a row, the deployment's
-- own configuration applies (GOOGLE_CALENDAR_CLIENT_ID and so on, see 0048),
-- so existing installs keep working. A row that is switched off turns the
-- provider off for the organization even where the server configures it.
--
-- The client secret arrives encrypted by the application with
-- CALENDAR_TOKEN_KEYS, like the tokens in 0048. The application role cannot
-- select it: it leaves only through calendar_provider_client(), to code acting
-- as an active member, which needs it to connect and refresh calendars.
--
-- Changes are audited like other settings: which fields changed, never their
-- values, so a new secret is recorded as "client_secret_ct changed".

create table calendar_provider_setting (
  id               uuid primary key default uuid_generate_v7(),
  org_id           uuid not null references organization(id) on delete cascade,
  provider         calendar_provider not null,
  is_enabled       boolean not null default true,
  client_id        text not null check (length(client_id) between 1 and 300),
  client_secret_ct text not null,
  -- Microsoft only: 'organizations', 'common', or one directory's tenant ID or
  -- domain. It becomes part of a URL path, so it is held to those characters.
  tenant           text check (tenant ~ '^[A-Za-z0-9][A-Za-z0-9.-]{0,99}$'),
  updated_by       uuid references app_user(id) on delete set null,
  created_at       timestamptz not null default now(),
  updated_at       timestamptz not null default now(),
  unique (org_id, provider),
  constraint calendar_provider_setting_tenant check ((provider = 'microsoft') = (tenant is not null))
);

create trigger calendar_provider_setting_updated_at before update on calendar_provider_setting
  for each row execute function set_updated_at();
create trigger product_audit after insert or update or delete on calendar_provider_setting
  for each row execute function audit_product_change();

alter table calendar_provider_setting enable row level security;
alter table calendar_provider_setting force row level security;
create policy tenant_isolation on calendar_provider_setting
  using (org_id = current_org_id()) with check (org_id = current_org_id());
-- Anyone in the organization may see whether a provider is set up, since the
-- connect buttons depend on it. Only owners and administrators change it.
create policy calendar_provider_setting_admin_insert on calendar_provider_setting as restrictive
  for insert with check (is_org_admin());
create policy calendar_provider_setting_admin_update on calendar_provider_setting as restrictive
  for update using (is_org_admin()) with check (is_org_admin());
create policy calendar_provider_setting_admin_delete on calendar_provider_setting as restrictive
  for delete using (is_org_admin());

grant select (id, org_id, provider, is_enabled, client_id, tenant, updated_by, created_at, updated_at)
  on calendar_provider_setting to ats_app;
grant insert, delete on calendar_provider_setting to ats_app;
grant update (is_enabled, client_id, client_secret_ct, tenant, updated_by)
  on calendar_provider_setting to ats_app;

-- The organization's own OAuth application for a provider, with its sealed
-- secret, for code acting as an active member. No row means the deployment's
-- configuration applies.
create function calendar_provider_client(p_provider calendar_provider)
returns table (is_enabled boolean, client_id text, client_secret_ct text, tenant text)
language sql stable security definer set search_path = public, pg_temp as $$
  select s.is_enabled, s.client_id, s.client_secret_ct, s.tenant
    from calendar_provider_setting s
   where s.org_id = current_org_id() and s.provider = p_provider
     and exists (select 1 from membership m where m.org_id = current_org_id()
                  and m.user_id = current_user_id() and m.is_active);
$$;

revoke all on function calendar_provider_client(calendar_provider) from public;
grant execute on function calendar_provider_client(calendar_provider) to ats_app;
