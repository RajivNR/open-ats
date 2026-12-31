-- 0047_referrals.sql
-- Employee referrals: any member refers someone they know for an open role, and
-- can follow what became of it without seeing how the hiring team decided.
--
-- The referral table has been in the schema since 0003, but nothing wrote to it
-- and it carried only tenant-wide access. This migration gives it a role, the
-- application it produced, and the referrer's word that the person agreed.
--
-- Referring is open to every member, including interviewers and the 'limited'
-- role, so an organization can invite employees purely to refer. None of those
-- members can create candidates or applications under row-level security, and
-- they should not be able to read the record afterwards either. So submitting
-- and following a referral are security definer functions with narrow outputs:
-- a referrer sees the name they gave, the role, and a coarse outcome. Never the
-- stage, the notes, the scores or the reason someone was turned down.

alter table referral
  add column job_id           uuid references job(id) on delete cascade,
  add column application_id   uuid references application(id) on delete set null,
  -- The name as the referrer typed it. A matched existing record may carry a
  -- name the hiring team corrected, and the referrer is not owed that.
  add column candidate_name   text,
  -- The referrer's statement that the person knows and agreed to be put
  -- forward. Required for every referral submitted through the function; false
  -- on rows that predate it.
  add column candidate_agreed boolean not null default false,
  add constraint referral_text_lengths check (
    length(relationship) <= 200 and length(note) <= 4000 and length(candidate_name) <= 201
  );

-- Migration 0021 added tenant-matching foreign keys to every reference that
-- existed then. These columns are new, so they need their own.
alter table referral
  add constraint referral_job_id_fkey_tenant
    foreign key (org_id, job_id) references job(org_id, id),
  add constraint referral_application_id_fkey_tenant
    foreign key (org_id, application_id) references application(org_id, id);

-- One person could once be referred only once per referrer, whatever the role.
-- Referring a friend to two different roles is two referrals.
alter table referral drop constraint referral_candidate_id_referred_by_key;
create unique index referral_once_per_role
  on referral (candidate_id, job_id, referred_by) where job_id is not null;
create index referral_by_referrer on referral (org_id, referred_by, created_at desc);
create index on referral (application_id) where application_id is not null;
create index on referral (job_id) where job_id is not null;

-- ---------------------------------------------------------------------------
-- Access
-- ---------------------------------------------------------------------------

-- A referral is as private as the candidate, except to the person who made it.
create policy referral_read on referral as restrictive for select
  using (referred_by = current_user_id() or can_access_candidate(candidate_id));
create policy referral_insert on referral as restrictive for insert
  with check (referred_by = current_user_id());
create policy referral_update on referral as restrictive for update
  using (can_access_candidate(candidate_id, true))
  with check (can_access_candidate(candidate_id, true));
create policy referral_delete on referral as restrictive for delete
  using (can_access_candidate(candidate_id, true));

-- A person, signed in, active here. Service identities behind API keys are
-- members too, but a referral is one person vouching for another.
create function is_referring_member() returns boolean
language sql stable security definer set search_path = public, pg_temp as $$
 select exists (
   select 1 from membership m join app_user u on u.id = m.user_id
    where m.org_id = current_org_id() and m.user_id = current_user_id()
      and m.is_active and u.is_active and not u.is_service
 );
$$;
revoke all on function is_referring_member() from public;
grant execute on function is_referring_member() to ats_app;

-- ---------------------------------------------------------------------------
-- Which roles can be referred to
-- ---------------------------------------------------------------------------

-- Open roles, whether or not they are published: a role can be worked
-- internally without being listed. Confidential roles only for members who can
-- already see them.
create function referable_jobs()
returns table (job_id uuid, title text, reference text, department text, is_remote boolean)
language sql stable security definer set search_path = public, pg_temp as $$
 select j.id, j.title, j.reference, d.name, j.is_remote
   from job j
   left join department d on d.id = j.department_id
  where j.org_id = current_org_id() and j.status = 'open'
    and (not j.is_confidential or can_view_job(j.id))
    and is_referring_member()
    and exists (select 1 from job_stage s where s.job_id = j.id and not s.is_terminal)
  order by j.title, j.reference;
$$;
revoke all on function referable_jobs() from public;
grant execute on function referable_jobs() to ats_app;

-- ---------------------------------------------------------------------------
-- Submitting
-- ---------------------------------------------------------------------------

-- One act: find or create the person, put them on the role's pipeline unless
-- they are already on it, and record who referred them. An existing record is
-- matched by email and never edited: the referrer is not the person, and a
-- recruiter's corrections are not theirs to overwrite.
create function submit_referral(
  p_job              uuid,
  p_first_name       text,
  p_last_name        text,
  p_email            citext,
  p_phone            text,
  p_linkedin_url     text,
  p_relationship     text,
  p_note             text,
  p_candidate_agreed boolean
) returns table (out_referral_id uuid, out_candidate_id uuid, out_application_id uuid,
                 out_created boolean)
