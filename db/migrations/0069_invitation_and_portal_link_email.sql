-- 0069_invitation_and_portal_link_email.sql
-- Two links that could only be copied can now be emailed.
--
-- An invitation to the team produced a link for the administrator to pass on
-- through some other channel; the portal link a recruiter creates for a
-- candidate did the same. Both now also go by email, through the outbox that
-- sends every other link ATS writes, and each expires with its link.
--
-- The invitation keeps a pointer to its email so the team page can say whether
-- it went, and revoking or accepting an invitation before it goes takes the
-- email with it.

alter table team_invitation
  add column notice_email_id uuid references system_email(id) on delete set null;

create function team_invitation_email(p_invitation uuid, p_subject text, p_body text)
returns text
language plpgsql security definer
set search_path = public, pg_temp
as $$
declare
  v_email   citext;
  v_expires timestamptz;
  v_mail    uuid;
begin
  if not is_org_admin() then
    raise exception 'Only owners and administrators invite people' using errcode = 'insufficient_privilege';
  end if;
  select i.email, i.expires_at into v_email, v_expires
    from team_invitation i
   where i.id = p_invitation and i.org_id = current_org_id()
     and i.accepted_at is null and i.revoked_at is null and i.expires_at > now();
  if v_email is null then
    raise exception 'No open invitation' using errcode = 'no_data_found';
  end if;
  insert into system_email (org_id, purpose, to_address, subject, body_text, send_before)
  values (current_org_id(), 'team_invitation', v_email, p_subject, p_body, v_expires)
  returning id into v_mail;
  update team_invitation set notice_email_id = v_mail where id = p_invitation;
  return v_email::text;
end;
$$;

revoke all on function team_invitation_email(uuid, text, text) from public;
grant execute on function team_invitation_email(uuid, text, text) to ats_app;

create function team_invitation_notice_follows() returns trigger
language plpgsql security definer
set search_path = public, pg_temp
as $$
begin
  update system_email set status = 'expired', body_text = null
   where id = old.notice_email_id and status = 'queued';
  return null;
end;
$$;

create trigger team_invitation_notice_closed
  after update of revoked_at, accepted_at on team_invitation
  for each row
  when (old.notice_email_id is not null and (new.revoked_at is not null or new.accepted_at is not null))
  execute function team_invitation_notice_follows();

-- The same single-use link as portal_link_for_candidate, emailed to the
-- candidate rather than handed to the recruiter. That function decides who may
-- create one and to which address.
create function portal_link_email(p_candidate uuid, p_token_hash text, p_subject text, p_body text)
returns table(email text, expires_at timestamptz)
language plpgsql security definer
set search_path = public, pg_temp
as $$
declare
  v_email   text;
  v_expires timestamptz;
begin
  select l.email, l.expires_at into v_email, v_expires
    from portal_link_for_candidate(p_candidate, p_token_hash) l;
  insert into system_email (org_id, purpose, to_address, subject, body_text, send_before)
  values (current_org_id(), 'portal_link', v_email, p_subject, p_body, v_expires);
  return query select v_email, v_expires;
end;
$$;

revoke all on function portal_link_email(uuid, text, text, text) from public;
grant execute on function portal_link_email(uuid, text, text, text) to ats_app;
