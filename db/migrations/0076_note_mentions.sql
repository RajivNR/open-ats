-- 0076_note_mentions.sql
-- Mentioning someone in a note.
--
-- note_mention has been here since 0006 and the 'restricted' note visibility
-- with it, but nothing wrote either, and note_mention was the one table the
-- application could read and write without row-level security: it carried no
-- organization, so the generated tenant policy never reached it. Now that the
-- profile writes mentions:
--   - a mention carries its organization and is readable only alongside a note
--     the reader can see;
--   - only a note's author mentions people, when writing it, and only people
--     who can see the candidate the note is about, because a mention emails
--     them and would otherwise tell them about someone they may not know of;
--   - a 'restricted' note is read by its author and the people it mentions,
--     and nobody else, owners and administrators included, as with a private
--     note;
--   - the person mentioned gets one email (0072), and can turn those off.

alter table note_mention add column org_id uuid;
alter table note_mention add column created_at timestamptz not null default now();
update note_mention m set org_id = n.org_id from note n where n.id = m.note_id;
alter table note_mention alter column org_id set not null;
alter table note_mention add constraint note_mention_org_fkey
  foreign key (org_id) references organization (id) on delete cascade;
alter table note_mention add constraint note_mention_note_tenant
  foreign key (org_id, note_id) references note (org_id, id) on delete cascade;
create index on note_mention (user_id, created_at desc);

-- Whether a member other than the caller can see a candidate, by the same rule
-- that decides it for the caller: the rule reads the user from the session, so
-- it is asked with the session's user set to them for the length of the call.
-- Volatile, because it sets the session's user, if only for the call.
create function member_can_access_candidate(p_user uuid, p_candidate uuid)
returns boolean
language plpgsql security definer
set search_path = public, pg_temp
as $$
declare
  v_caller text := coalesce(current_setting('ats.user_id', true), '');
  v_seen   boolean;
begin
  if p_user is null or current_org_id() is null then
    return false;
  end if;
  perform set_config('ats.user_id', p_user::text, true);
  v_seen := can_access_candidate(p_candidate);
  perform set_config('ats.user_id', v_caller, true);
  return v_seen;
end;
$$;
revoke all on function member_can_access_candidate(uuid, uuid) from public;
grant execute on function member_can_access_candidate(uuid, uuid) to ats_app;

-- Asked by the note policy. Kept in a function that reads note_mention as its
-- owner, because note_mention's own policy reads note, and two policies that
-- read each other's tables recurse.
create function is_mentioned(p_note uuid)
returns boolean
language plpgsql stable security definer
set search_path = public, pg_temp
as $$
begin
  return exists (select 1 from note_mention
                  where note_id = p_note and user_id = current_user_id());
end;
$$;
revoke all on function is_mentioned(uuid) from public;
grant execute on function is_mentioned(uuid) to ats_app;

-- Who may be mentioned on a note: by its author, an active member of the
-- organization other than the author, who can see the note's candidate.
create function note_mention_allowed(p_note uuid, p_user uuid)
returns boolean
language plpgsql security definer
set search_path = public, pg_temp
as $$
declare
  v_author    uuid;
  v_candidate uuid;
begin
  select n.author_id, n.candidate_id into v_author, v_candidate
    from note n where n.id = p_note and n.org_id = current_org_id();
  if v_author is null or v_author <> current_user_id() or p_user = v_author then
    return false;
  end if;
  if not exists (select 1 from membership m join app_user u on u.id = m.user_id
                  where m.org_id = current_org_id() and m.user_id = p_user
                    and m.is_active and u.is_active and not u.is_service) then
    return false;
  end if;
  return v_candidate is not null and member_can_access_candidate(p_user, v_candidate);
end;
$$;
revoke all on function note_mention_allowed(uuid, uuid) from public;
grant execute on function note_mention_allowed(uuid, uuid) to ats_app;

alter table note_mention enable row level security;
alter table note_mention force row level security;
create policy tenant_isolation on note_mention
  using (org_id = current_org_id()) with check (org_id = current_org_id());
create policy note_mention_read on note_mention as restrictive for select
  using (exists (select 1 from note n where n.id = note_mention.note_id));
create policy note_mention_write on note_mention as restrictive for insert
  with check (note_mention_allowed(note_id, user_id));
-- A mention is part of what the note said; it goes with the note or not at all.
revoke update, delete on note_mention from ats_app;

alter policy note_visibility on note using (
  visibility = 'team'
  or author_id = current_user_id()
  or (visibility = 'restricted' and is_mentioned(id))
);

-- ---------------------------------------------------------------------------
-- One email to the person mentioned (0072)
-- ---------------------------------------------------------------------------

alter table team_notice drop constraint team_notice_kind_check;
alter table team_notice add constraint team_notice_kind_check
  check (kind in ('follow_up', 'requisition_approval', 'offer_approval', 'feedback_owed', 'mention'));

