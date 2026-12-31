-- Slack and Microsoft Teams channels that hear what happens in hiring.
--
-- An administrator adds a channel's incoming webhook address (Slack) or
-- Workflows webhook address (Teams) and picks events from the same list as
-- webhooks (0044). The address lets anyone post to the channel, so the
-- application seals it before storing it, as it does mail passwords; only a
-- short hint is kept in the clear for the list.
--
-- Messages are queued by the same database function that queues webhook
-- events, in the transaction that recorded the change, and sent by the worker.
-- Like webhook payloads, a queued message holds identifiers only. The worker
-- writes the words at send time, and puts a candidate's name in them only when
-- the channel was set to, because a chat channel is often wider than the
-- people who may see that candidate in ATS.

create table chat_channel (
  id            uuid primary key default uuid_generate_v7(),
  org_id        uuid not null references organization(id) on delete cascade,
  kind          text not null check (kind in ('slack', 'teams')),
  name          text not null check (length(name) between 1 and 100),
  url_sealed    text not null,
  url_hint      text not null check (length(url_hint) <= 120),
  events        text[] not null check (cardinality(events) between 1 and 20),
  include_names boolean not null default false,
  is_active     boolean not null default true,
  created_by    uuid references app_user(id) on delete set null,
  created_at    timestamptz not null default now(),
  updated_at    timestamptz not null default now()
);
create trigger chat_channel_updated_at before update on chat_channel
  for each row execute function set_updated_at();

create table chat_delivery (
  id               uuid primary key default uuid_generate_v7(),
  org_id           uuid not null references organization(id) on delete cascade,
  channel_id       uuid not null references chat_channel(id) on delete cascade,
  event_id         uuid not null,
  event_type       text not null,
  data             jsonb not null,
  status           webhook_delivery_status not null default 'pending',
  attempts         integer not null default 0,
  next_attempt_at  timestamptz not null default now(),
  last_attempt_at  timestamptz,
  last_status_code integer,
  last_error       text,
  delivered_at     timestamptz,
  created_at       timestamptz not null default now(),
  unique (channel_id, event_id)
);
create index on chat_delivery (next_attempt_at) where status in ('pending', 'sending');
create index on chat_delivery (channel_id, created_at desc);

do $$ declare t text; begin
  foreach t in array array['chat_channel', 'chat_delivery'] loop
    execute format('alter table %I enable row level security', t);
    execute format('alter table %I force row level security', t);
    execute format('create policy tenant_isolation on %I using (org_id = current_org_id())'
                   ' with check (org_id = current_org_id())', t);
    execute format('create policy chat_admin on %I as restrictive'
                   ' using (is_org_admin()) with check (is_org_admin())', t);
  end loop;
end $$;
grant select, insert, update, delete on chat_channel to ats_app;
grant select on chat_delivery to ats_app;

-- One event, queued for every webhook endpoint and every chat channel that
-- wants it. A ping (p_endpoint) goes to that one webhook only.
create or replace function webhook_emit(p_org uuid, p_type text, p_data jsonb,
                                        p_occurred_at timestamptz, p_endpoint uuid default null)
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
  if p_endpoint is null then
    insert into chat_delivery (org_id, channel_id, event_id, event_type, data)
    select p_org, c.id, v_event, p_type, p_data
      from chat_channel c
     where c.org_id = p_org and c.is_active and p_type = any(c.events);
  end if;
  return n;
end $$;

-- Decisions emit only when someone is listening. A chat channel now counts.
create or replace function webhook_decision_event() returns trigger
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
  if v_type is null or (
       not exists (select 1 from webhook_endpoint e
                    where e.org_id = new.org_id and e.is_active and v_type = any(e.events))
       and not exists (select 1 from chat_channel c
                        where c.org_id = new.org_id and c.is_active and v_type = any(c.events))) then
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

-- A message to check a channel works, from its settings.
create function chat_test(p_channel uuid) returns void
language plpgsql security definer set search_path = public, pg_temp as $$
begin
  if not is_org_admin() then
    raise exception 'Only an owner or administrator can test chat channels'
      using errcode = 'insufficient_privilege';
  end if;
  insert into chat_delivery (org_id, channel_id, event_id, event_type, data)
  select c.org_id, c.id, uuid_generate_v7(), 'test', '{}'::jsonb
    from chat_channel c
   where c.id = p_channel and c.org_id = current_org_id();
  if not found then
    raise exception 'chat channel % does not exist', p_channel using errcode = 'no_data_found';
  end if;
end $$;

-- Delivery, for the worker, on the same schedule as webhooks: a row left
-- 'sending' by a crash is tried again after five minutes, retries back off to
-- a day apart, and after eight attempts the message is failed.
create function claim_chat_deliveries(p_limit integer default 50)
returns table (id uuid, org_id uuid, kind text, url_sealed text, include_names boolean,
               event_type text, data jsonb, attempts integer)
language sql security definer set search_path = public, pg_temp as $$
  update chat_delivery d
     set status = 'sending', attempts = d.attempts + 1, last_attempt_at = now()
    from chat_channel c
   where c.id = d.channel_id
     and d.id in (
       select x.id from chat_delivery x
         join chat_channel y on y.id = x.channel_id and y.is_active
        where (x.status = 'pending' and x.next_attempt_at <= now())
           or (x.status = 'sending' and x.last_attempt_at < now() - interval '5 minutes')
        order by x.next_attempt_at, x.id
        limit greatest(1, least(p_limit, 500))
        for update of x skip locked)
  returning d.id, d.org_id, c.kind, c.url_sealed, c.include_names, d.event_type, d.data, d.attempts;
$$;

create function finish_chat_delivery(p_delivery uuid, p_ok boolean, p_status integer, p_error text)
returns void language sql security definer set search_path = public, pg_temp as $$
  update chat_delivery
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

-- What the worker needs to write a message, read across the organization's
-- rows without a member's access: the job's title, and the candidate's name
-- only for a channel that shows names and a person not erased.
create function chat_message_context(p_org uuid, p_job uuid, p_candidate uuid, p_names boolean)
returns table (job_title text, candidate_name text)
language sql stable security definer set search_path = public, pg_temp as $$
  select (select j.title from job j where j.id = p_job and j.org_id = p_org),
         case when p_names then (
           select nullif(trim(concat_ws(' ', c.first_name, c.last_name)), '')
             from candidate c
            where c.id = p_candidate and c.org_id = p_org and c.redacted_at is null)
         end;
$$;

revoke all on function chat_test(uuid), claim_chat_deliveries(integer),
  finish_chat_delivery(uuid, boolean, integer, text),
  chat_message_context(uuid, uuid, uuid, boolean) from public;
grant execute on function chat_test(uuid), claim_chat_deliveries(integer),
  finish_chat_delivery(uuid, boolean, integer, text),
  chat_message_context(uuid, uuid, uuid, boolean) to ats_app;
