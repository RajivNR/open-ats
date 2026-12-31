-- The candidate's side, continued: job alerts and the talent community,
-- telling candidates where they stand and what comes next, and counting how
-- people move through the careers site.

-- ---------------------------------------------------------------------------
-- Job alerts and the talent community
-- ---------------------------------------------------------------------------

-- Per organization: whether visitors may sign up, and the talent pool people
-- who join the community are kept in.
create table job_alert_setting (
  org_id          uuid primary key references organization(id) on delete cascade,
  enabled         boolean not null default true,
  community_pool  uuid references talent_pool(id) on delete set null,
  updated_by      uuid references app_user(id) on delete set null,
  updated_at      timestamptz not null default now()
);
alter table job_alert_setting enable row level security;
alter table job_alert_setting force row level security;
create policy tenant_isolation on job_alert_setting
  using (org_id = current_org_id()) with check (org_id = current_org_id());
create policy job_alert_setting_admin_insert on job_alert_setting as restrictive
  for insert with check (is_org_admin());
create policy job_alert_setting_admin_update on job_alert_setting as restrictive
  for update using (is_org_admin()) with check (is_org_admin());
grant select, insert, update on job_alert_setting to ats_app;
-- Someone who asked to be emailed about jobs like these. Personal data: kept
-- only while wanted. Unconfirmed sign-ups go after a week (job_alert_tidy),
-- and stopping deletes the alert there and then.
create table job_alert (
  id               uuid primary key default uuid_generate_v7(),
  org_id           uuid not null references organization(id) on delete cascade,
  email            citext not null,
  name             text check (name is null or length(name) <= 200),
  department_id    uuid references department(id) on delete set null,
  -- A city or country to match against the job's places; remote jobs always match.
  place            text check (place is null or length(btrim(place)) between 1 and 100),
  keywords         text check (keywords is null or length(btrim(keywords)) between 1 and 200),
  join_community   boolean not null default false,
  confirmed_at     timestamptz,
  candidate_id     uuid references candidate(id) on delete set null,
  last_sent_at     timestamptz,
  created_at       timestamptz not null default now(),
  unique (org_id, email)
);
alter table job_alert enable row level security;
alter table job_alert force row level security;
create policy tenant_isolation on job_alert
  using (org_id = current_org_id()) with check (org_id = current_org_id());
-- The team sees how many; the list itself is administrators', who can remove
-- someone who asks.
create policy job_alert_admin_read on job_alert as restrictive for select using (is_org_admin());
create policy job_alert_admin_delete on job_alert as restrictive for delete using (is_org_admin());
grant select, delete on job_alert to ats_app;

-- The links in the emails, each a secret kept only as its hash. The
-- confirmation link carries the choices it confirms; once confirmed, and in
-- every alert email, a link just opens the alert to change or stop it. So a
-- stranger who signs up someone else's address changes nothing until the
-- owner of the address agrees.
create table job_alert_link (
  token_hash  char(64) primary key,
  alert_id    uuid not null references job_alert(id) on delete cascade,
  changes     jsonb,
  created_at  timestamptz not null default now()
);
create index on job_alert_link (alert_id);
alter table job_alert_link enable row level security;
alter table job_alert_link force row level security;
create policy job_alert_link_none on job_alert_link using (false);

-- Which jobs each alert has already been told about.
create table job_alert_sent (
  alert_id uuid not null references job_alert(id) on delete cascade,
  job_id   uuid not null references job(id) on delete cascade,
  sent_at  timestamptz not null default now(),
  primary key (alert_id, job_id)
);
alter table job_alert_sent enable row level security;
alter table job_alert_sent force row level security;
create policy job_alert_sent_none on job_alert_sent using (false);

-- A visitor signs up on the careers site. A new address gets an unconfirmed
-- alert; an address already confirmed keeps its alert as it is, and what was
-- asked waits in the link until confirmed. The answer never says which. The
-- caller writes the confirmation email, because only it knows the link.
create function job_alert_sign_up(
  p_org uuid, p_email text, p_name text, p_department uuid, p_place text, p_keywords text,
  p_join boolean, p_token_hash text, p_subject text, p_body text
) returns void
language plpgsql security definer set search_path = public, pg_temp as $$
declare
  v_alert   job_alert;
  v_changes jsonb;
