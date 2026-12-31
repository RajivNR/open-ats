-- 0152_signed_offer_copy_email.sql
-- The candidate gets their signed offer letter by email, not only on the page.
--
-- Signing showed "download your signed copy" and nothing more: close the tab
-- and the only copy the candidate held of the most important document in the
-- process was gone, and where the employer signs back, the page promised "you
-- will hear from them once they have" and nobody wrote. The workflow walk of
-- 7 November caught the first; the second is the same gap one step later.
--
-- A system email can now carry one stored file as an attachment, read from
-- storage when the email is sent, so the outbox holds a key and not the PDF.
-- Two emails use it: the copy the candidate signed, and the completed copy
-- once the employer has signed it back.

alter table system_email
  add column attachment_key  text,
  add column attachment_name text,
  add column attachment_type text,
  add constraint system_email_attachment_whole check (
    (attachment_key is null) = (attachment_name is null)
    and (attachment_key is null) = (attachment_type is null));

-- The same claim as before (0054), now handing over the attachment too. The
-- result type changes, so the function is replaced rather than redefined.
drop function claim_system_email(uuid);
create function claim_system_email(p_id uuid)
returns table (to_address text, subject text, body_text text,
               attachment_key text, attachment_name text, attachment_type text)
language plpgsql security definer set search_path = public, pg_temp as $$
begin
  update system_email set status = 'expired', body_text = null
   where id = p_id and status = 'queued' and send_before <= now();
  return query
    update system_email set status = 'sending', started_at = now()
     where id = p_id and status = 'queued'
     returning system_email.to_address::text, system_email.subject, system_email.body_text,
               system_email.attachment_key, system_email.attachment_name,
               system_email.attachment_type;
end $$;
revoke all on function claim_system_email(uuid) from public;
grant execute on function claim_system_email(uuid) to ats_app;

-- 'signed': the candidate has just signed. 'completed': the employer has
-- signed it back. Called by the API in the same transaction as the signature
-- it reports on, so the email exists exactly when the signature does.
create function queue_offer_letter_copy(p_letter uuid, p_stage text) returns uuid
language plpgsql security definer set search_path = public, pg_temp as $$
declare
  v_letter  offer_letter;
  v_org     text;
  v_job     text;
  v_first   text;
  v_key     text;
  v_body    text;
  v_subject text;
  v_id      uuid;
begin
  if p_stage not in ('signed', 'completed') then
    raise exception 'Unknown offer letter copy: %', p_stage using errcode = 'check_violation';
  end if;
  select * into v_letter from offer_letter where id = p_letter;
  if not found or v_letter.sent_to is null then
    return null;
  end if;
  select o.name, j.title, nullif(trim(c.first_name), '')
    into v_org, v_job, v_first
    from offer f
    join application a on a.id = f.application_id
    join job j on j.id = a.job_id
    join candidate c on c.id = a.candidate_id
    join organization o on o.id = f.org_id
   where f.id = v_letter.offer_id;

  if p_stage = 'signed' then
    v_key := v_letter.signed_document_key;
    v_subject := format('Your signed offer for %s at %s', v_job, v_org);
    v_body := format('Hello %s,', coalesce(v_first, 'there')) || E'\n\n'
      || format('Thank you for signing your offer for %s at %s. Your signed copy is attached:'
                || ' keep it with your records.', v_job, v_org) || E'\n\n'
      || case when v_letter.requires_countersignature
           then format('%s signs it back to complete it. You will get the completed copy by'
                       || ' email once they have.', v_org)
           else format('%s has your acceptance and will be in touch about what happens next.',
                       v_org)
         end;
  else
    v_key := v_letter.executed_document_key;
    v_subject := format('Your completed offer for %s at %s', v_job, v_org);
    v_body := format('Hello %s,', coalesce(v_first, 'there')) || E'\n\n'
      || format('%s has signed your offer for %s back, so it is complete. The copy signed by'
                || ' both of you is attached: keep it with your records.', v_org, v_job);
  end if;
  if v_key is null then
    return null;
  end if;

  insert into system_email (org_id, purpose, to_address, subject, body_text, send_before,
                            attachment_key, attachment_name, attachment_type)
  values (v_letter.org_id, 'offer_letter_' || p_stage, v_letter.sent_to, v_subject,
          v_body || E'\n\n' || format('%s', v_org), now() + interval '7 days', v_key,
          case p_stage when 'signed' then 'offer-letter-signed.pdf'
                       else 'offer-letter-completed.pdf' end,
          'application/pdf')
  returning id into v_id;
  return v_id;
end $$;
revoke all on function queue_offer_letter_copy(uuid, text) from public;
grant execute on function queue_offer_letter_copy(uuid, text) to ats_app;