create or replace function team_notices_due(p_limit integer)
returns table(
  kind text, ref_id uuid, org_id uuid, user_id uuid, to_address text, first_name text,
  org_name text, about text, candidate_id uuid, candidate_name text, job_id uuid,
  job_title text, due_at timestamptz
)
language sql stable security definer
set search_path = public, pg_temp
as $$
  with notices as (
    -- A follow-up assigned to someone: a candidate's message, upload or ask to
    -- move an interview, an offer to sign back, or an automation rule.
    select 'follow_up'::text as kind, t.id as ref_id, t.org_id, t.assignee_id as user_id,
           t.title as about, a.candidate_id, a.job_id, t.due_at
      from follow_up_task t
      join application a on a.id = t.application_id
     where t.completed_at is null and t.created_at > now() - interval '2 days'
    union all
    -- The approver whose turn it is on a requisition.
    select 'requisition_approval', s.id, s.org_id, s.approver_id, null, null, r.job_id, null
      from requisition_approval s
      join requisition_approval_round r on r.id = s.round_id and r.outcome = 'pending'
     where s.status = 'pending'
       and s.position = (select min(x.position) from requisition_approval x
                          where x.round_id = r.id and x.status = 'pending')
    union all
    -- An offer waiting for approval: every owner and administrator but its author.
    select 'offer_approval', o.id, o.org_id, m.user_id, null, a.candidate_id, a.job_id, null
      from offer o
      join application a on a.id = o.application_id
      join membership m on m.org_id = o.org_id and m.is_active and m.role in ('owner', 'admin')
     where o.status = 'pending_approval' and m.user_id is distinct from o.created_by
    union all
    -- Feedback owed: an interviewer on an interview that has ended, with no
    -- scorecard in, told an hour after it ends and not after three days.
    select 'feedback_owed', p.id, p.org_id, p.user_id, i.title, a.candidate_id, a.job_id, null
      from interview_participant p
      join interview i on i.id = p.interview_id
      join application a on a.id = i.application_id
     where p.role = 'interviewer'
       and i.status in ('scheduled', 'rescheduled', 'completed')
       and coalesce(i.scheduled_end, i.scheduled_start + interval '1 hour')
           between now() - interval '3 days' and now() - interval '1 hour'
       and not exists (select 1 from scorecard sc
                        where sc.interview_id = i.id and sc.submitted_by = p.user_id
                          and sc.submitted_at is not null)
    union all
    -- Someone mentioned in a note about a candidate, by the note's author.
    select 'mention', nm.note_id, nm.org_id, nm.user_id,
           coalesce(nullif(au.full_name, ''), 'A colleague'), n.candidate_id, null, null
      from note_mention nm
      join note n on n.id = nm.note_id
      left join app_user au on au.id = n.author_id
     where nm.created_at > now() - interval '2 days' and n.candidate_id is not null
  )
  select n.kind, n.ref_id, n.org_id, n.user_id, u.email::text,
         nullif(split_part(coalesce(u.full_name, ''), ' ', 1), ''), o.name, n.about,
         n.candidate_id,
         case when c.redacted_at is not null then 'a candidate'
              else nullif(trim(concat_ws(' ', coalesce(c.preferred_name, c.first_name), c.last_name)), '')
         end,
         n.job_id, j.title, n.due_at
    from notices n
    join app_user u on u.id = n.user_id
     and u.is_active and not u.is_service and u.email_notifications
    join membership m on m.org_id = n.org_id and m.user_id = n.user_id and m.is_active
    join organization o on o.id = n.org_id
    left join candidate c on c.id = n.candidate_id
    left join job j on j.id = n.job_id
   where not exists (select 1 from team_notice tn
                      where tn.kind = n.kind and tn.ref_id = n.ref_id and tn.user_id = n.user_id)
   limit p_limit;
$$;

create or replace function team_notice_queue(
  p_kind text, p_ref uuid, p_user uuid, p_subject text, p_body text
) returns boolean
language plpgsql security definer
set search_path = public, pg_temp
as $$
declare
  v_org   uuid;
  v_email citext;
  v_mail  uuid;
begin
  -- The worker passes back a row team_notices_due gave it; this checks only
  -- that the person can still be written to about something in that org.
  select m.org_id, u.email into v_org, v_email
    from app_user u
    join membership m on m.user_id = u.id and m.is_active
   where u.id = p_user and u.is_active and not u.is_service and u.email_notifications
     and m.org_id = case p_kind
       when 'follow_up' then (select t.org_id from follow_up_task t where t.id = p_ref)
       when 'requisition_approval' then (select s.org_id from requisition_approval s where s.id = p_ref)
       when 'offer_approval' then (select o.org_id from offer o where o.id = p_ref)
       when 'feedback_owed' then (select p.org_id from interview_participant p where p.id = p_ref)
       when 'mention' then (select nm.org_id from note_mention nm
                             where nm.note_id = p_ref and nm.user_id = p_user)
     end;
  if v_org is null then
    return false;
  end if;
  insert into team_notice (org_id, kind, ref_id, user_id) values (v_org, p_kind, p_ref, p_user)
  on conflict do nothing;
  if not found then
    return false;
  end if;
  insert into system_email (org_id, purpose, to_address, subject, body_text, send_before)
  values (v_org, 'team_notice', v_email, p_subject, p_body, now() + interval '1 day')
  returning id into v_mail;
  update team_notice set email_id = v_mail
   where kind = p_kind and ref_id = p_ref and user_id = p_user;
  return true;
end;
$$;
