-- 0068_document_request_email.sql
-- Asking a candidate for a document now tells them.
--
-- Until now a request waited in the portal for the candidate to happen to open
-- it. Asking queues an email to their primary address with what is wanted and
-- a single-use link into the portal, the same kind of link the team can hand
-- out by hand: valid for three days, once. The email goes through the outbox
-- that sends portal sign-in links, so it leaves only when mail is set up, and
-- it expires with its link rather than arriving after the link has died.
--
-- The request keeps a pointer to its email so the team can see whether it was
-- sent. The team may read that email's status and nothing else: its body
-- carries the sign-in link, which is the candidate's alone.

alter table document_request
  add column notice_email_id uuid references system_email(id) on delete set null;

grant select (id, org_id, status, sent_at) on system_email to ats_app;

-- Returns the address written to, or no row when there is none to write to:
-- the request stands either way, and the candidate still sees it in the portal.
create function document_request_notice(
  p_request uuid, p_token_hash text, p_subject text, p_body text, p_expires timestamptz
) returns table(email text)
language plpgsql security definer
set search_path = public, pg_temp
as $$
declare
  v_candidate uuid;
  v_email     citext;
  v_mail      uuid;
begin
  select r.candidate_id into v_candidate
    from document_request r
   where r.id = p_request and r.org_id = current_org_id()
     and r.fulfilled_at is null and r.cancelled_at is null;
  if v_candidate is null or current_user_id() is null or not can_access_candidate(v_candidate) then
    raise exception 'You cannot see this request' using errcode = 'insufficient_privilege';
  end if;
  if p_expires <= now() or p_expires > now() + interval '7 days' then
    raise exception 'A portal link lasts at most a week' using errcode = 'check_violation';
  end if;

  -- Nobody is written to once erased.
  if exists (select 1 from candidate c where c.id = v_candidate and c.redacted_at is not null) then
    return;
  end if;
  select e.email into v_email
    from candidate_email e
   where e.candidate_id = any(candidate_family(v_candidate))
   order by e.is_primary desc, e.email
   limit 1;
  if v_email is null then
    return;
  end if;

  insert into candidate_portal_link (org_id, email, token_hash, created_by, expires_at)
  values (current_org_id(), v_email, p_token_hash, current_user_id(), p_expires);
  insert into system_email (org_id, purpose, to_address, subject, body_text, send_before)
  values (current_org_id(), 'document_request', v_email, p_subject, p_body, p_expires)
  returning id into v_mail;
  update document_request set notice_email_id = v_mail where id = p_request;
  return query select v_email::text;
end;
$$;

revoke all on function document_request_notice(uuid, text, text, text, timestamptz) from public;
grant execute on function document_request_notice(uuid, text, text, text, timestamptz) to ats_app;

-- A request withdrawn, answered or erased before its email has gone takes the
-- email with it: nobody is told about something no longer asked of them.
create function document_request_notice_follows() returns trigger
language plpgsql security definer
set search_path = public, pg_temp
as $$
begin
  update system_email set status = 'expired', body_text = null
   where id = old.notice_email_id and status = 'queued';
  return null;
end;
$$;

create trigger document_request_notice_closed
  after update of cancelled_at, fulfilled_at on document_request
  for each row
  when (old.notice_email_id is not null and (new.cancelled_at is not null or new.fulfilled_at is not null))
  execute function document_request_notice_follows();

create trigger document_request_notice_removed
  after delete on document_request
  for each row
  when (old.notice_email_id is not null)
  execute function document_request_notice_follows();
