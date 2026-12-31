-- 0081_email_setup_in_app.sql
-- Setting up email, and the site's address, from the app.
--
-- Until now email went out only once whoever ran the server had set SMTP_*
-- and PUBLIC_BASE_URL in its environment, and only while a second process,
-- the worker, was running. Now an organization's owners and administrators
-- set up sending under Integrations → Email: the mail server, the account,
-- the address it comes from, and a test email to prove it. The server's
-- environment still works, as the fallback for an organization that has set
-- nothing up, and PUBLIC_BASE_URL, when set, still decides the site address.
--
-- The account's password is encrypted before it reaches the database, under
-- a key the database never sees, and a signed-in member cannot read it back:
-- it leaves only through email_sending_config, to code sending on nobody's
-- behalf (the worker, a password reset) or to an administrator of that
-- organization testing it.
--
-- Background work (sending queued email, reminders, surveys, outreach) now
-- runs inside the API process too, so nothing else needs starting. The worker
-- says when it last ran, so the app can tell whether queued email will go.

-- ---------------------------------------------------------------------------
-- The installation: its address, and whether its background work is running
-- ---------------------------------------------------------------------------

create table installation_setting (
  key        text primary key check (key in ('site_address', 'worker_seen_at')),
  value      text not null,
  updated_by uuid references app_user(id) on delete set null,
  updated_at timestamptz not null default now()
);
alter table installation_setting enable row level security;
alter table installation_setting force row level security;
create policy everyone_reads on installation_setting for select using (true);
grant select on installation_setting to ats_app;
-- Changed only through the functions below.

-- The address people reach ATS at, put into every link an email carries.
-- One per installation, since every organization on it is reached the same
-- way. Its owners and administrators may set it while it hosts only their
-- organization; where it hosts several, one organization must not decide where
-- every other one's links lead, and whoever runs it sets PUBLIC_BASE_URL.
create function set_site_address(p_url text) returns text
language plpgsql security definer
set search_path = public, pg_temp
as $$
declare
  v_url text := rtrim(btrim(coalesce(p_url, '')), '/');
begin
  if not is_org_admin() then
    raise exception 'Only owners and administrators set the site address'
      using errcode = 'insufficient_privilege';
  end if;
  if exists (select 1 from organization where id <> current_org_id()) then
    raise exception 'This server hosts more than one organization, so whoever runs it sets its address (PUBLIC_BASE_URL)'
      using errcode = 'insufficient_privilege';
  end if;
  if v_url !~ '^https?://[A-Za-z0-9.-]+(:[0-9]{1,5})?(/[^\s]*)?$' or length(v_url) > 300 then
    raise exception 'Enter the address people open ATS at, such as https://ats.example.com'
      using errcode = 'check_violation';
  end if;
  insert into installation_setting (key, value, updated_by) values ('site_address', v_url, current_user_id())
  on conflict (key) do update set value = excluded.value, updated_by = excluded.updated_by,
                                  updated_at = now();
  return v_url;
end;
$$;

-- Whether the signed-in member could set it: what the screen asks before
-- offering to, since a member cannot see how many organizations there are.
create function site_address_settable() returns boolean
language sql stable security definer
set search_path = public, pg_temp
as $$
  select is_org_admin() and not exists (select 1 from organization where id <> current_org_id());
$$;
revoke all on function site_address_settable() from public;
grant execute on function site_address_settable() to ats_app;

-- The worker says it is alive on every pass, so the app can tell whether
-- queued email will actually go.
create function worker_heartbeat() returns void
language sql security definer
set search_path = public, pg_temp
as $$
  insert into installation_setting (key, value) values ('worker_seen_at', now()::text)
  on conflict (key) do update set value = excluded.value, updated_at = now();
$$;

revoke all on function set_site_address(text) from public;
revoke all on function worker_heartbeat() from public;
grant execute on function set_site_address(text) to ats_app;
grant execute on function worker_heartbeat() to ats_app;

-- ---------------------------------------------------------------------------
-- An organization's sending account
-- ---------------------------------------------------------------------------

create table email_setting (
  org_id               uuid primary key references organization(id) on delete cascade,
  enabled              boolean not null default false,
  smtp_host            text check (smtp_host is null or smtp_host ~ '^[A-Za-z0-9.-]{1,253}$'),
  smtp_port            integer not null default 587 check (smtp_port between 1 and 65535),
  smtp_security        text not null default 'starttls' check (smtp_security in ('starttls', 'tls', 'plain')),
  smtp_username        text check (smtp_username is null or length(smtp_username) <= 320),
  smtp_password_sealed text,
  has_password         boolean generated always as (smtp_password_sealed is not null) stored,
  from_address         citext check (from_address is null or from_address ~ '^[^\s@<>]+@[^\s@<>]+\.[^\s@<>]+$'),
  from_name            text check (from_name is null or (length(from_name) <= 120 and from_name !~ '[<>"\r\n]')),
  last_test_at         timestamptz,
  last_test_ok         boolean,
  last_test_error      text check (last_test_error is null or length(last_test_error) <= 500),
  updated_by           uuid references app_user(id) on delete set null,
  updated_at           timestamptz not null default now(),
  constraint email_setting_ready check (not enabled or (smtp_host is not null and from_address is not null))
);
alter table email_setting enable row level security;
alter table email_setting force row level security;
create policy tenant_isolation on email_setting
  using (org_id = current_org_id()) with check (org_id = current_org_id());
