-- Offer letters signed through DocuSeal, for employers who need a recognised
-- e-signature service rather than ATS's own typed-name signature (0053).
--
-- An administrator saves a DocuSeal API key (cloud, EU cloud, or their own
-- DocuSeal server) under Integrations → E-signature; the application seals it.
-- With it saved, the candidate's offer page offers "Sign with DocuSeal": ATS
-- sends the letter's PDF to DocuSeal with signature and date fields for the
-- candidate, and sends the candidate there.
--
-- Nothing DocuSeal pushes is trusted. The worker asks DocuSeal, with the
-- organization's own key, how each pending submission stands; once it is
-- completed, the signed PDF DocuSeal returns becomes the signed copy and the
-- letter is signed through sign_offer_letter, exactly as a typed signature
-- is, so countersigning, the accept decision and the audit log are the same.

create table esign_setting (
  org_id         uuid primary key references organization(id) on delete cascade,
  provider       text not null default 'docuseal' check (provider = 'docuseal'),
  base_url       text not null default 'https://api.docuseal.com'
                 check (base_url ~ '^https://[^/?#\s]+(/[^?#\s]*)?$' and length(base_url) <= 200),
  api_key_sealed text not null,
  status         text not null default 'ok' check (status in ('ok', 'error')),
  last_error     text check (last_error is null or length(last_error) <= 300),
  updated_by     uuid references app_user(id) on delete set null,
  updated_at     timestamptz not null default now()
);
create trigger esign_setting_updated_at before update on esign_setting
  for each row execute function set_updated_at();
alter table esign_setting enable row level security;
alter table esign_setting force row level security;
create policy tenant_isolation on esign_setting
  using (org_id = current_org_id()) with check (org_id = current_org_id());
create policy esign_admin on esign_setting as restrictive
  using (is_org_admin()) with check (is_org_admin());
grant select, insert, update, delete on esign_setting to ats_app;

create table offer_letter_esign (
  letter_id     uuid primary key references offer_letter(id) on delete cascade,
  org_id        uuid not null references organization(id) on delete cascade,
  submission_id bigint not null,
  sign_url      text not null check (sign_url ~ '^https://' and length(sign_url) <= 500),
  status        text not null default 'pending'
                check (status in ('pending', 'completed', 'declined', 'failed')),
  error         text check (error is null or length(error) <= 300),
  next_check_at timestamptz not null default now() + interval '1 minute',
  checked_at    timestamptz,
  created_at    timestamptz not null default now()
);
create index on offer_letter_esign (next_check_at) where status = 'pending';
alter table offer_letter_esign enable row level security;
alter table offer_letter_esign force row level security;
create policy tenant_isolation on offer_letter_esign
  using (org_id = current_org_id()) with check (org_id = current_org_id());
grant select on offer_letter_esign to ats_app;

-- What the candidate's page needs to send a letter to DocuSeal: the letter,
-- whether it may still be answered, the organization's DocuSeal, and any
-- submission already made for it (so a second click reuses it).
create function offer_esign_for_token(p_token_hash text)
returns table (letter_id uuid, org_id uuid, base_url text, api_key_sealed text,
               sign_url text, esign_status text, body text, job_title text,
               organization_name text, candidate_name text, candidate_email text,
               expires_at timestamptz)
language plpgsql security definer set search_path = public, pg_temp as $$
declare v_letter offer_letter;
begin
  v_letter := offer_letter_open_for_answer(p_token_hash);
  return query
    select v_letter.id, v_letter.org_id, s.base_url, s.api_key_sealed, e.sign_url, e.status,
           v_letter.body, j.title, o.name,
           nullif(trim(concat_ws(' ', c.first_name, c.last_name)), ''),
           v_letter.sent_to::text, v_letter.expires_at
      from offer f
      join application a on a.id = f.application_id
      join job j on j.id = a.job_id
      join organization o on o.id = a.org_id
      join candidate c on c.id = canonical_candidate(a.candidate_id)
      join esign_setting s on s.org_id = v_letter.org_id
      left join offer_letter_esign e on e.letter_id = v_letter.id
     where f.id = v_letter.offer_id;
end $$;

-- Whether this letter's organization signs through DocuSeal. Answers for any
-- letter state, so the page can say so even after signing.
create function offer_esign_available(p_token_hash text) returns boolean
language sql stable security definer set search_path = public, pg_temp as $$
  select exists (select 1 from offer_letter l join esign_setting s on s.org_id = l.org_id
                  where l.token_hash = p_token_hash);
