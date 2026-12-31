-- 0063_offer_countersigning.sql
-- The employer's half of the signature, and a reminder for a letter nobody
-- has answered.
--
-- Until now a candidate's signature both signed the letter and accepted the
-- offer. Some organizations sign back before that is true: the candidate's
-- name is on the letter, but nobody is hired until someone on the employer's
-- side signs too. A template says whether its letters work that way.
--
-- When they do, the candidate's signature is recorded exactly as before, and
-- that is where it stops: no acceptance decision, and the offer stays extended.
-- Whoever sent the letter gets a follow-up, and their counter-signature writes
-- the acceptance in one transaction with the second signature. The fully
-- executed copy carries both names and one certificate.
--
-- The reminder is deliberately small: a letter whose time is running out earns
-- one message to the candidate, through the ordinary outbox so the team sees
-- it. It cannot carry the signing link, because only that link's hash was ever
-- stored, so it points at the candidate portal, where the letter is waiting.

alter table offer_letter_template
  add column requires_countersignature boolean not null default false;
comment on column offer_letter_template.requires_countersignature is
  'Letters from this template are executed only once someone on the employer''s side signs too.';

alter table offer_letter
  add column requires_countersignature boolean not null default false,
  add column countersigned_at            timestamptz,
  add column countersigned_by            uuid references app_user(id) on delete set null,
  add column countersigner_name          text
    check (countersigner_name is null or length(trim(countersigner_name)) between 1 and 200),
  add column countersigner_ip            inet,
  add column countersigner_user_agent    text,
  add column executed_document_key       text,
  add column executed_document_sha256    char(64),
  -- One reminder per letter, and when it went.
  add column reminded_at                 timestamptz,
  -- Stated as what must hold once it is counter-signed, rather than as a
  -- biconditional: the name is written first and the executed copy attached
  -- immediately afterwards, in the same transaction, exactly as the
  -- candidate's signature and their signed copy are.
  add constraint offer_letter_countersigned check (
    countersigned_at is null or (
      countersigner_name is not null and executed_document_key is not null
      and executed_document_sha256 is not null
      -- Only a letter the candidate has signed, and only where it was asked for.
      and requires_countersignature and status = 'signed'
    )
  );

create index on offer_letter (expires_at)
  where status = 'sent' and reminded_at is null;
create index on offer_letter (offer_id)
  where status = 'signed' and requires_countersignature and countersigned_at is null;

-- Whether a letter needs a counter-signature is settled before it is sent: it
-- is part of what the candidate signs, not something added afterwards.
create function offer_letter_countersignature_fixed() returns trigger
language plpgsql set search_path = public, pg_temp as $$
begin
  if new.requires_countersignature is distinct from old.requires_countersignature
     and old.status <> 'draft' then
    raise exception 'A letter that has been sent cannot change whether it is counter-signed'
      using errcode = 'restrict_violation';
  end if;
  return new;
end $$;
create trigger offer_letter_countersignature_fixed before update on offer_letter
  for each row execute function offer_letter_countersignature_fixed();

-- The team decides this on a draft; everything after it is the two signatures.
grant update (requires_countersignature, reminded_at) on offer_letter to ats_app;

-- ---------------------------------------------------------------------------
-- The candidate's signature, which may no longer be the end of it
-- ---------------------------------------------------------------------------

-- Replaces the version in 0053. The only change: where the letter is to be
-- counter-signed, the acceptance is not written yet, and whoever sent the
-- letter is told it is their turn.
create or replace function sign_offer_letter(
  p_token_hash text, p_signer_name text, p_document_sha256 text, p_ip inet, p_user_agent text
) returns table (letter_id uuid, org_id uuid, signed_at timestamptz, body text, sent_at timestamptz,
                 sent_to text, document_sha256 text, job_title text, organization_name text)
