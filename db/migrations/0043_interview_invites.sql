-- 0043_interview_invites.sql
-- Calendar invitations for interviews, sent by email as iTIP messages.
--
-- Every calendar application accepts an emailed invitation, so this reaches
-- Google, Outlook and Apple calendars without an account with any of them.
-- One row per recipient per change: what was sent, as which revision, and
-- whether it went. Interviewers and the candidate receive separate invitations,
-- so a candidate is never shown the interviewers' email addresses.

alter table interview
  add column send_invites boolean not null default false,
  -- RFC 5546 SEQUENCE: raised whenever a revision is sent, so calendars apply
  -- updates in order and ignore stale ones.
  add column invite_sequence integer not null default 0;

create type invite_method as enum ('request', 'cancel');
create type invite_recipient as enum ('candidate', 'interviewer');

create table interview_invite (
  id                  uuid primary key default uuid_generate_v7(),
  org_id              uuid not null references organization(id) on delete cascade,
  interview_id        uuid not null references interview(id) on delete cascade,
  recipient_kind      invite_recipient not null,
  user_id             uuid references app_user(id) on delete set null,
  email               citext not null,
  method              invite_method not null,
  sequence            integer not null check (sequence >= 0),
  -- What the event said when sent; an unchanged event is not sent again.
  fingerprint         text not null,
  subject             text not null,
  body_text           text not null,
  ics                 text not null,
  status              delivery_status not null default 'queued'
                      check (status in ('queued', 'sent', 'failed')),
  queued_by           uuid references app_user(id) on delete set null,
  delivery_started_at timestamptz,
  sent_at             timestamptz,
  failed_reason       text,
  created_at          timestamptz not null default now(),
  constraint interview_invite_interviewer check ((recipient_kind = 'interviewer') = (user_id is not null))
);
create index on interview_invite (interview_id, email, created_at desc);
create index on interview_invite (created_at) where status = 'queued' and delivery_started_at is null;

alter table interview_invite enable row level security;
alter table interview_invite force row level security;
create policy tenant_isolation on interview_invite
  using (org_id = current_org_id()) with check (org_id = current_org_id());
create policy invite_read on interview_invite as restrictive for select using (
  exists (select 1 from interview i join application a on a.id = i.application_id
           where i.id = interview_id and can_view_job(a.job_id))
);
-- Queued by whoever may schedule the interview; sent and updated only by the worker.
create policy invite_queue on interview_invite as restrictive for insert with check (
  queued_by = current_user_id()
  and exists (select 1 from interview i join application a on a.id = i.application_id
               where i.id = interview_id and can_manage_job(a.job_id))
);
grant select, insert on interview_invite to ats_app;

-- ---------------------------------------------------------------------------
-- Delivery, for the worker
-- ---------------------------------------------------------------------------

create function pending_interview_invites(p_limit integer default 100) returns setof uuid
language sql stable security definer set search_path = public, pg_temp as $$
  select id from interview_invite
   where status = 'queued' and delivery_started_at is null
   order by created_at, id
   limit greatest(1, least(p_limit, 1000));
$$;

-- Marks the attempt before anything is sent, as outgoing messages do, so a
-- crash mid-send leaves a visible attempt rather than a silent duplicate.
-- A candidate who withdrew consent since the invite was queued is not written to.
create function claim_interview_invite(p_invite uuid)
returns table (email text, subject text, body_text text, ics text, method text)
language plpgsql security definer set search_path = public, pg_temp as $$
declare
  v interview_invite;
  v_withdrawn boolean;
begin
  select * into v from interview_invite
   where id = p_invite and status = 'queued' and delivery_started_at is null
   for update skip locked;
  if not found then return; end if;

  if v.recipient_kind = 'candidate' then
    -- The whole merge family, resolved directly: the worker has no tenant
    -- context for candidate_family() to read.
    select cr.granted = false into v_withdrawn
      from interview i
      join application a on a.id = i.application_id
      cross join lateral (
        select coalesce((select m.winner_id from candidate_merge m where m.loser_id = a.candidate_id),
                        a.candidate_id) as person
      ) p
      join consent_record cr on cr.purpose = 'application_processing'
                            and (cr.candidate_id = p.person or cr.candidate_id in (
                                   select m.loser_id from candidate_merge m where m.winner_id = p.person))
     where i.id = v.interview_id
     order by cr.occurred_at desc, cr.id desc limit 1;
    if coalesce(v_withdrawn, false) then
      update interview_invite
         set status = 'failed', failed_reason = 'Not sent: the candidate withdrew consent to processing.'
       where id = p_invite;
      return;
    end if;
  end if;

  update interview_invite
     set delivery_started_at = now(),
         failed_reason = 'Delivery in progress; if it does not finish, check the mail server before retrying.'
   where id = p_invite;
  return query select v.email::text, v.subject, v.body_text, v.ics, upper(v.method::text);
end $$;

create function finish_interview_invite(p_invite uuid, p_sent boolean, p_reason text)
returns void language sql security definer set search_path = public, pg_temp as $$
  update interview_invite
     set status = case when p_sent then 'sent'::delivery_status else 'failed'::delivery_status end,
         sent_at = case when p_sent then now() end,
         failed_reason = case when p_sent then null else p_reason end
   where id = p_invite and status = 'queued' and delivery_started_at is not null;
$$;

revoke all on function pending_interview_invites(integer), claim_interview_invite(uuid),
  finish_interview_invite(uuid, boolean, text) from public;
grant execute on function pending_interview_invites(integer), claim_interview_invite(uuid),
  finish_interview_invite(uuid, boolean, text) to ats_app;

-- ---------------------------------------------------------------------------
-- Erasure
-- ---------------------------------------------------------------------------

-- Invitations carry the candidate's address and, for interviewers, their name.
-- When a person is erased, the invitations about their interviews go too.
create function forget_interview_invites() returns trigger
language plpgsql security definer set search_path = public, pg_temp as $$
begin
  if new.redacted_at is not null and old.redacted_at is null then
    delete from interview_invite v
     using interview i, application a
     where v.interview_id = i.id and i.application_id = a.id and a.candidate_id = new.id;
  end if;
  return new;
end $$;
revoke all on function forget_interview_invites() from public;

create trigger candidate_forget_invites after update of redacted_at on candidate
  for each row execute function forget_interview_invites();
