-- 0143_one_progress_rule.sql
-- What someone outside the hiring team is told about a person they put
-- forward, written once instead of twice.
--
-- A referrer (0047) and an agency (0138) see the same four-or-five word
-- answer, deliberately coarse: whether anyone has acted, and how it ended,
-- never the stage, the score or the reason. The rule was written out in
-- my_referrals() and then again in agency_overview(), which is two places to
-- change the day "in process" should mean something else, and two places for
-- them to drift apart.
--
-- Not granted to ats_app on purpose. It answers about any application id it is
-- given, so only the security definer functions that have already established
-- who is asking may call it; they run as this function's owner and need no
-- grant. A direct caller would be asking about applications it cannot see.

create function introduction_progress(p_application uuid, p_already_on_role boolean default false)
returns text
language sql stable set search_path = public, pg_temp as $$
  select case
    -- The organization was already considering them: the introduction added
    -- nothing, and how they are doing is not the introducer's to watch.
    when p_already_on_role then 'already_on_role'
    when a.id is null then 'not_progressing'
    when a.status = 'hired' then 'hired'
    when a.status in ('rejected', 'withdrawn') then 'not_progressing'
    -- Anything beyond the application itself means somebody has picked it up.
    when exists (select 1 from decision d
                  where d.application_id = a.id and d.decision_type <> 'apply')
      then 'in_process'
    else 'submitted'
  end
  from (select p_application as id) wanted
  left join application a on a.id = wanted.id;
$$;
revoke all on function introduction_progress(uuid, boolean) from public;

-- ---------------------------------------------------------------------------
-- The two callers
-- ---------------------------------------------------------------------------

create or replace function my_referrals()
returns table (referral_id uuid, job_id uuid, job_title text, candidate_name text,
               submitted_at timestamptz, progress text)
language sql stable security definer set search_path = public, pg_temp as $$
 select r.id, r.job_id, j.title,
        case when c.redacted_at is null then
          coalesce(r.candidate_name, nullif(trim(concat_ws(' ', c.first_name, c.last_name)), ''))
        end,
        r.created_at,
        introduction_progress(r.application_id)
   from referral r
   join job j on j.id = r.job_id
   left join candidate c on c.id = r.candidate_id
  where r.org_id = current_org_id() and r.referred_by = current_user_id()
    and is_referring_member()
  order by r.created_at desc, r.id desc;
$$;

create or replace function agency_overview(p_session_hash text) returns jsonb
language plpgsql security definer set search_path = public, pg_temp as $$
declare v record;
begin
  select * into v from agency_session_for(p_session_hash);
  return jsonb_build_object(
    'organization_name', (select name from organization where id = v.org_id),
    'organization_slug', (select slug::text from organization where id = v.org_id),
    'agency_name', (select name from agency where id = v.agency_id),
    'contact_name', (select full_name from agency_contact where id = v.contact_id),
    'email', (select email::text from agency_contact where id = v.contact_id),
    'jobs', coalesce((
      select jsonb_agg(jsonb_build_object(
               'job_id', j.id, 'title', j.title, 'reference', j.reference,
               'department', d.name, 'is_remote', j.is_remote,
               'employment_type', j.employment_type::text,
               'locations', coalesce((select jsonb_agg(l.name order by l.name)
                                        from job_location jl join location l on l.id = jl.location_id
                                       where jl.job_id = j.id), '[]'::jsonb),
               'description_md', j.description_md)
             order by j.title, j.reference)
        from agency_job aj
        join job j on j.id = aj.job_id
        left join department d on d.id = j.department_id
       where aj.agency_id = v.agency_id and j.status = 'open'
         and exists (select 1 from job_stage s where s.job_id = j.id and not s.is_terminal)
    ), '[]'::jsonb),
    'submissions', coalesce((
      select jsonb_agg(jsonb_build_object(
               'submission_id', s.id, 'job_id', s.job_id, 'job_title', j.title,
               'candidate_name', case when c.redacted_at is null then s.candidate_name end,
               'submitted_by', k.full_name, 'submitted_at', s.created_at,
               'progress', introduction_progress(s.application_id, s.already_on_role))
             order by s.created_at desc, s.id desc)
        from agency_submission s
        join job j on j.id = s.job_id
        join candidate c on c.id = s.candidate_id
        left join agency_contact k on k.id = s.contact_id
       where s.agency_id = v.agency_id
    ), '[]'::jsonb)
  );
end $$;