begin
  if not coalesce((select enabled from job_alert_setting where org_id = p_org), true) then
    raise exception 'Job alerts are switched off.' using errcode = 'insufficient_privilege';
  end if;
  v_changes := jsonb_build_object(
    'name', nullif(btrim(coalesce(p_name, '')), ''),
    'department_id', (select d.id from department d where d.id = p_department and d.org_id = p_org),
    'place', nullif(btrim(coalesce(p_place, '')), ''),
    'keywords', nullif(btrim(coalesce(p_keywords, '')), ''),
    'join_community', coalesce(p_join, false));
  select * into v_alert from job_alert where org_id = p_org and email = p_email for update;
  if v_alert.id is null then
    insert into job_alert (org_id, email) values (p_org, p_email) returning * into v_alert;
  end if;
  insert into job_alert_link (token_hash, alert_id, changes)
  values (p_token_hash, v_alert.id, v_changes);
  insert into system_email (org_id, purpose, to_address, subject, body_text, send_before)
  values (p_org, 'job_alert_confirm', p_email, left(p_subject, 300), left(p_body, 20000),
          now() + interval '1 day');
end $$;
revoke all on function job_alert_sign_up(uuid, text, text, uuid, text, text, boolean, text, text, text) from public;
grant execute on function job_alert_sign_up(uuid, text, text, uuid, text, text, boolean, text, text, text) to ats_app;

-- Erasing a candidate stops the alerts that were theirs.
create function job_alert_forget_erased() returns trigger
language plpgsql security definer set search_path = public, pg_temp as $$
begin
  delete from job_alert where candidate_id = any(candidate_family(new.id));
  return null;
end $$;
create trigger candidate_erased_alerts after update of redacted_at on candidate
  for each row when (old.redacted_at is null and new.redacted_at is not null)
  execute function job_alert_forget_erased();

-- Following the link in the confirmation email: the choices it carries take
-- effect. Someone who asked to join the community is kept on file: a candidate
-- record (found by address, or made), their consent to be kept on file
-- recorded from the careers site, and a place in the community pool.
create function job_alert_confirm(p_org uuid, p_token_hash text) returns boolean
language plpgsql security definer set search_path = public, pg_temp as $$
declare
  v_link    job_alert_link;
  v_alert   job_alert;
  v_cand    uuid;
  v_pool    uuid;
  v_first   text;
  v_last    text;
begin
  select l.* into v_link from job_alert_link l join job_alert a on a.id = l.alert_id
   where l.token_hash = p_token_hash and a.org_id = p_org for update of l;
  if v_link.alert_id is null then
    return false;
  end if;
  if v_link.changes is not null then
    update job_alert
       set name = v_link.changes->>'name',
           department_id = (v_link.changes->>'department_id')::uuid,
           place = v_link.changes->>'place',
           keywords = v_link.changes->>'keywords',
           join_community = (v_link.changes->>'join_community')::boolean,
           -- New choices count from now: no flood of jobs already published.
           confirmed_at = now()
     where id = v_link.alert_id;
    update job_alert_link set changes = null where token_hash = p_token_hash;
  end if;
  select * into v_alert from job_alert where id = v_link.alert_id;
  perform set_config('ats.org_id', p_org::text, true);
  -- Linked to the candidate with this address, if there is one, so erasing
  -- them stops the alerts too.
  select canonical_candidate(e.candidate_id) into v_cand
    from candidate_email e join candidate c on c.id = e.candidate_id
   where e.org_id = p_org and e.email = v_alert.email and c.redacted_at is null
   order by e.created_at limit 1;
  if v_cand is null and v_alert.join_community then
    v_first := split_part(coalesce(v_alert.name, ''), ' ', 1);
    v_last := nullif(btrim(substr(coalesce(v_alert.name, ''), length(v_first) + 1)), '');
    insert into candidate (org_id, first_name, last_name)
    values (p_org, nullif(v_first, ''), v_last)
    returning id into v_cand;
    insert into candidate_email (org_id, candidate_id, email, is_primary)
    values (p_org, v_cand, v_alert.email, true);
  end if;
  update job_alert set candidate_id = v_cand where id = v_alert.id;
  if v_alert.join_community and v_link.changes is not null then
    insert into consent_record (org_id, candidate_id, purpose, granted, captured_via, evidence)
    values (p_org, v_cand, 'talent_pool', true, 'careers_site',
            jsonb_build_object('job_alert_id', v_alert.id));
    select community_pool into v_pool from job_alert_setting where org_id = p_org;
    if v_pool is not null then
      insert into talent_pool_member (org_id, pool_id, candidate_id, note)
      values (p_org, v_pool, v_cand, 'Joined the talent community on the careers site')
      on conflict (pool_id, candidate_id) do nothing;
    end if;
  end if;
  return true;
