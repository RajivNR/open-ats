-- 0053_offer_letters.sql
-- Offer letters from templates, and signing them electronically.
--
-- Administrators keep letter templates. Whoever manages a job prepares a letter
-- for an offer, checks the wording, and sends it once the offer is approved.
-- Sending freezes the letter as a PDF and records its SHA-256; the candidate
-- receives a private link. Signing is a simple electronic signature: the
-- candidate reads the letter, types their name and confirms their intent, and
-- the database records what they signed (the document hash), when, and from
-- which address and browser, in the same transaction as the acceptance.
--
-- The link is a bearer secret. Only its SHA-256 is stored, it expires, and it
-- stops working when the letter is voided.

create table offer_letter_template (
  id         uuid primary key default uuid_generate_v7(),
  org_id     uuid not null references organization(id) on delete cascade,
  name       text not null check (length(trim(name)) between 1 and 120),
  body       text not null check (length(body) between 1 and 20000),
  is_active  boolean not null default true,
  created_by uuid references app_user(id) on delete set null,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique (org_id, name)
);
create trigger offer_letter_template_updated_at before update on offer_letter_template
  for each row execute function set_updated_at();

alter table offer_letter_template enable row level security;
alter table offer_letter_template force row level security;
create policy tenant_isolation on offer_letter_template
  using (org_id = current_org_id()) with check (org_id = current_org_id());
create policy offer_letter_template_admin_insert on offer_letter_template as restrictive
  for insert with check (is_org_admin());
create policy offer_letter_template_admin_update on offer_letter_template as restrictive
  for update using (is_org_admin()) with check (is_org_admin());
grant select, insert, update on offer_letter_template to ats_app;

create type offer_letter_status as enum ('draft', 'sent', 'signed', 'declined', 'void');

create table offer_letter (
  id                     uuid primary key default uuid_generate_v7(),
  org_id                 uuid not null references organization(id) on delete cascade,
  offer_id               uuid not null references offer(id) on delete cascade,
  template_id            uuid references offer_letter_template(id) on delete set null,
  -- The letter's text, placeholders already filled. Editable only as a draft.
  body                   text not null check (length(body) between 1 and 30000),
  status                 offer_letter_status not null default 'draft',
  created_by             uuid references app_user(id) on delete set null,
  created_at             timestamptz not null default now(),
  updated_at             timestamptz not null default now(),
  -- Set when sent: the frozen PDF, its hash, the link and when it stops working.
  document_key           text,
  document_sha256        char(64),
  sent_by                uuid references app_user(id) on delete set null,
  sent_at                timestamptz,
  sent_to                text,
  token_hash             char(64) unique,
  expires_at             timestamptz,
  viewed_at              timestamptz,
  -- The signature and its evidence.
  signed_at              timestamptz,
  signer_name            text check (signer_name is null or length(signer_name) between 1 and 200),
  signer_ip              inet,
  signer_user_agent      text,
  signed_document_key    text,
  signed_document_sha256 char(64),
  -- Or the candidate's decline.
  declined_at            timestamptz,
  decline_reason_code_id uuid references reason_code(id) on delete restrict,
  decline_note           text check (decline_note is null or length(decline_note) <= 2000),
  voided_at              timestamptz,
  void_reason            text,
  constraint offer_letter_sent check (
    status = 'draft' or (document_key is not null and document_sha256 is not null
                         and sent_at is not null and token_hash is not null and expires_at is not null)
    or (status = 'void' and sent_at is null)
  ),
  constraint offer_letter_signed check (
    (status = 'signed') = (signed_at is not null and signer_name is not null
                           and signed_document_key is not null and signed_document_sha256 is not null)
  ),
  constraint offer_letter_declined check ((status = 'declined') = (declined_at is not null)),
  constraint offer_letter_void check ((status = 'void') = (voided_at is not null))
);
-- One letter in play per offer; voided letters stay as history.
create unique index offer_letter_one_live on offer_letter (offer_id) where status <> 'void';
create trigger offer_letter_updated_at before update on offer_letter
  for each row execute function set_updated_at();

