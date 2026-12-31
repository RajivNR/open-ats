-- Naukri, beside Indeed and LinkedIn (0082).
--
-- Naukri takes jobs as an XML file in HR-XML terms, fetched over HTTP once
-- the employer's Naukri account manager switches on XML posting for their
-- subscription. Its form asks for an experience range on every job, which
-- is how jobs are written and searched for in India, so jobs gain an
-- optional one: years, minimum and maximum. Applicants from naukri.com (and
-- foundit) are counted against their own sources.

alter table job_board_feed drop constraint job_board_feed_board_check;
alter table job_board_feed add constraint job_board_feed_board_check
  check (board in ('indeed', 'linkedin', 'naukri'));

alter table job
  add column experience_min_years smallint check (experience_min_years between 0 and 50),
  add column experience_max_years smallint check (experience_max_years between 0 and 50),
  add constraint job_experience_range check (
    experience_min_years is null or experience_max_years is null
    or experience_min_years <= experience_max_years);

create or replace function job_board_source(p_org uuid, p_key text)
returns uuid
language plpgsql security definer set search_path = public, pg_temp as $$
declare
  v_name text := case p_key
    when 'indeed' then 'Indeed'
    when 'linkedin' then 'LinkedIn'
    when 'glassdoor' then 'Glassdoor'
    when 'google_jobs' then 'Google for Jobs'
    when 'naukri' then 'Naukri'
    when 'foundit' then 'foundit'
  end;
  v_id uuid;
begin
  if v_name is null then
    return null;
  end if;
  if current_user_id() is not null and p_org is distinct from current_org_id() then
    raise exception 'Not this organization' using errcode = 'insufficient_privilege';
  end if;
  select cs.id into v_id from candidate_source cs where cs.org_id = p_org and cs.name = v_name;
  if v_id is null then
    insert into candidate_source (org_id, kind, name)
    values (p_org, 'job_board', v_name)
    on conflict (org_id, name) do nothing
    returning id into v_id;
    if v_id is null then
      select cs.id into v_id from candidate_source cs where cs.org_id = p_org and cs.name = v_name;
    end if;
  end if;
  return v_id;
end $$;