end $$;
revoke all on function job_alert_confirm(uuid, text) from public;
grant execute on function job_alert_confirm(uuid, text) to ats_app;

-- What a link in an alert email shows, and stopping. Stopping deletes the
-- alert; someone kept on file stays there until they withdraw that in the
-- portal, which the page says.
create function job_alert_view(p_org uuid, p_token_hash text)
returns table (email text, department_id uuid, department text, place text, keywords text,
               confirmed boolean, in_community boolean)
language sql stable security definer set search_path = public, pg_temp as $$
  select a.email::text, a.department_id, d.name, a.place, a.keywords,
         a.confirmed_at is not null, a.join_community and a.candidate_id is not null
    from job_alert_link l
    join job_alert a on a.id = l.alert_id
    left join department d on d.id = a.department_id
   where a.org_id = p_org and l.token_hash = p_token_hash and l.changes is null
$$;
revoke all on function job_alert_view(uuid, text) from public;
grant execute on function job_alert_view(uuid, text) to ats_app;

-- Changing what an alert asks for from its own link: already the address's
-- owner, so nothing to confirm. Joining the community is not offered here; it
-- needs the consent that comes with signing up.
create function job_alert_change(p_org uuid, p_token_hash text, p_department uuid, p_place text,
                                 p_keywords text) returns boolean
language plpgsql security definer set search_path = public, pg_temp as $$
begin
  update job_alert a
     set department_id = (select d.id from department d where d.id = p_department and d.org_id = p_org),
         place = nullif(btrim(coalesce(p_place, '')), ''),
         keywords = nullif(btrim(coalesce(p_keywords, '')), '')
    from job_alert_link l
   where l.alert_id = a.id and l.token_hash = p_token_hash and l.changes is null
     and a.org_id = p_org and a.confirmed_at is not null;
  return found;
end $$;
revoke all on function job_alert_change(uuid, text, uuid, text, text) from public;
grant execute on function job_alert_change(uuid, text, uuid, text, text) to ats_app;

create function job_alert_stop(p_org uuid, p_token_hash text) returns boolean
language plpgsql security definer set search_path = public, pg_temp as $$
begin
  delete from job_alert a using job_alert_link l
   where l.alert_id = a.id and l.token_hash = p_token_hash and a.org_id = p_org;
  return found;
end $$;
revoke all on function job_alert_stop(uuid, text) from public;
grant execute on function job_alert_stop(uuid, text) to ats_app;

-- For the worker: each confirmed alert with the jobs on the careers site it
-- matches and has not been told about. Matching is plain: the department if
-- one was chosen, the place against the job's cities, countries and place
-- names (remote jobs match any place), and any of the keywords in the job's
-- title or posting.
create function job_alert_matches(p_limit integer)
returns table (alert_id uuid, org_id uuid, email text, name text, org_slug text, org_name text,
               job_id uuid, job_title text, places text, is_remote boolean)