language plpgsql security definer set search_path = public, pg_temp as $$
declare v_letter offer_letter; v_offer offer; v_now timestamptz := now(); v_name text;
begin
  v_letter := offer_letter_open_for_answer(p_token_hash);
  if nullif(trim(p_signer_name), '') is null or length(trim(p_signer_name)) > 200 then
    raise exception 'Type your full name to sign' using errcode = 'check_violation';
  end if;
  if p_document_sha256 is distinct from v_letter.document_sha256 then
    raise exception 'The letter changed while you were reading it. Reload and read it again'
      using errcode = 'restrict_violation';
  end if;
  select * into v_offer from offer where id = v_letter.offer_id;

  if v_letter.requires_countersignature then
    -- The signature stands; the offer is not accepted until it is signed back.
    select nullif(trim(concat_ws(' ', c.first_name, c.last_name)), '') into v_name
      from application a join candidate c on c.id = canonical_candidate(a.candidate_id)
     where a.id = v_offer.application_id;
    if exists (select 1 from membership m
                where m.user_id = v_letter.sent_by and m.org_id = v_letter.org_id and m.is_active)
    then
      insert into follow_up_task (org_id, application_id, assignee_id, title, due_at)
      values (v_letter.org_id, v_offer.application_id, v_letter.sent_by,
              left('Counter-sign the offer letter ' || coalesce(v_name, 'the candidate')
                   || ' signed', 200), v_now);
    end if;
  else
    insert into decision (org_id, application_id, decision_type, note, actor_kind)
    values (v_letter.org_id, v_offer.application_id, 'offer_accept',
            'Signed the offer letter electronically as ' || trim(p_signer_name) || '.', 'candidate');
    update offer set status = 'accepted', decided_at = v_now, updated_at = v_now
     where id = v_offer.id;
  end if;

  -- The signed copy is attached by attach_signed_offer_letter in this transaction.
  update offer_letter
     set signer_name = trim(p_signer_name), signer_ip = p_ip,
         signer_user_agent = left(p_user_agent, 500)
   where id = v_letter.id;
  insert into audit_log (org_id, actor_kind, action, entity_type, entity_id, after, ip_address,
                         user_agent)
  values (v_letter.org_id, 'candidate', 'offer_letter_signed', 'offer', v_offer.id,
          jsonb_build_object('letter_id', v_letter.id, 'document_sha256', v_letter.document_sha256,
                             'signer_name', trim(p_signer_name),
                             'awaiting_countersignature', v_letter.requires_countersignature),
          p_ip, left(p_user_agent, 500));
  return query
    select v_letter.id, v_letter.org_id, v_now, v_letter.body, v_letter.sent_at, v_letter.sent_to,
           v_letter.document_sha256::text, j.title, o.name
      from application a join job j on j.id = a.job_id join organization o on o.id = a.org_id
     where a.id = v_offer.application_id;
end $$;

-- What the candidate is shown, now carrying whether the letter is waiting on
-- the employer. Dropped and recreated because its shape changes.
drop function offer_letter_for_token(text);
create function offer_letter_for_token(p_token_hash text)
returns table (letter_id uuid, org_id uuid, organization_name text, candidate_name text,
               job_title text, body text, status text, document_key text, document_sha256 text,
               expires_at timestamptz, signed_at timestamptz, signer_name text,
               signed_document_key text, declined_at timestamptz, base_salary numeric,
               currency text, pay_interval text, bonus numeric, equity text, start_date date,
               offer_status text, awaiting_countersignature boolean, countersigned_at timestamptz,
               countersigner_name text, executed_document_key text)
language sql stable security definer set search_path = public, pg_temp as $$
  select l.id, l.org_id, org.name, nullif(trim(concat_ws(' ', c.first_name, c.last_name)), ''),
         j.title, l.body, l.status::text, l.document_key, l.document_sha256, l.expires_at,
         l.signed_at, l.signer_name, l.signed_document_key, l.declined_at, o.base_salary,
         o.currency, o.pay_interval::text, o.bonus, o.equity, o.start_date, o.status::text,
         l.requires_countersignature and l.status = 'signed' and l.countersigned_at is null,
         l.countersigned_at, l.countersigner_name, l.executed_document_key
    from offer_letter l
    join offer o on o.id = l.offer_id
    join application a on a.id = o.application_id
    join candidate c on c.id = canonical_candidate(a.candidate_id)
    join job j on j.id = a.job_id
    join organization org on org.id = l.org_id
   where l.token_hash = p_token_hash and l.status in ('sent', 'signed', 'declined');
$$;
revoke all on function offer_letter_for_token(text) from public;
grant execute on function offer_letter_for_token(text) to ats_app;

-- ---------------------------------------------------------------------------
-- The employer's signature
-- ---------------------------------------------------------------------------

-- Signs back, and accepts the offer in the same transaction. Only someone who
-- manages the job may do it, and never the candidate: this function is the
-- only way the column is written.
create function countersign_offer_letter(
  p_letter uuid, p_signer_name text, p_document_sha256 text, p_ip inet, p_user_agent text
) returns table (letter_id uuid, org_id uuid, countersigned_at timestamptz, body text,
                 sent_at timestamptz, sent_to text, document_sha256 text, signer_name text,
                 signed_at timestamptz, signer_ip text, signer_user_agent text,
                 job_title text, organization_name text)
