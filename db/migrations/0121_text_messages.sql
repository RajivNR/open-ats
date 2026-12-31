-- Text messages: SMS and WhatsApp to and from candidates.
--
-- An administrator connects Twilio (SMS and WhatsApp) or Meta's WhatsApp Cloud
-- API under Integrations → Text messages. Their secrets are sealed by the
-- application before they are stored, like mail passwords.
--
-- Nobody is texted without saying they may be: consent is a consent_record
-- with the purpose text_messages, ticked on the careers form or recorded by
-- the team when a candidate agrees some other way, and withdrawn by replying
-- STOP. Messages are queued here and sent by the worker; replies arrive by the
-- provider's webhook, signed, and land on the candidate's record with a
-- follow-up for whoever looks after the application.
--
-- WhatsApp only lets a business write freely within 24 hours of the person's
-- last message. Outside that window a message goes as the organization's
-- approved template, with the text as its one variable; without a template,
-- it is refused before sending and says why.

alter type consent_purpose add value if not exists 'text_messages';

create table text_message_setting (
  org_id                  uuid primary key references organization(id) on delete cascade,
  provider                text not null check (provider in ('twilio', 'meta')),
  sms_enabled             boolean not null default false,
  whatsapp_enabled        boolean not null default false,
  -- Numbers written without a country code are taken to be in this one.
  default_country_code    text not null default '+91' check (default_country_code ~ '^\+[0-9]{1,4}$'),
  twilio_account_sid      text check (twilio_account_sid is null or twilio_account_sid ~ '^AC[0-9a-fA-F]{32}$'),
  twilio_token_sealed     text,
  twilio_sms_from         text check (twilio_sms_from is null or twilio_sms_from ~ '^(\+[0-9]{6,15}|MG[0-9a-fA-F]{32})$'),
  twilio_whatsapp_from    text check (twilio_whatsapp_from is null or twilio_whatsapp_from ~ '^\+[0-9]{6,15}$'),
  -- An approved Content Template whose body is one variable, {{1}}.
  twilio_content_sid      text check (twilio_content_sid is null or twilio_content_sid ~ '^HX[0-9a-fA-F]{32}$'),
  meta_phone_number_id    text check (meta_phone_number_id is null or meta_phone_number_id ~ '^[0-9]{5,30}$'),
  meta_token_sealed       text,
  meta_app_secret_sealed  text,
  meta_verify_token       text check (meta_verify_token is null or length(meta_verify_token) between 16 and 100),
  meta_template_name      text check (meta_template_name is null or (meta_template_name ~ '^[a-z0-9_]+$' and length(meta_template_name) <= 512)),
  meta_template_language  text check (meta_template_language is null or meta_template_language ~ '^[a-z]{2,3}(_[A-Z]{2})?$'),
  -- The last part of the address replies arrive at; it says whose they are.
  inbound_key             text not null unique check (length(inbound_key) between 20 and 64),
  status                  text not null default 'ok' check (status in ('ok', 'error')),
  last_error              text check (last_error is null or length(last_error) <= 300),
  updated_by              uuid references app_user(id) on delete set null,
  updated_at              timestamptz not null default now()
);
create trigger text_message_setting_updated_at before update on text_message_setting
  for each row execute function set_updated_at();

create table text_message (
  id                  uuid primary key default uuid_generate_v7(),
  org_id              uuid not null references organization(id) on delete cascade,
  candidate_id        uuid not null references candidate(id) on delete cascade,
  application_id      uuid references application(id) on delete set null,
  direction           text not null check (direction in ('out', 'in')),
  channel             text not null check (channel in ('sms', 'whatsapp')),
  phone               text not null check (phone ~ '^\+[0-9]{6,15}$'),
  body                text check (body is null or length(body) <= 1600),
  status              text not null check (status in ('queued', 'sending', 'sent', 'failed', 'received')),
  provider_message_id text check (provider_message_id is null or length(provider_message_id) <= 200),
  -- Sent as the approved WhatsApp template, because the 24-hour window was shut.
  as_template         boolean not null default false,
  error               text check (error is null or length(error) <= 500),
  attempts            integer not null default 0,
  next_attempt_at     timestamptz not null default now(),
  sent_by             uuid references app_user(id) on delete set null,
  created_at          timestamptz not null default now(),
  sent_at             timestamptz
);
create index on text_message (candidate_id, created_at);
create index on text_message (next_attempt_at) where status in ('queued', 'sending');
create index on text_message (org_id, phone, created_at) where direction = 'in';

alter table text_message_setting enable row level security;
alter table text_message_setting force row level security;
create policy tenant_isolation on text_message_setting
  using (org_id = current_org_id()) with check (org_id = current_org_id());
create policy text_setting_admin on text_message_setting as restrictive
  using (is_org_admin()) with check (is_org_admin());