language sql stable security definer set search_path = public, pg_temp as $$
  select a.id, a.org_id, a.email::text, a.name, o.slug, o.name, j.id, j.title,
         (select string_agg(distinct coalesce(l.city, l.name), ', ')
            from job_location jl join location l on l.id = jl.location_id
           where jl.job_id = j.id),
         j.is_remote
    from job_alert a
    join organization o on o.id = a.org_id
    join job j on j.org_id = a.org_id and j.status = 'open' and not j.is_confidential
    join lateral (select p.body_md, p.published_at from job_posting p
                    join posting_channel ch on ch.id = p.channel_id
                   where p.job_id = j.id and p.status = 'published'
                     and ch.kind = 'careers_site' and ch.is_active
                   order by p.published_at desc limit 1) p on true
   where a.confirmed_at is not null
     and coalesce((select s.enabled from job_alert_setting s where s.org_id = a.org_id), true)
     -- Only jobs published since the person last chose what to hear about,
     -- and at most one email a day.
     and p.published_at > a.confirmed_at
     and (a.last_sent_at is null or a.last_sent_at < now() - interval '20 hours')
     and not exists (select 1 from job_alert_sent x where x.alert_id = a.id and x.job_id = j.id)
     and (a.department_id is null or j.department_id = a.department_id)
     and (a.place is null or j.is_remote or exists (
           select 1 from job_location jl join location l on l.id = jl.location_id
            where jl.job_id = j.id
              and (lower(l.city) = lower(a.place) or lower(l.country_code) = lower(a.place)
                   or lower(l.name) = lower(a.place))))
     and (a.keywords is null or exists (
           select 1 from regexp_split_to_table(lower(a.keywords), '[,\s]+') w
            where length(w) >= 2
              and (position(w in lower(j.title)) > 0 or position(w in lower(p.body_md)) > 0)))
   order by a.id, p.published_at
   limit p_limit
$$;
revoke all on function job_alert_matches(integer) from public;
grant execute on function job_alert_matches(integer) to ats_app;

-- The worker writes one email per alert with its new jobs, with a link of
-- its own to change or stop the alert, and remembers the jobs.
create function job_alert_send(p_alert uuid, p_jobs uuid[], p_token_hash text, p_subject text,
                               p_body text) returns void
language plpgsql security definer set search_path = public, pg_temp as $$
begin
  insert into job_alert_sent (alert_id, job_id)
  select p_alert, unnest(p_jobs) on conflict do nothing;
  insert into job_alert_link (token_hash, alert_id) values (p_token_hash, p_alert);
  insert into system_email (org_id, purpose, to_address, subject, body_text, send_before)
  select a.org_id, 'job_alert', a.email, left(p_subject, 300), left(p_body, 20000),
         now() + interval '2 days'
    from job_alert a where a.id = p_alert;
  update job_alert set last_sent_at = now() where id = p_alert;
end $$;
revoke all on function job_alert_send(uuid, uuid[], text, text, text) from public;
grant execute on function job_alert_send(uuid, uuid[], text, text, text) to ats_app;

-- Sign-ups never confirmed are forgotten after a week, and so are choices
-- waiting in a confirmation link nobody followed.
create function job_alert_tidy() returns integer
language plpgsql security definer set search_path = public, pg_temp as $$
declare
  n integer;
begin
  delete from job_alert_link where changes is not null and created_at < now() - interval '7 days';
  delete from job_alert where confirmed_at is null and created_at < now() - interval '7 days';
  get diagnostics n = row_count;
  return n;
end $$;
revoke all on function job_alert_tidy() from public;
grant execute on function job_alert_tidy() to ats_app;

-- How many are signed up, for the team, without the addresses.
create function job_alert_counts()
returns table (confirmed integer, pending integer, community integer)
language sql stable security definer set search_path = public, pg_temp as $$
  select count(*) filter (where confirmed_at is not null)::int,
         count(*) filter (where confirmed_at is null)::int,
         count(*) filter (where confirmed_at is not null and join_community)::int
    from job_alert where org_id = current_org_id()
$$;
revoke all on function job_alert_counts() from public;
grant execute on function job_alert_counts() to ats_app;

-- ---------------------------------------------------------------------------
-- Where they stand, and what comes next
-- ---------------------------------------------------------------------------