language plpgsql security definer set search_path = public, pg_temp as $$
declare v_letter offer_letter; v_offer offer; v_app application; v_now timestamptz := now();
begin
  select * into v_letter from offer_letter where id = p_letter for update;
  if not found then
    raise exception 'No such offer letter' using errcode = 'no_data_found';
  end if;
  select * into v_offer from offer where id = v_letter.offer_id for update;
  select * into v_app from application where id = v_offer.application_id;
  perform set_config('ats.org_id', v_letter.org_id::text, true);
  if current_user_id() is null or not can_manage_job(v_app.job_id) then
    raise exception 'You cannot sign for this job' using errcode = 'insufficient_privilege';
  end if;
  if not v_letter.requires_countersignature then
    raise exception 'This letter does not need a counter-signature'
      using errcode = 'restrict_violation';
  end if;
  if v_letter.status <> 'signed' then
    raise exception 'The candidate has not signed this letter yet'
      using errcode = 'restrict_violation';
  end if;
  if v_letter.countersigned_at is not null then
    raise exception 'This letter has already been counter-signed'
      using errcode = 'restrict_violation';
  end if;
  if nullif(trim(p_signer_name), '') is null or length(trim(p_signer_name)) > 200 then
    raise exception 'Type your full name to sign' using errcode = 'check_violation';
  end if;
  if p_document_sha256 is distinct from v_letter.signed_document_sha256 then
    raise exception 'The signed copy changed while you were reading it. Reload and read it again'
      using errcode = 'restrict_violation';
  end if;
  if v_offer.status <> 'extended' or v_app.status <> 'active' then
    raise exception 'This offer can no longer be accepted' using errcode = 'restrict_violation';
  end if;

  -- The acceptance the candidate's signature left waiting.
  insert into decision (org_id, application_id, decision_type, note, actor_kind, actor_user_id)
  values (v_letter.org_id, v_app.id, 'offer_accept',
          'Counter-signed by ' || trim(p_signer_name) || ', completing the signed offer letter.',
          'user', current_user_id());
  update offer set status = 'accepted', decided_at = v_now, updated_at = v_now where id = v_offer.id;
  update offer_letter
     set countersigner_name = trim(p_signer_name), countersigner_ip = p_ip,
         countersigner_user_agent = left(p_user_agent, 500), countersigned_by = current_user_id()
   where id = v_letter.id;
  update follow_up_task set completed_at = v_now, completed_by = current_user_id()
   where application_id = v_app.id and completed_at is null and title like 'Counter-sign the offer%';
  insert into audit_log (org_id, actor_kind, actor_user_id, action, entity_type, entity_id, after,
                         ip_address, user_agent)
  values (v_letter.org_id, 'user', current_user_id(), 'offer_letter_countersigned', 'offer',
          v_offer.id,
          jsonb_build_object('letter_id', v_letter.id, 'countersigner_name', trim(p_signer_name)),
          p_ip, left(p_user_agent, 500));

  return query
    select v_letter.id, v_letter.org_id, v_now, v_letter.body, v_letter.sent_at, v_letter.sent_to,
           v_letter.document_sha256::text, v_letter.signer_name, v_letter.signed_at,
           host(v_letter.signer_ip), v_letter.signer_user_agent, j.title, o.name
      from job j, organization o
     where j.id = v_app.job_id and o.id = v_letter.org_id;
end $$;

-- The executed copy, once the application has drawn it. Separate from the
-- signature for the same reason the candidate's signed copy is: the bytes are
-- built outside the database.
create function attach_executed_offer_letter(
  p_letter uuid, p_countersigned_at timestamptz, p_key text, p_sha256 text
) returns void language plpgsql security definer set search_path = public, pg_temp as $$
begin
  update offer_letter
     set countersigned_at = p_countersigned_at, executed_document_key = p_key,
         executed_document_sha256 = p_sha256
   where id = p_letter and status = 'signed' and countersigner_name is not null
     and countersigned_at is null;
  if not found then
    raise exception 'The letter was not waiting for its executed copy'
      using errcode = 'restrict_violation';
  end if;
end $$;

revoke all on function countersign_offer_letter(uuid, text, text, inet, text) from public;
revoke all on function attach_executed_offer_letter(uuid, timestamptz, text, text) from public;
grant execute on function countersign_offer_letter(uuid, text, text, inet, text) to ats_app;
grant execute on function attach_executed_offer_letter(uuid, timestamptz, text, text) to ats_app;

