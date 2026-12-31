-- Session controls: where ATS may be used from, who may be invited, and
-- telling people about sign-ins from somewhere new.
--
-- An owner or administrator can limit the organization to its own networks
-- (an IP allowlist of addresses and ranges), checked on every request by a
-- person or an API key, and on signing in. Saving a list that would shut out
-- the person saving it is refused.
--
-- Trusted email domains limit invitations to the company's own addresses.
--
-- Each person is emailed when they sign in from a device and network not seen
-- in the last 90 days, unless the organization turns that off. Only a hash of
-- the network and browser is kept, never the address itself.

create table security_setting (
  org_id          uuid primary key references organization(id) on delete cascade,
  ip_allowlist    cidr[] not null default '{}' check (cardinality(ip_allowlist) <= 100),
  trusted_domains text[] not null default '{}' check (cardinality(trusted_domains) <= 50),
  sign_in_alerts  boolean not null default true,
  updated_by      uuid references app_user(id) on delete set null,
  updated_at      timestamptz not null default now()
);
create trigger security_setting_updated_at before update on security_setting
  for each row execute function set_updated_at();
alter table security_setting enable row level security;
alter table security_setting force row level security;
create policy tenant_isolation on security_setting
  using (org_id = current_org_id()) with check (org_id = current_org_id());
create policy security_setting_admin on security_setting as restrictive for all
  using (is_org_admin()) with check (is_org_admin());
grant select, insert, update on security_setting to ats_app;
create trigger product_audit after insert or update on security_setting
  for each row execute function audit_product_change();

-- Read while resolving a session, before any tenant is set.
create function org_access_rules(p_org uuid)
returns table (ip_allowlist cidr[], trusted_domains text[], sign_in_alerts boolean)
language sql stable security definer set search_path = public, pg_temp as $$
  select s.ip_allowlist, s.trusted_domains, s.sign_in_alerts
    from security_setting s where s.org_id = p_org;
$$;

-- Where each person has signed in from: a hash of network and browser.
create table user_sign_in_seen (
  user_id     uuid not null references app_user(id) on delete cascade,
  fingerprint char(64) not null,
  first_seen  timestamptz not null default now(),
  last_seen   timestamptz not null default now(),
  primary key (user_id, fingerprint)
);
alter table user_sign_in_seen enable row level security;
alter table user_sign_in_seen force row level security;
create policy app_access on user_sign_in_seen using (true) with check (true);

-- Note a sign-in. Emails the person when it is from somewhere not seen in 90
-- days and they have signed in before. Returns whether an alert was queued.
create function note_sign_in(
  p_user uuid, p_org uuid, p_fingerprint text, p_subject text, p_body text
) returns boolean language plpgsql security definer set search_path = public, pg_temp as $$
declare
  v_known  boolean;
  v_any    boolean;
  v_alerts boolean;
  v_email  text;
begin
  select exists (select 1 from user_sign_in_seen where user_id = p_user) into v_any;
  select exists (select 1 from user_sign_in_seen where user_id = p_user and fingerprint = p_fingerprint
                   and last_seen > now() - interval '90 days') into v_known;
  insert into user_sign_in_seen (user_id, fingerprint) values (p_user, p_fingerprint)
  on conflict (user_id, fingerprint) do update set last_seen = now();
  -- Forget places not seen for a year.
  delete from user_sign_in_seen where user_id = p_user and last_seen < now() - interval '1 year';
  select coalesce((select s.sign_in_alerts from security_setting s where s.org_id = p_org), true)
    into v_alerts;
  if v_known or not v_any or not v_alerts then
    return false;
  end if;
  select u.email into v_email from app_user u where u.id = p_user;
  insert into system_email (org_id, purpose, to_address, subject, body_text, send_before)
  values (p_org, 'sign_in_alert', v_email, p_subject, p_body, now() + interval '1 day');
  return true;
end $$;

do $$ declare f text; begin
  foreach f in array array['org_access_rules(uuid)',
                           'note_sign_in(uuid, uuid, text, text, text)'] loop
    execute format('revoke all on function %s from public', f);
    execute format('grant execute on function %s to ats_app', f);
  end loop;
end $$;