-- How each kind of stage is put to candidates: its name, what happens there,
-- and how long it usually takes. Shown in the portal; past that wait, and with
-- updates switched on, the candidate is told they have not been forgotten.
create table candidate_stage_message (
  id            uuid not null unique default uuid_generate_v7(),
  org_id        uuid not null references organization(id) on delete cascade,
  stage_kind    stage_kind not null,
  label         text not null check (length(btrim(label)) between 1 and 60),
  explanation   text check (explanation is null or length(explanation) <= 1000),
  typical_days  integer check (typical_days is null or typical_days between 1 and 90),
  updated_by    uuid references app_user(id) on delete set null,
  updated_at    timestamptz not null default now(),
  primary key (org_id, stage_kind)
);
alter table candidate_stage_message enable row level security;
alter table candidate_stage_message force row level security;
create policy tenant_isolation on candidate_stage_message
  using (org_id = current_org_id()) with check (org_id = current_org_id());
create policy candidate_stage_message_admin_insert on candidate_stage_message as restrictive
  for insert with check (is_org_admin());
create policy candidate_stage_message_admin_update on candidate_stage_message as restrictive
  for update using (is_org_admin()) with check (is_org_admin());
grant select, insert, update on candidate_stage_message to ats_app;
create trigger product_audit after insert or update on candidate_stage_message
  for each row execute function audit_product_change();

create table candidate_update_setting (
  org_id      uuid primary key references organization(id) on delete cascade,
  -- Off until an administrator turns it on: it emails candidates.
  enabled     boolean not null default false,
  updated_by  uuid references app_user(id) on delete set null,
  updated_at  timestamptz not null default now()
);
alter table candidate_update_setting enable row level security;
alter table candidate_update_setting force row level security;
create policy tenant_isolation on candidate_update_setting
  using (org_id = current_org_id()) with check (org_id = current_org_id());
create policy candidate_update_setting_admin_insert on candidate_update_setting as restrictive
  for insert with check (is_org_admin());
create policy candidate_update_setting_admin_update on candidate_update_setting as restrictive
  for update using (is_org_admin()) with check (is_org_admin());
grant select, insert, update on candidate_update_setting to ats_app;

-- The wording in force for a kind of stage: the organization's own, else a default.
create function candidate_stage_wording(p_org uuid, p_kind stage_kind)
returns table (label text, explanation text, typical_days integer)
language plpgsql stable security definer set search_path = public, pg_temp as $$
begin
  return query
    select coalesce(m.label, d.label), coalesce(m.explanation, d.explanation),
           coalesce(m.typical_days, d.typical_days)
      from (values
        ('lead'::stage_kind, 'Under review', 'The team is looking at your profile.', 7),
        ('applied', 'Received', 'We have your application. Someone on the team will read it.', 7),
        ('review', 'Under review', 'The team is reading your application against the role.', 7),
        ('screen', 'First conversation', 'A short call to get to know you and answer your questions.', 5),
        ('assessment', 'Assessment', 'A task or exercise that shows how you work.', 7),
        ('interview', 'Interviews', 'You meet the people you would work with.', 5),
        ('offer', 'Offer', 'We are putting together an offer for you.', 3),
        ('hired', 'Hired', 'Welcome to the team.', null),
        ('archived', 'Closed', null, null)
      ) as d(kind, label, explanation, typical_days)
      left join candidate_stage_message m on m.org_id = p_org and m.stage_kind = d.kind
     where d.kind = p_kind;
end $$;
revoke all on function candidate_stage_wording(uuid, stage_kind) from public;
grant execute on function candidate_stage_wording(uuid, stage_kind) to ats_app;

-- One update per stage someone sits in past its usual wait.
create table candidate_status_update (
  stage_entry_id  uuid primary key references application_stage_entry(id) on delete cascade,
  org_id          uuid not null references organization(id) on delete cascade,
  application_id  uuid not null references application(id) on delete cascade,
  sent_at         timestamptz not null default now()
);
alter table candidate_status_update enable row level security;
alter table candidate_status_update force row level security;
create policy tenant_isolation on candidate_status_update
  using (org_id = current_org_id()) with check (org_id = current_org_id());
create policy candidate_status_update_read on candidate_status_update as restrictive for select
  using (exists (select 1 from application a where a.id = application_id
                  and can_view_job(a.job_id)));
grant select on candidate_status_update to ats_app;