-- ---------------------------------------------------------------------------
-- Reminding a candidate a letter is waiting
-- ---------------------------------------------------------------------------

-- Off until an organization sets it: how many days before a letter's deadline
-- to send one reminder.
alter table organization add column offer_reminder_days integer
  check (offer_reminder_days between 1 and 30);
comment on column organization.offer_reminder_days is
  'Days before an offer letter expires to remind the candidate once. Null: no reminders.';

-- Letters that have earned their one reminder. The message itself is composed
-- by the application, which knows the public address the portal lives at.
create function offer_letters_due_reminder(p_limit integer)
returns table (letter_id uuid, org_id uuid, org_name text, org_slug text, application_id uuid,
               candidate_id uuid, candidate_first_name text, job_title text, sent_to text,
               sent_by uuid, expires_at timestamptz)
language sql stable security definer set search_path = public, pg_temp as $$
  select l.id, l.org_id, org.name, org.slug::text, a.id, c.id,
         coalesce(c.preferred_name, c.first_name), j.title, l.sent_to, l.sent_by, l.expires_at
    from offer_letter l
    join organization org on org.id = l.org_id
    join offer o on o.id = l.offer_id
    join application a on a.id = o.application_id
    join candidate c on c.id = canonical_candidate(a.candidate_id)
    join job j on j.id = a.job_id
   where l.status = 'sent'
     and l.reminded_at is null
     and l.sent_to is not null
     and org.offer_reminder_days is not null
     and l.expires_at > now()
     and l.expires_at <= now() + make_interval(days => org.offer_reminder_days)
     -- Still worth reminding about: the offer is live and the person is still here.
     and o.status = 'extended'
     and a.status = 'active'
     and c.redacted_at is null
     and (o.expires_at is null or o.expires_at > now())
     and l.sent_by is not null
     and exists (select 1 from membership m
                  where m.user_id = l.sent_by and m.org_id = l.org_id and m.is_active)
     and coalesce((select cr.granted from consent_record cr
                    where cr.candidate_id = any(candidate_family(c.id))
                      and cr.purpose = 'application_processing'
                    order by cr.occurred_at desc, cr.id desc limit 1), true)
   order by l.expires_at
   limit p_limit;
$$;

-- Marks the reminder as sent. Claimed before the message is queued, so a
-- failure part way through costs the reminder rather than repeating it.
create function claim_offer_letter_reminder(p_letter uuid) returns boolean
language plpgsql security definer set search_path = public, pg_temp as $$
begin
  update offer_letter set reminded_at = now()
   where id = p_letter and status = 'sent' and reminded_at is null;
  return found;
end $$;

revoke all on function offer_letters_due_reminder(integer) from public;
revoke all on function claim_offer_letter_reminder(uuid) from public;
grant execute on function offer_letters_due_reminder(integer) to ats_app;
grant execute on function claim_offer_letter_reminder(uuid) to ats_app;

-- ---------------------------------------------------------------------------
-- Privacy
-- ---------------------------------------------------------------------------

-- An access export already lists the letters sent and how each was answered;
-- it should say when the employer signed back, since that is what completed it.
alter function candidate_export(uuid) rename to candidate_export_before_countersigning;
revoke all on function candidate_export_before_countersigning(uuid) from public, ats_app;

create function candidate_export(p_candidate uuid) returns jsonb
language plpgsql stable security definer set search_path = public, pg_temp as $$
declare v_base jsonb := candidate_export_before_countersigning(p_candidate);
begin
  return v_base || jsonb_build_object('offer_countersignatures', coalesce((
    select jsonb_agg(jsonb_build_object(
             'job_title', j.title, 'countersigned_at', l.countersigned_at,
             'countersigned_by', l.countersigner_name)
           order by l.countersigned_at)
      from offer_letter l
      join offer o on o.id = l.offer_id
      join application a on a.id = o.application_id
      join job j on j.id = a.job_id
     where a.candidate_id = any(candidate_family(p_candidate))
       and l.countersigned_at is not null), '[]'::jsonb));
end $$;
revoke all on function candidate_export(uuid) from public;
grant execute on function candidate_export(uuid) to ats_app;

comment on column offer_letter.requires_countersignature is
  'Copied from the template when the letter is prepared, fixed once it is sent.';
comment on column offer_letter.countersigned_at is
  'When the employer signed back. Until then a letter that needs it is signed but not executed.';
