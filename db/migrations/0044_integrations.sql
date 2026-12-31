-- 0044_integrations.sql
-- API keys for integrations, and webhooks announcing what happens in the pipeline.
--
-- A key acts through a service identity: a user row that cannot sign in, with
-- an administrator membership, so every row-level policy applies to it exactly
-- as written and everything it changes is attributed. Which endpoints a key may
-- call is decided in the application, which refuses administration outright.
--
-- Webhook events are written by triggers in the same transaction as the
-- decision that causes them: a decision that rolls back announces nothing, and
-- one that commits is never lost to a crash between the two.

alter table app_user add column is_service boolean not null default false;

create type api_key_access as enum ('read_only', 'read_write');

create table api_key (
  id              uuid primary key default uuid_generate_v7(),
  org_id          uuid not null references organization(id) on delete cascade,
  name            text not null check (length(trim(name)) between 1 and 100),
  -- Shown in lists so a key can be recognized; never enough to use it.
  prefix          text not null,
  token_hash      char(64) not null unique,
  access          api_key_access not null default 'read_only',
  service_user_id uuid not null unique references app_user(id) on delete restrict,
  created_by      uuid references app_user(id) on delete set null,
  created_at      timestamptz not null default now(),
  expires_at      timestamptz,
  last_used_at    timestamptz,
  revoked_at      timestamptz,
  revoked_by      uuid references app_user(id) on delete set null,
  unique (org_id, name)
);

alter table api_key enable row level security;
alter table api_key force row level security;
create policy tenant_isolation on api_key using (org_id = current_org_id()) with check (org_id = current_org_id());
create policy api_key_admin on api_key as restrictive using (is_org_admin()) with check (is_org_admin());
grant select on api_key to ats_app;

-- Issuing is one act: the service identity, its membership and the key.
create function issue_api_key(p_name text, p_access api_key_access, p_token_hash char(64),
                              p_prefix text, p_expires_at timestamptz)
returns uuid language plpgsql security definer set search_path = public, pg_temp as $$
declare
  v_user uuid;
  v_key  uuid := uuid_generate_v7();
begin
  if not is_org_admin() then
    raise exception 'Only an owner or administrator can issue API keys'
      using errcode = 'insufficient_privilege';
  end if;
  if exists (select 1 from api_key where org_id = current_org_id() and name = trim(p_name)) then
    raise exception 'api_key_name_taken' using errcode = 'unique_violation';
  end if;
  insert into app_user (email, full_name, is_service)
  values ('api-key-' || v_key || '@keys.invalid', 'API key: ' || trim(p_name), true)
  returning id into v_user;
  insert into membership (org_id, user_id, role, can_view_eeo)
  values (current_org_id(), v_user, 'admin', false);
  insert into api_key (id, org_id, name, prefix, token_hash, access, service_user_id,
                       created_by, expires_at)
  values (v_key, current_org_id(), trim(p_name), p_prefix, p_token_hash, p_access, v_user,
          current_user_id(), p_expires_at);
  return v_key;
end $$;

create function revoke_api_key(p_key uuid) returns boolean
language plpgsql security definer set search_path = public, pg_temp as $$
declare
  v_user uuid;
begin
  if not is_org_admin() then
    raise exception 'Only an owner or administrator can revoke API keys'
      using errcode = 'insufficient_privilege';
  end if;
  update api_key set revoked_at = now(), revoked_by = current_user_id()
   where id = p_key and org_id = current_org_id() and revoked_at is null
  returning service_user_id into v_user;
  if v_user is null then return false; end if;
  update membership set is_active = false where user_id = v_user and org_id = current_org_id();
  return true;
end $$;

-- Resolving a key happens before there is a tenant, like resolving a session.
create function auth_api_key(p_hash char(64))
returns table (key_id uuid, org_id uuid, user_id uuid, name text, access api_key_access,
               expires_at timestamptz, revoked_at timestamptz, member_active boolean)
language sql stable security definer set search_path = public, pg_temp as $$
  select k.id, k.org_id, k.service_user_id, k.name, k.access, k.expires_at, k.revoked_at,
         coalesce(m.is_active, false)
    from api_key k
    left join membership m on m.user_id = k.service_user_id and m.org_id = k.org_id
   where k.token_hash = p_hash;
$$;

create function touch_api_key(p_key uuid) returns void
language sql security definer set search_path = public, pg_temp as $$
  update api_key set last_used_at = now()
   where id = p_key and (last_used_at is null or last_used_at < now() - interval '1 minute');
$$;

revoke all on function issue_api_key(text, api_key_access, char, text, timestamptz),
  revoke_api_key(uuid), auth_api_key(char), touch_api_key(uuid) from public;
grant execute on function issue_api_key(text, api_key_access, char, text, timestamptz),
  revoke_api_key(uuid), auth_api_key(char), touch_api_key(uuid) to ats_app;

-- A service identity is never a person to assign, invite or manage.
create policy membership_not_service_update on membership as restrictive for update
  using (not exists (select 1 from app_user u where u.id = user_id and u.is_service));