-- Candidates waiting past their stage's usual time, in organizations that send
-- updates: still in the process, with an address, agreeing to be processed,
-- not erased, and not already told for this stage. The emails link to the
-- portal, so a site address is needed.
create function candidate_status_updates(p_base text, p_limit integer) returns integer
language plpgsql security definer set search_path = public, pg_temp as $$
declare
  r record;
  n integer := 0;
begin
  if coalesce(p_base, '') = '' then return 0; end if;
  for r in
    select e.id as entry_id, a.id as application_id, a.org_id, j.title as job_title,
           o.name as org_name, o.slug, w.label, w.explanation, w.typical_days,
           coalesce(c.preferred_name, c.first_name) as first_name,
           (select x.email::text from candidate_email x
             where x.candidate_id = any(candidate_family(c.id))
             order by x.is_primary desc, x.created_at limit 1) as email
      from application a
      join candidate_update_setting s on s.org_id = a.org_id and s.enabled
      join application_stage_entry e on e.application_id = a.id and e.exited_at is null
      join job_stage js on js.id = e.job_stage_id and not js.is_terminal
      join job j on j.id = a.job_id
      join organization o on o.id = a.org_id
      join candidate c on c.id = canonical_candidate(a.candidate_id)
      cross join lateral candidate_stage_wording(a.org_id, js.kind) w
     where a.status = 'active' and c.redacted_at is null and w.typical_days is not null
       and e.entered_at < now() - make_interval(days => w.typical_days)
       and not exists (select 1 from candidate_status_update u where u.stage_entry_id = e.id)
       and not exists (select 1 from consent_record cr
                        where cr.candidate_id = any(candidate_family(c.id))
                          and cr.purpose = 'application_processing'
                          and cr.id = (select z.id from consent_record z
                                        where z.candidate_id = any(candidate_family(c.id))
                                          and z.purpose = 'application_processing'
                                        order by z.occurred_at desc, z.id desc limit 1)
                          and not cr.granted)
     limit p_limit
  loop
    -- Nobody to tell: nothing sent, nothing logged.
    continue when r.email is null;
    insert into candidate_status_update (stage_entry_id, org_id, application_id)
    values (r.entry_id, r.org_id, r.application_id);
    insert into system_email (org_id, purpose, to_address, subject, body_text, send_before)
    values (r.org_id, 'status_update', r.email,
            left('An update on your application for ' || r.job_title, 300),
            'Hello ' || coalesce(r.first_name, 'there') || ',' || E'\n\n'
              || 'A quick note so you are not left wondering: your application for '
              || r.job_title || ' at ' || r.org_name || ' is still with us, at "' || r.label
              || '". It is taking a little longer than usual, and we have not forgotten you.'
              || coalesce(E'\n\n' || r.explanation, '')
              || E'\n\nYou can see where things stand at any time in your candidate portal: '
              || p_base || '/careers/' || r.slug || '/portal'
              || E'\n\n' || r.org_name,
            now() + interval '2 days');
    n := n + 1;
  end loop;
  return n;
end $$;
revoke all on function candidate_status_updates(text, integer) from public;
grant execute on function candidate_status_updates(text, integer) to ats_app;

-- The portal shows each application's stage as candidates are told it: its
-- name, what happens there, how long it usually takes, when they reached it,
-- and the steps ahead. Built on the overview as it stood (0095).
alter function portal_overview(text) rename to portal_overview_before_status;
create function portal_overview(p_session_hash text) returns jsonb
language plpgsql security definer set search_path = public, pg_temp as $$
declare
  v_base jsonb;