alter table offer_letter enable row level security;
alter table offer_letter force row level security;
create policy tenant_isolation on offer_letter
  using (org_id = current_org_id()) with check (org_id = current_org_id());
-- The same people as the offer itself: those who manage the job.
create policy offer_letter_scope on offer_letter as restrictive using (
  exists (select 1 from offer o join application a on a.id = o.application_id
           where o.id = offer_letter.offer_id and can_manage_job(a.job_id))
) with check (
  exists (select 1 from offer o join application a on a.id = o.application_id
           where o.id = offer_letter.offer_id and can_manage_job(a.job_id))
);
grant select, insert on offer_letter to ats_app;
-- The team edits drafts, sends and voids. Signing and declining are the
-- candidate's, through the functions below.
grant update (body, template_id, status, document_key, document_sha256, sent_by, sent_at, sent_to,
              token_hash, expires_at, voided_at, void_reason)
  on offer_letter to ats_app;

-- ---------------------------------------------------------------------------
-- The candidate's side, reached with the link and no account
-- ---------------------------------------------------------------------------

create function offer_letter_for_token(p_token_hash text)
returns table (letter_id uuid, org_id uuid, organization_name text, candidate_name text,
               job_title text, body text, status text, document_key text, document_sha256 text,
               expires_at timestamptz, signed_at timestamptz, signer_name text,
               signed_document_key text, declined_at timestamptz, base_salary numeric,
               currency text, pay_interval text, bonus numeric, equity text, start_date date,
               offer_status text)
language sql stable security definer set search_path = public, pg_temp as $$
  select l.id, l.org_id, org.name, nullif(trim(concat_ws(' ', c.first_name, c.last_name)), ''),
         j.title, l.body, l.status::text, l.document_key, l.document_sha256, l.expires_at,
         l.signed_at, l.signer_name, l.signed_document_key, l.declined_at, o.base_salary,
         o.currency, o.pay_interval::text, o.bonus, o.equity, o.start_date, o.status::text
    from offer_letter l
    join offer o on o.id = l.offer_id
    join application a on a.id = o.application_id
    join candidate c on c.id = canonical_candidate(a.candidate_id)
    join job j on j.id = a.job_id
    join organization org on org.id = l.org_id
   where l.token_hash = p_token_hash and l.status in ('sent', 'signed', 'declined');
$$;

create function offer_letter_decline_reasons(p_token_hash text)
returns table (id uuid, label text, requires_note boolean)
language sql stable security definer set search_path = public, pg_temp as $$
  select r.id, r.label, r.requires_note
    from reason_code r join offer_letter l on l.org_id = r.org_id
   where l.token_hash = p_token_hash and l.status = 'sent'
     and r.category = 'offer_declined' and r.is_active
   order by r.position;
$$;

create function mark_offer_letter_viewed(p_token_hash text) returns void
language sql security definer set search_path = public, pg_temp as $$
  update offer_letter set viewed_at = coalesce(viewed_at, now())
   where token_hash = p_token_hash and status = 'sent';
$$;

-- Locks the letter and checks it can still be answered. Raises otherwise.
create function offer_letter_open_for_answer(p_token_hash text) returns offer_letter
language plpgsql security definer set search_path = public, pg_temp as $$
declare v_letter offer_letter; v_offer offer; v_application application;
begin
  select * into v_letter from offer_letter where token_hash = p_token_hash for update;
  if not found or v_letter.status = 'void' then
    raise exception 'This offer letter is no longer available' using errcode = 'no_data_found';
  end if;
  if v_letter.status <> 'sent' then
    raise exception 'This offer letter has already been answered' using errcode = 'restrict_violation';
  end if;
  select * into v_offer from offer where id = v_letter.offer_id for update;
  select * into v_application from application where id = v_offer.application_id;
  if v_letter.expires_at <= now() or (v_offer.expires_at is not null and v_offer.expires_at <= now()) then
    raise exception 'This offer has expired. Contact the hiring team' using errcode = 'restrict_violation';
  end if;
  if v_offer.status <> 'extended' or v_application.status <> 'active' then
    raise exception 'This offer can no longer be answered. Contact the hiring team'
      using errcode = 'restrict_violation';
  end if;
  -- Decision triggers and webhooks read the tenant from the session.
  perform set_config('ats.org_id', v_letter.org_id::text, true);
  return v_letter;