language plpgsql security definer set search_path = public, pg_temp as $$
declare
  v_org         uuid := current_org_id();
  v_user        uuid := current_user_id();
  v_first       text := nullif(trim(p_first_name), '');
  v_last        text := nullif(trim(p_last_name), '');
  v_email       citext := lower(trim(p_email::text));
  v_phone       text := nullif(trim(p_phone), '');
  v_link        text := nullif(trim(p_linkedin_url), '');
  v_stage       uuid;
  v_source      uuid;
  v_candidate   uuid;
  v_application uuid;
  v_referral    uuid;
  v_created     boolean := false;
begin
  if v_org is null or v_user is null or not is_referring_member() then
    raise exception 'Only a member of this organization can refer someone'
      using errcode = 'insufficient_privilege';
  end if;
  if not exists (
    select 1 from job j where j.id = p_job and j.org_id = v_org and j.status = 'open'
       and (not j.is_confidential or can_view_job(j.id))
  ) then
    raise exception 'referral_job_closed: That role is not open for referrals'
      using errcode = 'restrict_violation';
  end if;
  select s.id into v_stage from job_stage s
   where s.job_id = p_job and not s.is_terminal order by s.position limit 1;
  if v_stage is null then
    raise exception 'referral_job_closed: That role has no pipeline yet'
      using errcode = 'restrict_violation';
  end if;
  if v_first is null or v_last is null
     or v_email::text !~ '^[^[:space:]@]+@[^[:space:]@]+\.[^[:space:]@]+$' then
    raise exception 'referral_person: A first name, last name and valid email are required'
      using errcode = 'check_violation';
  end if;
  if not coalesce(p_candidate_agreed, false) then
    raise exception 'referral_agreement: Refer someone only once they have agreed to it'
      using errcode = 'check_violation';
  end if;
  if v_link is not null and v_link !~* '^https?://' then
    raise exception 'referral_link: Links must be http or https'
      using errcode = 'check_violation';
  end if;

  -- The same key the careers site takes, so a referral and an application
  -- arriving together for one address cannot create the person twice.
  perform pg_advisory_xact_lock(hashtextextended(v_org::text || lower(v_email::text), 0));

  select canonical_candidate(ce.candidate_id) into v_candidate
    from candidate_email ce join candidate c on c.id = ce.candidate_id
   where ce.org_id = v_org and ce.email = v_email and c.redacted_at is null
   order by ce.is_primary desc, ce.created_at
   limit 1;

  select cs.id into v_source from candidate_source cs
   where cs.org_id = v_org and cs.kind = 'referral' and cs.is_active
   order by cs.created_at, cs.id
   limit 1;

  if v_candidate is null then
    insert into candidate (org_id, first_name, last_name, source_id, created_by)
    values (v_org, v_first, v_last, v_source, v_user)
    returning id into v_candidate;
    insert into candidate_email (org_id, candidate_id, email, is_primary)
    values (v_org, v_candidate, v_email, true);
    if v_phone is not null then
      insert into candidate_phone (org_id, candidate_id, phone, is_primary)
      values (v_org, v_candidate, left(v_phone, 50), true);
    end if;
    if v_link is not null then
      insert into candidate_link (org_id, candidate_id, kind, url)
      values (v_org, v_candidate, 'linkedin', left(v_link, 500))
      on conflict (candidate_id, url) do nothing;
    end if;
  end if;

  -- Someone already on this role's pipeline stays where they are.
  select a.id into v_application from application a
   where a.candidate_id = any(candidate_family(v_candidate)) and a.job_id = p_job
     and a.status in ('active', 'on_hold')
   order by a.applied_at desc
   limit 1;

  if v_application is null then
    insert into application (org_id, candidate_id, job_id, source_id, created_by)
    values (v_org, v_candidate, p_job, v_source, v_user)
    returning id into v_application;
    insert into decision (org_id, application_id, decision_type, to_stage_id,
                          actor_kind, actor_user_id)
    values (v_org, v_application, 'apply', v_stage, 'user', v_user);
  end if;

  select r.id into v_referral from referral r
   where r.candidate_id = any(candidate_family(v_candidate)) and r.job_id = p_job
     and r.referred_by = v_user
   limit 1;

  if v_referral is null then
    insert into referral (org_id, candidate_id, job_id, application_id, referred_by,
                          relationship, note, candidate_name, candidate_agreed)
    values (v_org, v_candidate, p_job, v_application, v_user,
            left(nullif(trim(p_relationship), ''), 200), left(nullif(trim(p_note), ''), 4000),
            v_first || ' ' || v_last, true)
    returning id into v_referral;
    v_created := true;
  else
    -- Referring the same person to the same role again follows the live
    -- application rather than a closed one.
    update referral
       set application_id = v_application,
           relationship = coalesce(left(nullif(trim(p_relationship), ''), 200), relationship),
           note = coalesce(left(nullif(trim(p_note), ''), 4000), note),
           candidate_agreed = true
     where id = v_referral;
  end if;

  insert into audit_log (org_id, actor_kind, actor_user_id, action, entity_type, entity_id, after)
  values (v_org, 'user', v_user, case when v_created then 'refer' else 'refer_again' end,
          'referral', v_referral,
          jsonb_build_object('job_id', p_job, 'candidate_id', v_candidate,
                             'application_id', v_application));

  return query select v_referral, v_candidate, v_application, v_created;