begin
  v_base := portal_overview_before_status(p_session_hash);
  if v_base is null or v_base->'applications' is null then
    return v_base;
  end if;
  return v_base || jsonb_build_object('applications', coalesce((
    select jsonb_agg(item.value || coalesce((
             select jsonb_build_object(
               'stage_label', w.label, 'stage_explanation', w.explanation,
               'typical_days', w.typical_days, 'stage_since', e.entered_at,
               'steps', (
                 select coalesce(jsonb_agg(step order by first_position), '[]'::jsonb)
                   from (select (select w2.label from candidate_stage_wording(a.org_id, s.kind) w2)
                                  as step,
                                min(s.position) as first_position
                           from job_stage s
                          where s.job_id = a.job_id and s.kind not in ('lead', 'archived')
                          group by 1) steps),
               'step_now', w.label)
               from application a
               join application_stage_entry e on e.application_id = a.id and e.exited_at is null
               join job_stage js on js.id = e.job_stage_id
               cross join lateral candidate_stage_wording(a.org_id, js.kind) w
              where a.id = (item.value->>'application_id')::uuid
                and a.status in ('active', 'on_hold')), '{}'::jsonb)
           order by item.ordinality)
      from jsonb_array_elements(v_base->'applications') with ordinality item), '[]'::jsonb));
end $$;
revoke all on function portal_overview(text) from public;
grant execute on function portal_overview(text) to ats_app;

-- ---------------------------------------------------------------------------
-- How people move through the careers site
-- ---------------------------------------------------------------------------

-- Counts only: per day, job, where people came from, and step. No cookies, no
-- addresses, nothing about any one person. The browser sends each step once
-- per visit.
create table careers_metric (
  org_id   uuid not null references organization(id) on delete cascade,
  day      date not null,
  job_id   uuid references job(id) on delete cascade,
  -- 'link:<code>', a campaign source, a referring host, or 'direct'.
  source   text not null check (length(source) between 1 and 120),
  event    text not null check (event in ('list_view', 'job_view', 'apply_start',
                                          'step_questions', 'step_send', 'submitted')),
  count    integer not null default 0 check (count >= 0)
);
create unique index careers_metric_key
  on careers_metric (org_id, day, coalesce(job_id, '00000000-0000-0000-0000-000000000000'::uuid),
                     source, event);
alter table careers_metric enable row level security;
alter table careers_metric force row level security;
create policy tenant_isolation on careers_metric using (org_id = current_org_id());
grant select on careers_metric to ats_app;

create function careers_count(p_org uuid, p_job uuid, p_source text, p_event text)
returns void
language plpgsql security definer set search_path = public, pg_temp as $$
begin
  -- A job of another organization, or one not published, counts as the site.
  if p_job is not null and not exists (
       select 1 from job j join job_posting p on p.job_id = j.id and p.status = 'published'
        where j.id = p_job and j.org_id = p_org and not j.is_confidential) then
    p_job := null;
  end if;
  insert into careers_metric (org_id, day, job_id, source, event, count)
  values (p_org, current_date, p_job, left(coalesce(nullif(btrim(p_source), ''), 'direct'), 120),
          p_event, 1)
  on conflict (org_id, day, coalesce(job_id, '00000000-0000-0000-0000-000000000000'::uuid),
               source, event)
  do update set count = careers_metric.count + 1;
end $$;
revoke all on function careers_count(uuid, uuid, text, text) from public;
grant execute on function careers_count(uuid, uuid, text, text) to ats_app;

-- Where each application from the careers site came from, as counted above,
-- so the report can follow a source through to hires.
alter table application_attribution
  add column site_source text check (site_source is null or length(site_source) <= 120);

create function careers_submitted(p_org uuid, p_application uuid, p_source text) returns void
language plpgsql security definer set search_path = public, pg_temp as $$
declare
  v_job uuid;
  v_source text := left(coalesce(nullif(btrim(p_source), ''), 'direct'), 120);
begin
  -- Only an application made in this same transaction.
  select a.job_id into v_job from application a
   where a.id = p_application and a.org_id = p_org and a.created_at = now();
  if v_job is null then
    return;
  end if;
  perform careers_count(p_org, v_job, v_source, 'submitted');
  -- An application nothing was seen for keeps having no attribution row; the
  -- report counts careers site applications without one as direct.
  if v_source <> 'direct' then
    insert into application_attribution (application_id, org_id, job_id, site_source)
    values (p_application, p_org, v_job, v_source)
    on conflict (application_id) do update set site_source = excluded.site_source;
  end if;
end $$;
revoke all on function careers_submitted(uuid, uuid, text) from public;
grant execute on function careers_submitted(uuid, uuid, text) to ats_app;