end $$;

-- Records the signature and accepts the offer, in one transaction. The
-- document hash must be the one the candidate was shown, so a letter cannot
-- change between reading and signing.
create function sign_offer_letter(
  p_token_hash text, p_signer_name text, p_document_sha256 text, p_ip inet, p_user_agent text
) returns table (letter_id uuid, org_id uuid, signed_at timestamptz, body text, sent_at timestamptz,
                 sent_to text, document_sha256 text, job_title text, organization_name text)
language plpgsql security definer set search_path = public, pg_temp as $$
declare v_letter offer_letter; v_offer offer; v_now timestamptz := now();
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

  insert into decision (org_id, application_id, decision_type, note, actor_kind)
  values (v_letter.org_id, v_offer.application_id, 'offer_accept',
          'Signed the offer letter electronically as ' || trim(p_signer_name) || '.', 'candidate');
  update offer set status = 'accepted', decided_at = v_now, updated_at = v_now where id = v_offer.id;
  -- The signed copy is attached by attach_signed_offer_letter in this transaction.
  update offer_letter
     set signer_name = trim(p_signer_name), signer_ip = p_ip,
         signer_user_agent = left(p_user_agent, 500)
   where id = v_letter.id;
  insert into audit_log (org_id, actor_kind, action, entity_type, entity_id, after, ip_address, user_agent)
  values (v_letter.org_id, 'candidate', 'offer_letter_signed', 'offer', v_offer.id,
          jsonb_build_object('letter_id', v_letter.id, 'document_sha256', v_letter.document_sha256,
                             'signer_name', trim(p_signer_name)),
          p_ip, left(p_user_agent, 500));
  -- What the signed copy's certificate needs; the candidate cannot read the tables.
  return query
    select v_letter.id, v_letter.org_id, v_now, v_letter.body, v_letter.sent_at, v_letter.sent_to,
           v_letter.document_sha256::text, j.title, o.name
      from application a join job j on j.id = a.job_id join organization o on o.id = a.org_id
     where a.id = v_offer.application_id;
end $$;

create function attach_signed_offer_letter(
  p_letter uuid, p_signed_at timestamptz, p_key text, p_sha256 text
) returns void language plpgsql security definer set search_path = public, pg_temp as $$
begin
  update offer_letter
     set status = 'signed', signed_at = p_signed_at, signed_document_key = p_key,
         signed_document_sha256 = p_sha256
   where id = p_letter and status = 'sent' and signer_name is not null;
  if not found then
    raise exception 'The letter was not waiting for its signed copy' using errcode = 'restrict_violation';
  end if;
end $$;

create function decline_offer_letter(
  p_token_hash text, p_reason uuid, p_note text, p_ip inet, p_user_agent text
) returns void language plpgsql security definer set search_path = public, pg_temp as $$
declare v_letter offer_letter; v_offer offer; v_reason reason_code;
begin
  v_letter := offer_letter_open_for_answer(p_token_hash);
  select * into v_reason from reason_code
   where id = p_reason and org_id = v_letter.org_id and category = 'offer_declined' and is_active;
  if not found then
    raise exception 'Choose a reason' using errcode = 'check_violation';
  end if;
  if v_reason.requires_note and nullif(trim(p_note), '') is null then
    raise exception 'Tell us a little more about that reason' using errcode = 'check_violation';
  end if;
  select * into v_offer from offer where id = v_letter.offer_id;
  insert into decision (org_id, application_id, decision_type, reason_code_id, note, actor_kind)
  values (v_letter.org_id, v_offer.application_id, 'offer_decline', v_reason.id,
          nullif(trim(p_note), ''), 'candidate');
  update offer set status = 'declined', decided_at = now(), updated_at = now() where id = v_offer.id;
  update offer_letter
     set status = 'declined', declined_at = now(), decline_reason_code_id = v_reason.id,
         decline_note = nullif(trim(p_note), '')
   where id = v_letter.id;
  insert into audit_log (org_id, actor_kind, action, entity_type, entity_id, after, ip_address, user_agent)
  values (v_letter.org_id, 'candidate', 'offer_letter_declined', 'offer', v_offer.id,
          jsonb_build_object('letter_id', v_letter.id, 'reason', v_reason.label),
          p_ip, left(p_user_agent, 500));