alter table text_message enable row level security;
alter table text_message force row level security;
create policy tenant_isolation on text_message
  using (org_id = current_org_id()) with check (org_id = current_org_id());
create policy text_message_candidate on text_message as restrictive for select
  using (can_access_candidate(candidate_id));
create policy text_message_write on text_message as restrictive for insert
  with check (direction = 'out' and sent_by = current_user_id()
              and can_access_candidate(candidate_id, true));

grant select, insert, update, delete on text_message_setting to ats_app;
grant select, insert on text_message to ats_app;

create trigger product_audit after insert on text_message
  for each row execute function audit_product_change();

-- Whether a candidate may be texted now: their latest word on it was yes.
-- plpgsql, not sql: a sql body is checked now, and the new enum value cannot
-- be used in the transaction that added it.
create function text_consent(p_candidate uuid)
returns table (granted boolean, captured_via text, occurred_at timestamptz)
language plpgsql stable security definer set search_path = public, pg_temp as $$
begin
  return query
  select r.granted, r.captured_via, r.occurred_at
    from consent_record r
   where r.candidate_id = any(candidate_family(p_candidate))
     and r.org_id = current_org_id() and r.purpose = 'text_messages'
   order by r.occurred_at desc, r.id desc
   limit 1;
end $$;

-- The team records a candidate's yes or no, given some other way than the form.
create function record_text_consent(p_candidate uuid, p_granted boolean, p_how text)
returns void language plpgsql security definer set search_path = public, pg_temp as $$
begin
  if current_user_id() is null or not can_access_candidate(p_candidate, true) then
    raise exception 'You cannot change this candidate' using errcode = 'insufficient_privilege';
  end if;
  insert into consent_record (org_id, candidate_id, purpose, granted, captured_via, evidence)
  values (current_org_id(), canonical_candidate(p_candidate), 'text_messages', p_granted,
          'recorded by the team',
          jsonb_build_object('recorded_by', current_user_id(), 'how', left(btrim(p_how), 300)));
end $$;

-- The careers form's tick, recorded with the application it came with.
create function careers_text_consent(p_org uuid, p_candidate uuid, p_ip inet)
returns void language plpgsql security definer set search_path = public, pg_temp as $$
begin
  if not exists (select 1 from text_message_setting s
                  where s.org_id = p_org and (s.sms_enabled or s.whatsapp_enabled)) then
    return;
  end if;
  insert into consent_record (org_id, candidate_id, purpose, granted, captured_via, ip_address)
  values (p_org, p_candidate, 'text_messages', true, 'careers form', p_ip);
end $$;

-- What the careers form and the profile need to know, without the secrets.
create function texting_options(p_org uuid)
returns table (sms boolean, whatsapp boolean)
language sql stable security definer set search_path = public, pg_temp as $$
  select coalesce(s.sms_enabled, false), coalesce(s.whatsapp_enabled, false)
    from (select 1) one left join text_message_setting s on s.org_id = p_org;
$$;

-- ---------------------------------------------------------------------------
-- The worker's side
-- ---------------------------------------------------------------------------

create function claim_text_messages(p_limit integer default 50)
returns table (
  id uuid, org_id uuid, channel text, phone text, body text, provider text,
  twilio_account_sid text, twilio_token_sealed text, twilio_sms_from text,
  twilio_whatsapp_from text, twilio_content_sid text, meta_phone_number_id text,
  meta_token_sealed text, meta_template_name text, meta_template_language text,
  window_open boolean
)
language sql security definer set search_path = public, pg_temp as $$
  with due as (
    select m.id from text_message m
     where m.direction = 'out'
       and (m.status = 'queued' and m.next_attempt_at <= now()
            or m.status = 'sending' and m.next_attempt_at < now() - interval '5 minutes')
     order by m.next_attempt_at, m.id
     limit greatest(1, least(p_limit, 200))
     for update skip locked
  ), taken as (
    update text_message m set status = 'sending', attempts = m.attempts + 1,
      next_attempt_at = now()
      from due where m.id = due.id
    returning m.*
  )
  select t.id, t.org_id, t.channel, t.phone, t.body, s.provider,
         s.twilio_account_sid, s.twilio_token_sealed, s.twilio_sms_from,
         s.twilio_whatsapp_from, s.twilio_content_sid, s.meta_phone_number_id,
         s.meta_token_sealed, s.meta_template_name, s.meta_template_language,
         exists (select 1 from text_message r
                  where r.org_id = t.org_id and r.phone = t.phone and r.direction = 'in'
                    and r.channel = 'whatsapp' and r.created_at > now() - interval '24 hours')
    from taken t
    left join text_message_setting s on s.org_id = t.org_id;
$$;

