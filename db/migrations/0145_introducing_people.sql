-- 0145_introducing_people.sql
-- Putting someone forward for a role, written once, and a sourcer who may do it.
--
-- Three features now introduce a person to a job: an employee referring
-- someone they know (0047), an agency submitting a candidate (0138), and from
-- here a sourcer on the hiring team. All three do the same five things --
-- match the person by email across merged records, create them if they are
-- new, leave an existing record exactly as it is, put them on the role unless
-- they are already live on it, and log the arrival as a decision -- and the
-- first two did it in their own copy of ninety lines of PL/pgSQL. A third copy
-- is where the rules start to disagree about what "already on the role" means.
--
-- introduce_candidate() is that body, once. It assumes its caller has already
-- decided the person is allowed to do this: every caller is a security definer
-- function that checks first.
--
-- A sourcer is deliberately narrow. They introduce people to the roles they
-- are given and nothing else: no decisions beyond the arrival, no editing a
-- record once it exists, no managing the job. decision_insert and
-- can_manage_job already refuse all of that, so nothing here has to open and
-- then re-close them.

-- ---------------------------------------------------------------------------
-- The shared body
-- ---------------------------------------------------------------------------

create function introduce_candidate(
  p_org          uuid,
  p_job          uuid,
  p_first_name   text,
  p_last_name    text,
  p_email        citext,
  p_phone        text,
  p_linkedin_url text,
  p_source_kind  source_kind,
  p_actor_kind   actor_kind,
  p_actor_user   uuid
)
returns table (out_candidate_id uuid, out_application_id uuid,
               out_already_on_role boolean, out_known_before boolean)
language plpgsql security definer set search_path = public, pg_temp as $$
declare
  v_first       text := nullif(trim(p_first_name), '');
  v_last        text := nullif(trim(p_last_name), '');
  v_email       citext := lower(trim(p_email::text));
  v_phone       text := nullif(trim(p_phone), '');
  v_link        text := nullif(trim(p_linkedin_url), '');
  v_stage       uuid;
  v_source      uuid;
  v_candidate   uuid;
  v_application uuid;
  v_known       boolean;
  v_on_role     boolean;
begin
  select s.id into v_stage from job_stage s
   where s.job_id = p_job and not s.is_terminal order by s.position limit 1;
  if v_stage is null then
    raise exception 'introduce_no_stage: That role has no pipeline yet'
      using errcode = 'restrict_violation';
  end if;
  if v_first is null or v_last is null
     or v_email::text !~ '^[^[:space:]@]+@[^[:space:]@]+\.[^[:space:]@]+$' then
    raise exception 'introduce_person: A first name, last name and valid email are required'
      using errcode = 'check_violation';
  end if;
  if v_link is not null and v_link !~* '^https?://' then
    raise exception 'introduce_link: Links must be http or https'
      using errcode = 'check_violation';
  end if;

  -- The key the careers site takes too, so two arrivals for one address in the
  -- same moment cannot create the person twice.
  perform pg_advisory_xact_lock(hashtextextended(p_org::text || lower(v_email::text), 0));

  select canonical_candidate(ce.candidate_id) into v_candidate
    from candidate_email ce join candidate c on c.id = ce.candidate_id
   where ce.org_id = p_org and ce.email = v_email and c.redacted_at is null
   order by ce.is_primary desc, ce.created_at
   limit 1;
  v_known := v_candidate is not null;

  select cs.id into v_source from candidate_source cs
   where cs.org_id = p_org and cs.kind = p_source_kind and cs.is_active
   order by cs.created_at, cs.id limit 1;
  if v_source is null then
    insert into candidate_source (org_id, kind, name)
    values (p_org, p_source_kind, initcap(replace(p_source_kind::text, '_', ' ')))
    on conflict (org_id, name) do nothing
    returning id into v_source;
  end if;

  -- An existing record is never edited: the person introducing them is not the
  -- person, and a recruiter's corrections are not theirs to overwrite.
  if v_candidate is null then
    insert into candidate (org_id, first_name, last_name, source_id, created_by)
    values (p_org, v_first, v_last, v_source, p_actor_user)
    returning id into v_candidate;
    insert into candidate_email (org_id, candidate_id, email, is_primary)
    values (p_org, v_candidate, v_email, true);
    if v_phone is not null then
      insert into candidate_phone (org_id, candidate_id, phone, is_primary)
      values (p_org, v_candidate, left(v_phone, 50), true);
    end if;
    if v_link is not null then
      insert into candidate_link (org_id, candidate_id, kind, url)
      values (p_org, v_candidate, 'linkedin', left(v_link, 500))
      on conflict (candidate_id, url) do nothing;
    end if;
  end if;

  -- Someone already on this role's pipeline stays exactly where they are.
  select a.id into v_application from application a
   where a.candidate_id = any(candidate_family(v_candidate)) and a.job_id = p_job
     and a.status in ('active', 'on_hold')
   order by a.applied_at desc limit 1;
  v_on_role := v_application is not null;

  if v_application is null then
    insert into application (org_id, candidate_id, job_id, source_id, created_by)
    values (p_org, v_candidate, p_job, v_source, p_actor_user)
    returning id into v_application;
    insert into decision (org_id, application_id, decision_type, to_stage_id,
                          actor_kind, actor_user_id)
    values (p_org, v_application, 'apply', v_stage, p_actor_kind,
            case when p_actor_kind = 'user' then p_actor_user end);
  end if;

  return query select v_candidate, v_application, v_on_role, v_known;
