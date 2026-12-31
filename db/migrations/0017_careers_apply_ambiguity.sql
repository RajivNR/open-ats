-- 0017_careers_apply_ambiguity.sql
-- Rename careers_apply's output columns.
--
-- The function declared OUT columns called candidate_id and application_id,
-- which are also real column names on half the tables it touches. Postgres
-- cannot tell which one an unqualified reference means, so `where candidate_id
-- is null` inside the function failed at runtime with an ambiguous column
-- reference.
--
-- Qualifying every reference would work and would keep failing this way the
-- next time someone edits the function. Naming the outputs so they cannot
-- collide fixes the class rather than the instance.

drop function if exists careers_apply(uuid, uuid, citext, text, text, text, uuid, text,
                                      uuid, boolean, inet);

create or replace function careers_apply(
  p_org        uuid,
  p_job        uuid,
  p_email      citext,
  p_first_name text,
  p_last_name  text,
  p_phone      text,
  p_document   uuid,
  p_source     text,
  p_notice     uuid,
  p_talent_pool boolean,
  p_ip         inet
) returns table (out_candidate_id uuid, out_application_id uuid)
language plpgsql security definer set search_path = public, pg_temp as $$
declare
  v_candidate uuid;
  v_application uuid;
  v_stage uuid;
  v_source uuid;
begin
  if not exists (
    select 1 from job j
     where j.id = p_job and j.org_id = p_org and j.status = 'open'
  ) then
    raise exception 'That role is not open' using errcode = 'restrict_violation';
  end if;

  -- One person per address. Somebody applying to a second role is the same
  -- candidate, which is what makes their history worth anything.
  select ce.candidate_id into v_candidate
    from candidate_email ce
   where ce.org_id = p_org and ce.email = p_email
   limit 1;

  select cs.id into v_source
    from candidate_source cs
   where cs.org_id = p_org and cs.name = p_source
   limit 1;

  if v_candidate is null then
    insert into candidate (org_id, first_name, last_name, source_id)
    values (p_org, nullif(p_first_name, ''), nullif(p_last_name, ''), v_source)
    returning id into v_candidate;

    insert into candidate_email (org_id, candidate_id, email, is_primary)
    values (p_org, v_candidate, p_email, true);
  else
    -- Fill blanks only. A recruiter who corrected this person's name should not
    -- have it overwritten because they applied again.
    update candidate c
       set first_name = coalesce(c.first_name, nullif(p_first_name, '')),
           last_name  = coalesce(c.last_name, nullif(p_last_name, ''))
     where c.id = v_candidate;
  end if;

  if p_phone is not null and p_phone <> '' then
    insert into candidate_phone (org_id, candidate_id, phone, is_primary)
    values (p_org, v_candidate, p_phone, true)
    on conflict (candidate_id, phone) do nothing;
  end if;

  if p_document is not null then
    update document d
       set candidate_id = v_candidate
     where d.id = p_document and d.org_id = p_org and d.candidate_id is null;
  end if;

  -- Applying twice to the same open role is not two applications.
  select a.id into v_application
    from application a
   where a.candidate_id = v_candidate and a.job_id = p_job and a.status = 'active'
   limit 1;

  if v_application is null then
    insert into application (org_id, candidate_id, job_id, source_id)
    values (p_org, v_candidate, p_job, v_source)
    returning id into v_application;

    select js.id into v_stage
      from job_stage js
     where js.job_id = p_job
     order by js.position
     limit 1;

    -- The application enters through the decision log like everything else, so
    -- its history starts where a recruiter's actions would.
    insert into decision (org_id, application_id, decision_type, to_stage_id, actor_kind)
    values (p_org, v_application, 'apply', v_stage, 'candidate');
  end if;

  -- Consent for the application itself is the lawful basis for processing at
  -- all. Talent pool is separate and optional, because bundling them is how
  -- consent stops meaning anything.
  insert into consent_record (org_id, candidate_id, purpose, granted, notice_id,
                              captured_via, ip_address)
  values (p_org, v_candidate, 'application_processing', true, p_notice,
          'careers_site', p_ip);

  if p_talent_pool then
    insert into consent_record (org_id, candidate_id, purpose, granted, notice_id,
                                captured_via, ip_address)
    values (p_org, v_candidate, 'talent_pool', true, p_notice, 'careers_site', p_ip);
  end if;

  return query select v_candidate, v_application;
end $$;

revoke all on function careers_apply(uuid, uuid, citext, text, text, text, uuid, text,
                                     uuid, boolean, inet) from public;
grant execute on function careers_apply(uuid, uuid, citext, text, text, text, uuid, text,
                                        uuid, boolean, inet) to ats_app;