-- ---------------------------------------------------------------------------
-- Webhooks
-- ---------------------------------------------------------------------------

create table webhook_endpoint (
  id          uuid primary key default uuid_generate_v7(),
  org_id      uuid not null references organization(id) on delete cascade,
  url         text not null check (url ~ '^https?://' and length(url) <= 2000),
  description text check (description is null or length(description) <= 500),
  -- Event types this endpoint receives. 'ping' is always deliverable on request.
  events      text[] not null check (cardinality(events) between 1 and 50),
  -- The HMAC key receivers verify signatures with. It has to be recoverable to
  -- sign, so it is stored; it is shown in full only when created or rotated.
  secret      text not null,
  is_active   boolean not null default true,
  created_by  uuid references app_user(id) on delete set null,
  created_at  timestamptz not null default now(),
  updated_at  timestamptz not null default now()
);

create trigger webhook_endpoint_updated_at before update on webhook_endpoint
  for each row execute function set_updated_at();

create type webhook_delivery_status as enum ('pending', 'sending', 'delivered', 'failed');

create table webhook_delivery (
  id              uuid primary key default uuid_generate_v7(),
  org_id          uuid not null references organization(id) on delete cascade,
  endpoint_id     uuid not null references webhook_endpoint(id) on delete cascade,
  event_id        uuid not null,
  event_type      text not null,
  payload         jsonb not null,
  status          webhook_delivery_status not null default 'pending',
  attempts        integer not null default 0,
  next_attempt_at timestamptz not null default now(),
  last_attempt_at timestamptz,
  last_status_code integer,
  last_error      text,
  delivered_at    timestamptz,
  created_at      timestamptz not null default now(),
  unique (endpoint_id, event_id)
);
create index on webhook_delivery (next_attempt_at) where status in ('pending', 'sending');
create index on webhook_delivery (endpoint_id, created_at desc);

do $$ declare t text; begin
  foreach t in array array['webhook_endpoint', 'webhook_delivery'] loop
    execute format('alter table %I enable row level security', t);
    execute format('alter table %I force row level security', t);
    execute format('create policy tenant_isolation on %I using (org_id = current_org_id())'
                   ' with check (org_id = current_org_id())', t);
    execute format('create policy webhook_admin on %I as restrictive'
                   ' using (is_org_admin()) with check (is_org_admin())', t);
  end loop;
end $$;
grant select, insert, update on webhook_endpoint to ats_app;
grant select on webhook_delivery to ats_app;

-- Enqueue one event for every active endpoint of the organization that wants it.
create function webhook_emit(p_org uuid, p_type text, p_data jsonb, p_occurred_at timestamptz,
                             p_endpoint uuid default null)
returns integer language plpgsql security definer set search_path = public, pg_temp as $$
declare
  v_event uuid := uuid_generate_v7();
  n integer;
begin
  insert into webhook_delivery (org_id, endpoint_id, event_id, event_type, payload)
  select p_org, e.id, v_event, p_type,
         jsonb_build_object('id', v_event, 'type', p_type, 'created_at', p_occurred_at,
                            'organization_id', p_org, 'data', p_data)
    from webhook_endpoint e
   where e.org_id = p_org and e.is_active
     and (p_endpoint is null and p_type = any(e.events) or e.id = p_endpoint);
  get diagnostics n = row_count;
  return n;
end $$;
revoke all on function webhook_emit(uuid, text, jsonb, timestamptz, uuid) from public;

-- Decisions are the pipeline's facts, so they are the source of its events.
-- Payloads carry identifiers and the shape of what happened, never names or
-- contact details: a receiver that needs those fetches them with an API key,
-- which keeps personal data behind access control and out of other systems' logs.
create function webhook_decision_event() returns trigger
language plpgsql security definer set search_path = public, pg_temp as $$
declare
  v_type text;
  a application;
begin
  v_type := case new.decision_type
    when 'apply' then 'application.created'
    when 'advance' then 'application.stage_changed'
    when 'reject' then 'application.rejected'
    when 'withdraw' then 'application.withdrawn'
    when 'hold' then 'application.on_hold'
    when 'resume' then 'application.resumed'
    when 'reopen' then 'application.reopened'
    when 'hire' then 'application.hired'
    when 'offer_extend' then 'offer.extended'
    when 'offer_accept' then 'offer.accepted'
    when 'offer_decline' then 'offer.declined'
  end;
  if v_type is null or not exists (
       select 1 from webhook_endpoint e
        where e.org_id = new.org_id and e.is_active and v_type = any(e.events)) then
    return null;
  end if;
  select * into a from application where id = new.application_id;
  perform webhook_emit(new.org_id, v_type, jsonb_build_object(
    'decision_id', new.id,
    'application_id', new.application_id,
    'candidate_id', coalesce((select m.winner_id from candidate_merge m where m.loser_id = a.candidate_id),
                             a.candidate_id),
    'job_id', a.job_id,
    'status', a.status,
    'from_stage', (select jsonb_build_object('id', s.id, 'name', s.name, 'kind', s.kind)
                     from job_stage s where s.id = new.from_stage_id),
    'to_stage', (select jsonb_build_object('id', s.id, 'name', s.name, 'kind', s.kind)
                   from job_stage s where s.id = new.to_stage_id),
    'reason_code', (select rc.code from reason_code rc where rc.id = new.reason_code_id),
    'automated', new.is_automated
  ), new.occurred_at);
  return null;