create function finish_text_message(
  p_id uuid, p_ok boolean, p_provider_id text, p_error text, p_as_template boolean, p_retry boolean
) returns void language plpgsql security definer set search_path = public, pg_temp as $$
declare v_org uuid;
begin
  if p_ok then
    update text_message set status = 'sent', sent_at = now(), provider_message_id = p_provider_id,
      as_template = p_as_template, error = null
     where id = p_id returning org_id into v_org;
    update text_message_setting set status = 'ok', last_error = null
     where org_id = v_org and status <> 'ok';
    return;
  end if;
  update text_message set
    status = case when p_retry and attempts < 5 then 'queued' else 'failed' end,
    next_attempt_at = now() + least(attempts, 5) * interval '5 minutes',
    error = left(p_error, 500)
   where id = p_id returning org_id into v_org;
  update text_message_setting set status = 'error', last_error = left(p_error, 300)
   where org_id = v_org;
end $$;

-- ---------------------------------------------------------------------------
-- Replies, from the provider's webhook
-- ---------------------------------------------------------------------------

-- The settings a webhook needs to check its signature, found by its key.
create function text_inbound_setting(p_key text)
returns table (org_id uuid, provider text, twilio_token_sealed text,
               meta_app_secret_sealed text, meta_verify_token text)
language sql stable security definer set search_path = public, pg_temp as $$
  select s.org_id, s.provider, s.twilio_token_sealed, s.meta_app_secret_sealed, s.meta_verify_token
    from text_message_setting s where s.inbound_key = p_key;
$$;

-- A reply arrived. It belongs to whoever has that number; STOP withdraws consent.
create function text_inbound(
  p_org uuid, p_channel text, p_phone text, p_body text, p_provider_id text
) returns boolean language plpgsql security definer set search_path = public, pg_temp as $$
declare
  v_candidate uuid;
  v_app       uuid;
  v_digits    text := regexp_replace(p_phone, '[^0-9]', '', 'g');
  v_name      text;
begin
  if p_provider_id is not null and exists (
       select 1 from text_message where org_id = p_org and provider_message_id = p_provider_id) then
    return true;  -- The provider sent it twice.
  end if;
  -- The number as stored may lack its country code or carry spaces: match the
  -- last ten digits, most recent candidate first.
  select p.candidate_id into v_candidate
    from candidate_phone p join candidate c on c.id = p.candidate_id
   where p.org_id = p_org and c.redacted_at is null
     and right(regexp_replace(p.phone, '[^0-9]', '', 'g'), 10) = right(v_digits, 10)
   order by p.is_primary desc, p.created_at desc
   limit 1;
  if v_candidate is null then
    return false;
  end if;
  select a.id into v_app from application a
   where a.candidate_id = any(candidate_family(v_candidate)) and a.org_id = p_org
   order by (a.status = 'active') desc, a.applied_at desc limit 1;
  insert into text_message (org_id, candidate_id, application_id, direction, channel, phone,
                            body, status, provider_message_id)
  values (p_org, v_candidate, v_app, 'in', p_channel, '+' || v_digits, left(p_body, 1600),
          'received', left(p_provider_id, 200));
  if upper(btrim(coalesce(p_body, ''))) in ('STOP', 'STOPALL', 'UNSUBSCRIBE', 'CANCEL', 'END', 'QUIT') then
    insert into consent_record (org_id, candidate_id, purpose, granted, captured_via, evidence)
    values (p_org, v_candidate, 'text_messages', false, 'replied STOP',
            jsonb_build_object('channel', p_channel));
  elsif v_app is not null then
    select nullif(trim(concat_ws(' ', coalesce(c.preferred_name, c.first_name), c.last_name)), '')
      into v_name from candidate c where c.id = v_candidate;
    perform portal_follow_up(v_app, left(coalesce(v_name, 'A candidate') || ' replied by '
      || case p_channel when 'whatsapp' then 'WhatsApp' else 'text' end, 200));
  end if;
  return true;
end $$;

-- Erasure takes the messages with it.
create function text_messages_erased() returns trigger
language plpgsql security definer set search_path = public, pg_temp as $$
begin
  delete from text_message where candidate_id = new.id;
  return null;
end $$;
create trigger candidate_erase_text_messages after update of redacted_at on candidate
  for each row when (old.redacted_at is null and new.redacted_at is not null)
  execute function text_messages_erased();

do $$ declare f text; begin
  foreach f in array array[
    'text_consent(uuid)', 'record_text_consent(uuid, boolean, text)',
    'careers_text_consent(uuid, uuid, inet)', 'texting_options(uuid)',
    'claim_text_messages(integer)',
    'finish_text_message(uuid, boolean, text, text, boolean, boolean)',
    'text_inbound_setting(text)', 'text_inbound(uuid, text, text, text, text)'] loop
    execute format('revoke all on function %s from public', f);
    execute format('grant execute on function %s to ats_app', f);
  end loop;
end $$;