create policy email_setting_admin_insert on email_setting as restrictive for insert
  with check (is_org_admin());
create policy email_setting_admin_update on email_setting as restrictive for update
  using (is_org_admin()) with check (is_org_admin());
create policy email_setting_admin_delete on email_setting as restrictive for delete
  using (is_org_admin());

-- Everything but the password is readable; the password is written, never read.
grant select (org_id, enabled, smtp_host, smtp_port, smtp_security, smtp_username, has_password,
              from_address, from_name, last_test_at, last_test_ok, last_test_error, updated_by,
              updated_at)
  on email_setting to ats_app;
grant insert, update, delete on email_setting to ats_app;

create trigger product_audit after insert or update on email_setting
  for each row execute function audit_product_change();

-- What sending needs, password included, still sealed. For the worker, which
-- has no person behind it, or for an administrator of that organization.
create function email_sending_config(p_org uuid)
returns table (enabled boolean, smtp_host text, smtp_port integer, smtp_security text,
               smtp_username text, smtp_password_sealed text, from_address text, from_name text)
language plpgsql stable security definer
set search_path = public, pg_temp
as $$
#variable_conflict use_column
begin
  if current_user_id() is not null and not (p_org = current_org_id() and is_org_admin()) then
    raise exception 'Only an administrator of that organization reads its email account'
      using errcode = 'insufficient_privilege';
  end if;
  return query
    select s.enabled, s.smtp_host, s.smtp_port, s.smtp_security, s.smtp_username,
           s.smtp_password_sealed, s.from_address::text, s.from_name
      from email_setting s where s.org_id = p_org;
end;
$$;
revoke all on function email_sending_config(uuid) from public;
grant execute on function email_sending_config(uuid) to ats_app;

-- An organization's account, for emails about one of its members that start
-- before anyone is signed in: a password reset. The oldest membership whose
-- organization has email set up.
create function recovery_mail_org(p_user uuid) returns uuid
language sql stable security definer
set search_path = public, pg_temp
as $$
  select m.org_id from membership m join email_setting s on s.org_id = m.org_id and s.enabled
   where m.user_id = p_user and m.is_active
   order by m.created_at limit 1;
$$;
revoke all on function recovery_mail_org(uuid) from public;
grant execute on function recovery_mail_org(uuid) to ats_app;

-- ---------------------------------------------------------------------------
-- The outbox, organization by organization
-- ---------------------------------------------------------------------------

-- What the worker can send now: queued email of organizations with an account
-- switched on, or of every organization when the server has an account of its
-- own for those without. Each comes with its organization, whose account it
-- goes through. Asking only for what can go matters now that accounts are
-- per organization: oldest first across everything queued, one organization
-- with no account and a long queue would hold back every other.
-- These replace the functions that listed everything queued.

create function sendable_messages(p_server_account boolean, p_limit integer)
returns table (org_id uuid, user_id uuid, message_id uuid)
language sql stable security definer
set search_path = public, pg_temp
as $$
  select m.org_id, m.sent_by, m.id
    from message m
    join membership mem on mem.org_id = m.org_id and mem.user_id = m.sent_by and mem.is_active
   where m.direction = 'outbound' and m.status = 'queued' and m.delivery_started_at is null
     and (p_server_account
          or exists (select 1 from email_setting s where s.org_id = m.org_id and s.enabled))
   order by m.created_at
   limit greatest(1, least(p_limit, 1000));
$$;

create function sendable_system_emails(p_server_account boolean, p_limit integer)
returns table (id uuid, org_id uuid)
language sql stable security definer
set search_path = public, pg_temp
as $$
  select e.id, e.org_id
    from system_email e
   where e.status = 'queued'
     and (p_server_account
          or exists (select 1 from email_setting s where s.org_id = e.org_id and s.enabled))
   order by e.created_at
   limit greatest(1, least(p_limit, 1000));
$$;

create function sendable_interview_invites(p_server_account boolean, p_limit integer)
returns table (id uuid, org_id uuid)
language sql stable security definer
set search_path = public, pg_temp
as $$
  select i.id, i.org_id
    from interview_invite i
   where i.status = 'queued' and i.delivery_started_at is null
     and (p_server_account
          or exists (select 1 from email_setting s where s.org_id = i.org_id and s.enabled))
   order by i.created_at, i.id
   limit greatest(1, least(p_limit, 1000));
$$;

revoke all on function sendable_messages(boolean, integer) from public;
revoke all on function sendable_system_emails(boolean, integer) from public;
revoke all on function sendable_interview_invites(boolean, integer) from public;
grant execute on function sendable_messages(boolean, integer) to ats_app;
grant execute on function sendable_system_emails(boolean, integer) to ats_app;
grant execute on function sendable_interview_invites(boolean, integer) to ats_app;

drop function pending_email_jobs();
drop function pending_system_emails(integer);
drop function pending_interview_invites(integer);