end $$;
revoke all on function submit_referral(uuid, text, text, citext, text, text, text, text, boolean)
  from public;
grant execute on function submit_referral(uuid, text, text, citext, text, text, text, text, boolean)
  to ats_app;

-- A resume the referrer has, stored against the person. Not parsed: parsing
-- writes profile rows the referrer may not write, and the hiring team reads the
-- file when they pick the referral up. Only the referrer, and only for a day.
create function attach_referral_resume(
  p_referral uuid, p_filename text, p_storage_key text, p_mime_type text,
  p_byte_size bigint, p_checksum char(64)
) returns uuid
language plpgsql security definer set search_path = public, pg_temp as $$
declare
  v_candidate uuid;
  v_document  uuid;
begin
  if not is_referring_member() then
    raise exception 'Only a member of this organization can refer someone'
      using errcode = 'insufficient_privilege';
  end if;
  select r.candidate_id into v_candidate
    from referral r join candidate c on c.id = r.candidate_id
   where r.id = p_referral and r.org_id = current_org_id()
     and r.referred_by = current_user_id() and c.redacted_at is null
     and r.created_at > now() - interval '1 day';
  if v_candidate is null then
    raise exception 'referral_attach: A resume can be added only to your own recent referral'
      using errcode = 'restrict_violation';
  end if;
  select d.id into v_document from document d
   where d.org_id = current_org_id() and d.storage_key = p_storage_key;
  if v_document is null then
    insert into document (org_id, candidate_id, kind, filename, storage_key, mime_type,
                          byte_size, checksum_sha256, uploaded_by)
    values (current_org_id(), v_candidate, 'resume', left(p_filename, 255), p_storage_key,
            p_mime_type, p_byte_size, p_checksum, current_user_id())
    returning id into v_document;
  end if;
  return v_document;
end $$;
revoke all on function attach_referral_resume(uuid, text, text, text, bigint, char)
  from public;
grant execute on function attach_referral_resume(uuid, text, text, text, bigint, char)
  to ats_app;

-- ---------------------------------------------------------------------------
-- Following a referral
-- ---------------------------------------------------------------------------

-- What a referrer is told. 'in_process' means someone on the hiring team has
-- acted on the application; which action, and why, stays with them.
create function my_referrals()
returns table (referral_id uuid, job_id uuid, job_title text, candidate_name text,
               submitted_at timestamptz, progress text)
language sql stable security definer set search_path = public, pg_temp as $$
 select r.id, r.job_id, j.title,
        case when c.redacted_at is null then
          coalesce(r.candidate_name, nullif(trim(concat_ws(' ', c.first_name, c.last_name)), ''))
        end,
        r.created_at,
        case
          when a.id is null then 'not_progressing'
          when a.status = 'hired' then 'hired'
          when a.status in ('rejected', 'withdrawn') then 'not_progressing'
          when exists (select 1 from decision d
                        where d.application_id = a.id and d.decision_type <> 'apply')
            then 'in_process'
          else 'submitted'
        end
   from referral r
   join job j on j.id = r.job_id
   left join application a on a.id = r.application_id
   left join candidate c on c.id = r.candidate_id
  where r.org_id = current_org_id() and r.referred_by = current_user_id()
    and is_referring_member()
  order by r.created_at desc, r.id desc;
$$;
revoke all on function my_referrals() from public;
grant execute on function my_referrals() to ats_app;

-- ---------------------------------------------------------------------------
-- Access requests
-- ---------------------------------------------------------------------------

-- Article 15 includes where the data came from, so an export names who
-- referred the person and what they said. The original export is unchanged
-- and still performs the administrator check.
alter function candidate_export(uuid) rename to candidate_export_base;
revoke all on function candidate_export_base(uuid) from public, ats_app;

create function candidate_export(p_candidate uuid) returns jsonb
language plpgsql stable security definer set search_path = public, pg_temp as $$
declare
  v_base jsonb := candidate_export_base(p_candidate);
begin
  return v_base || jsonb_build_object('referrals', coalesce((
    select jsonb_agg(jsonb_build_object(
             'referred_by', u.full_name, 'job_title', j.title,
             'name_given', r.candidate_name, 'relationship', r.relationship,
             'note', r.note, 'candidate_agreed', r.candidate_agreed,
             'submitted_at', r.created_at) order by r.created_at, r.id)
      from referral r
      left join app_user u on u.id = r.referred_by
      left join job j on j.id = r.job_id
     where r.candidate_id = any(candidate_family(p_candidate))), '[]'::jsonb));
end $$;
revoke all on function candidate_export(uuid) from public;
grant execute on function candidate_export(uuid) to ats_app;