end $$;

revoke all on function offer_letter_for_token(text) from public;
revoke all on function offer_letter_decline_reasons(text) from public;
revoke all on function mark_offer_letter_viewed(text) from public;
revoke all on function offer_letter_open_for_answer(text) from public;
revoke all on function sign_offer_letter(text, text, text, inet, text) from public;
revoke all on function attach_signed_offer_letter(uuid, timestamptz, text, text) from public;
revoke all on function decline_offer_letter(text, uuid, text, inet, text) from public;
grant execute on function offer_letter_for_token(text) to ats_app;
grant execute on function offer_letter_decline_reasons(text) to ats_app;
grant execute on function mark_offer_letter_viewed(text) to ats_app;
grant execute on function sign_offer_letter(text, text, text, inet, text) to ats_app;
grant execute on function attach_signed_offer_letter(uuid, timestamptz, text, text) to ats_app;
grant execute on function decline_offer_letter(text, uuid, text, inet, text) to ats_app;

-- ---------------------------------------------------------------------------
-- Privacy
-- ---------------------------------------------------------------------------

-- An access export lists the letters sent and how each was answered.
alter function candidate_export(uuid) rename to candidate_export_before_letters;
revoke all on function candidate_export_before_letters(uuid) from public, ats_app;

create function candidate_export(p_candidate uuid) returns jsonb
language plpgsql stable security definer set search_path = public, pg_temp as $$
declare
  v_base jsonb := candidate_export_before_letters(p_candidate);
begin
  return v_base || jsonb_build_object('offer_letters', coalesce((
    select jsonb_agg(jsonb_build_object(
             'job_title', j.title, 'status', l.status, 'sent_at', l.sent_at, 'sent_to', l.sent_to,
             'viewed_at', l.viewed_at, 'signed_at', l.signed_at, 'signer_name', l.signer_name,
             'signer_ip', host(l.signer_ip), 'document_sha256', l.document_sha256,
             'declined_at', l.declined_at, 'decline_note', l.decline_note, 'letter', l.body)
           order by l.created_at, l.id)
      from offer_letter l
      join offer o on o.id = l.offer_id
      join application a on a.id = o.application_id
      join job j on j.id = a.job_id
     where a.candidate_id = any(candidate_family(p_candidate)) and l.status <> 'draft'), '[]'::jsonb));
end $$;
revoke all on function candidate_export(uuid) from public;
grant execute on function candidate_export(uuid) to ats_app;

-- Erasure removes letters and their files. A signed employment contract may
-- need keeping by the employer under employment law; an erasure request is
-- where an administrator decides that, before confirming it.
alter function erase_candidate_internal(uuid, text, uuid, uuid) rename to erase_candidate_before_letters;
revoke all on function erase_candidate_before_letters(uuid, text, uuid, uuid) from public, ats_app;

create function erase_candidate_internal(
  p_candidate uuid, p_reason text, p_dsr uuid, p_actor uuid
) returns integer
language plpgsql security definer set search_path = public, pg_temp as $$
declare
  v_org     uuid;
  v_letters uuid[];
  v_erased  integer;
begin
  select org_id into v_org from candidate where id = p_candidate;
  v_letters := array(
    select l.id from offer_letter l join offer o on o.id = l.offer_id
      join application a on a.id = o.application_id
     where a.candidate_id = any(candidate_family(p_candidate)));
  v_erased := erase_candidate_before_letters(p_candidate, p_reason, p_dsr, p_actor);
  if v_erased > 0 and cardinality(v_letters) > 0 then
    insert into storage_purge (org_id, storage_key)
    select distinct v_org, k from offer_letter l,
           unnest(array[l.document_key, l.signed_document_key]) k
     where l.id = any(v_letters) and k is not null;
    delete from offer_letter where id = any(v_letters);
  end if;
  return v_erased;
end $$;
revoke all on function erase_candidate_internal(uuid, text, uuid, uuid) from public;