end $$;
revoke all on function webhook_decision_event() from public;

create trigger decision_webhook after insert on decision
  for each row execute function webhook_decision_event();

-- Erasure is announced so connected systems can erase their copies too.
create function webhook_erasure_event() returns trigger
language plpgsql security definer set search_path = public, pg_temp as $$
begin
  if new.action = 'erase' and new.entity_type = 'candidate' then
    perform webhook_emit(new.org_id, 'candidate.erased',
      jsonb_build_object('candidate_id', new.entity_id,
                         'reason', new.after ->> 'reason'), new.occurred_at);
  end if;
  return null;
end $$;
revoke all on function webhook_erasure_event() from public;

create trigger audit_webhook_erasure after insert on audit_log
  for each row execute function webhook_erasure_event();

-- An administrator's test event, to one endpoint.
create function webhook_ping(p_endpoint uuid) returns integer
language plpgsql security definer set search_path = public, pg_temp as $$
begin
  if not is_org_admin() then
    raise exception 'Only an owner or administrator can test webhooks'
      using errcode = 'insufficient_privilege';
  end if;
  if not exists (select 1 from webhook_endpoint where id = p_endpoint and org_id = current_org_id()) then
    raise exception 'webhook endpoint % does not exist', p_endpoint using errcode = 'no_data_found';
  end if;
  return webhook_emit(current_org_id(), 'ping', jsonb_build_object('message', 'Test event from ATS'),
                      now(), p_endpoint);
end $$;
revoke all on function webhook_ping(uuid) from public;
grant execute on function webhook_ping(uuid) to ats_app;

-- Delivery, for the worker. A row left 'sending' by a crash is picked up again
-- after five minutes, as a further attempt.
create function claim_webhook_deliveries(p_limit integer default 50)
returns table (id uuid, url text, secret text, event_type text, event_id uuid, payload jsonb,
               attempts integer)
language sql security definer set search_path = public, pg_temp as $$
  update webhook_delivery d
     set status = 'sending', attempts = d.attempts + 1, last_attempt_at = now()
    from webhook_endpoint e
   where e.id = d.endpoint_id
     and d.id in (
       select x.id from webhook_delivery x
         join webhook_endpoint y on y.id = x.endpoint_id and y.is_active
        where (x.status = 'pending' and x.next_attempt_at <= now())
           or (x.status = 'sending' and x.last_attempt_at < now() - interval '5 minutes')
        order by x.next_attempt_at, x.id
        limit greatest(1, least(p_limit, 500))
        for update of x skip locked)
  returning d.id, e.url, e.secret, d.event_type, d.event_id, d.payload, d.attempts;
$$;

-- Retries back off to a day apart; after eight attempts a delivery is failed
-- and stays in the log for an administrator to retry.
create function finish_webhook_delivery(p_delivery uuid, p_ok boolean, p_status integer, p_error text)
returns void language sql security definer set search_path = public, pg_temp as $$
  update webhook_delivery
     set status = case when p_ok then 'delivered'::webhook_delivery_status
                       when attempts >= 8 then 'failed'::webhook_delivery_status
                       else 'pending'::webhook_delivery_status end,
         delivered_at = case when p_ok then now() end,
         last_status_code = p_status,
         last_error = case when p_ok then null else left(p_error, 500) end,
         next_attempt_at = case when p_ok or attempts >= 8 then next_attempt_at
           else now() + (array[interval '1 minute', interval '5 minutes', interval '30 minutes',
                               interval '2 hours', interval '6 hours', interval '12 hours',
                               interval '24 hours'])[least(attempts, 7)] end
   where id = p_delivery and status = 'sending';
$$;

create function retry_webhook_delivery(p_delivery uuid) returns boolean
language plpgsql security definer set search_path = public, pg_temp as $$
begin
  if not is_org_admin() then
    raise exception 'Only an owner or administrator can retry webhooks'
      using errcode = 'insufficient_privilege';
  end if;
  update webhook_delivery set status = 'pending', attempts = 0, next_attempt_at = now()
   where id = p_delivery and org_id = current_org_id() and status = 'failed';
  return found;
end $$;

revoke all on function claim_webhook_deliveries(integer), finish_webhook_delivery(uuid, boolean, integer, text),
  retry_webhook_delivery(uuid) from public;
grant execute on function claim_webhook_deliveries(integer), finish_webhook_delivery(uuid, boolean, integer, text),
  retry_webhook_delivery(uuid) to ats_app;