end $$;
revoke all on function introduce_candidate(
  uuid, uuid, text, text, citext, text, text, source_kind, actor_kind, uuid) from public;

-- ---------------------------------------------------------------------------
-- A sourcer
-- ---------------------------------------------------------------------------

-- plpgsql, not sql: can_run_outreach reaches this from the outreach policies,
-- which call it for every row (db/test/test_policy_helpers.py).
create function can_source_for_job(p_job uuid) returns boolean
language plpgsql stable security definer set search_path = public, pg_temp as $$
begin
  return exists (
    select 1 from job_team_member t
      join membership m on m.org_id = t.org_id and m.user_id = t.user_id
      join job j on j.id = t.job_id
     where t.job_id = p_job and t.org_id = current_org_id()
       and t.user_id = current_user_id() and t.role = 'sourcer'
       and m.is_active and j.status = 'open'
  );
end $$;

create function is_sourcer() returns boolean
language plpgsql stable security definer set search_path = public, pg_temp as $$
begin
  return exists (
    select 1 from job_team_member t
      join membership m on m.org_id = t.org_id and m.user_id = t.user_id
     where t.org_id = current_org_id() and t.user_id = current_user_id()
       and t.role = 'sourcer' and m.is_active
  );
end $$;

-- The roles a sourcer may introduce someone to, with enough to tell them
-- apart. Confidential roles only where they can already see them.
create function sourceable_jobs()
returns table (job_id uuid, title text, reference text, department text,
               is_remote boolean, locations text[])
language sql stable security definer set search_path = public, pg_temp as $$
  select j.id, j.title, j.reference, d.name, j.is_remote,
         coalesce((select array_agg(l.name order by l.name)
                     from job_location jl join location l on l.id = jl.location_id
                    where jl.job_id = j.id), '{}')
    from job j
    left join department d on d.id = j.department_id
   where j.org_id = current_org_id() and j.status = 'open'
     and can_source_for_job(j.id)
     and exists (select 1 from job_stage s where s.job_id = j.id and not s.is_terminal)
   order by j.title, j.reference;
$$;

-- One act, the same as a referral or an agency submission, with the sourcer
-- recorded as the person who found them.
create function source_candidate(
  p_job uuid, p_first_name text, p_last_name text, p_email citext,
  p_phone text, p_linkedin_url text, p_note text
) returns table (out_candidate_id uuid, out_application_id uuid,
                 out_already_on_role boolean, out_known_before boolean)
language plpgsql security definer set search_path = public, pg_temp as $$
declare v_org uuid := current_org_id(); v_user uuid := current_user_id(); v record;
begin
  if v_org is null or v_user is null or not can_source_for_job(p_job) then
    raise exception 'You are not sourcing for that role' using errcode = 'insufficient_privilege';
  end if;
  select * into v from introduce_candidate(
    v_org, p_job, p_first_name, p_last_name, p_email, p_phone, p_linkedin_url,
    'sourced'::source_kind, 'user'::actor_kind, v_user);

  -- Why they are worth a look, for the recruiter picking them up. A note has
  -- exactly one target (0006), and the application is the one that matters:
  -- it is the role this person was found for.
  if nullif(trim(p_note), '') is not null and not v.out_already_on_role then
    insert into note (org_id, application_id, author_id, body_md, visibility)
    values (v_org, v.out_application_id, v_user, left(trim(p_note), 4000), 'team');
  end if;

  insert into audit_log (org_id, actor_kind, actor_user_id, action, entity_type, entity_id, after)
  values (v_org, 'user', v_user, 'source_candidate', 'application',
          v.out_application_id,
          jsonb_build_object('job_id', p_job, 'candidate_id', v.out_candidate_id,
                             'already_on_role', v.out_already_on_role,
                             'known_before', v.out_known_before));
  return query select v.out_candidate_id, v.out_application_id,
                      v.out_already_on_role, v.out_known_before;
end $$;

do $$ declare f text; begin
  foreach f in array array[
    'can_source_for_job(uuid)', 'is_sourcer()', 'sourceable_jobs()',
    'source_candidate(uuid, text, text, citext, text, text, text)'
  ] loop
    execute format('revoke all on function %s from public', f);
    execute format('grant execute on function %s to ats_app', f);
  end loop;
end $$;

-- Reaching the people they are sourcing is the other half of the job. Outreach
-- still only touches candidates the caller can see, which for a sourcer means
-- the ones on the roles they source for.
create or replace function can_run_outreach() returns boolean
language plpgsql stable security definer set search_path = public, pg_temp as $$
begin
  return exists (select 1 from membership m
                  where m.org_id = current_org_id() and m.user_id = current_user_id()
                    and m.is_active and m.role in ('owner', 'admin', 'recruiter'))
      or is_sourcer();
end $$;