$$;

create function record_offer_esign(p_token_hash text, p_submission bigint, p_sign_url text)
returns void language plpgsql security definer set search_path = public, pg_temp as $$
declare v_letter offer_letter;
begin
  v_letter := offer_letter_open_for_answer(p_token_hash);
  insert into offer_letter_esign (letter_id, org_id, submission_id, sign_url)
  values (v_letter.id, v_letter.org_id, p_submission, p_sign_url)
  on conflict (letter_id) do update
    set submission_id = excluded.submission_id, sign_url = excluded.sign_url,
        status = 'pending', error = null, next_check_at = now() + interval '1 minute';
end $$;

-- The worker's list: pending submissions due a look, with what it needs to
-- ask DocuSeal and, once signed, to sign the letter.
create function claim_offer_esign(p_limit integer default 20)
returns table (letter_id uuid, org_id uuid, submission_id bigint, base_url text,
               api_key_sealed text, token_hash text, document_sha256 text,
               candidate_name text, letter_status text)
language sql security definer set search_path = public, pg_temp as $$
  with due as (
    select e.letter_id from offer_letter_esign e
     where e.status = 'pending' and e.next_check_at <= now()
     order by e.next_check_at limit greatest(1, least(p_limit, 100))
     for update skip locked
  ), touched as (
    update offer_letter_esign e
       set checked_at = now(),
           -- Every 2 minutes for the first hour, then every 15, then hourly.
           next_check_at = now() + case
             when e.created_at > now() - interval '1 hour' then interval '2 minutes'
             when e.created_at > now() - interval '1 day' then interval '15 minutes'
             else interval '1 hour' end
      from due where e.letter_id = due.letter_id
    returning e.*
  )
  select t.letter_id, t.org_id, t.submission_id, s.base_url, s.api_key_sealed,
         l.token_hash::text, l.document_sha256::text,
         nullif(trim(concat_ws(' ', c.first_name, c.last_name)), ''), l.status::text
    from touched t
    join offer_letter l on l.id = t.letter_id
    join offer f on f.id = l.offer_id
    join application a on a.id = f.application_id
    join candidate c on c.id = a.candidate_id
    left join esign_setting s on s.org_id = t.org_id;
$$;

create function finish_offer_esign(p_letter uuid, p_status text, p_error text)
returns void language plpgsql security definer set search_path = public, pg_temp as $$
declare v_org uuid;
begin
  update offer_letter_esign set status = p_status, error = left(p_error, 300)
   where letter_id = p_letter returning org_id into v_org;
  if p_status = 'declined' then
    -- DocuSeal's decline carries no reason from ATS's list, so the team asks.
    insert into follow_up_task (org_id, application_id, assignee_id, title, due_at)
    select l.org_id, f.application_id, l.sent_by,
           'The candidate declined to sign the offer letter in DocuSeal', now()
      from offer_letter l join offer f on f.id = l.offer_id
      join membership m on m.user_id = l.sent_by and m.org_id = l.org_id and m.is_active
     where l.id = p_letter;
  end if;
  if p_error is not null and p_status = 'failed' then
    update esign_setting set status = 'error', last_error = left(p_error, 300) where org_id = v_org;
  elsif p_status = 'completed' then
    update esign_setting set status = 'ok', last_error = null where org_id = v_org and status <> 'ok';
  end if;
end $$;

-- A letter answered another way, voided or expired stops being checked.
create function offer_esign_settled() returns trigger
language plpgsql security definer set search_path = public, pg_temp as $$
begin
  update offer_letter_esign set status = 'failed', error = 'The letter was answered or withdrawn in ATS.'
   where letter_id = new.id and status = 'pending' and new.status in ('void', 'declined');
  return null;
end $$;
create trigger offer_letter_esign_settled after update of status on offer_letter
  for each row when (old.status is distinct from new.status)
  execute function offer_esign_settled();

do $$ declare f text; begin
  foreach f in array array[
    'offer_esign_for_token(text)', 'offer_esign_available(text)',
    'record_offer_esign(text, bigint, text)', 'claim_offer_esign(integer)',
    'finish_offer_esign(uuid, text, text)'] loop
    execute format('revoke all on function %s from public', f);
    execute format('grant execute on function %s to ats_app', f);
  end loop;
end $$;
