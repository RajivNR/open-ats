-- Blind review: hiding who a candidate is from chosen roles while they screen
-- and review, so the work is judged before the person is known.
--
-- An administrator picks the roles it applies to (interviewers, hiring
-- managers, recruiters); owners and administrators always see everything.
-- Those reviewers see "Candidate 4F2A" instead of a name, with no photo,
-- contact details or links, on the board, profiles, interviews, notes,
-- debriefs and their Overview. Each reviewer can reveal a candidate when they
-- need to; the reveal is kept, so it is asked once, and written to the audit
-- log, so it can be seen who looked and when.
--
-- This hides identity on screen, as a review discipline. The data API still
-- returns names to anyone allowed to read them.

create table blind_review_setting (
  org_id     uuid primary key references organization(id) on delete cascade,
  roles      text[] not null default '{}'
             check (roles <@ array['interviewer', 'hiring_manager', 'recruiter']::text[]),
  updated_by uuid references app_user(id) on delete set null,
  updated_at timestamptz not null default now()
);
create trigger blind_review_setting_updated_at before update on blind_review_setting
  for each row execute function set_updated_at();
alter table blind_review_setting enable row level security;
alter table blind_review_setting force row level security;
create policy tenant_isolation on blind_review_setting
  using (org_id = current_org_id()) with check (org_id = current_org_id());
create policy blind_review_admin on blind_review_setting as restrictive for all
  using (is_org_admin()) with check (is_org_admin());
grant select, insert, update on blind_review_setting to ats_app;
create trigger product_audit after insert or update on blind_review_setting
  for each row execute function audit_product_change();

create table candidate_reveal (
  org_id       uuid not null references organization(id) on delete cascade,
  user_id      uuid not null references app_user(id) on delete cascade,
  candidate_id uuid not null references candidate(id) on delete cascade,
  revealed_at  timestamptz not null default now(),
  primary key (user_id, candidate_id)
);
alter table candidate_reveal enable row level security;
alter table candidate_reveal force row level security;
create policy tenant_isolation on candidate_reveal
  using (org_id = current_org_id()) with check (org_id = current_org_id());
create policy candidate_reveal_own on candidate_reveal as restrictive for select
  using (user_id = current_user_id() or is_org_admin());
grant select on candidate_reveal to ats_app;

-- Whether the person signed in reviews blind.
create function blind_review_applies() returns boolean
language plpgsql stable security definer set search_path = public, pg_temp as $$
begin
  return exists (
    select 1 from blind_review_setting s
      join membership m on m.org_id = s.org_id and m.user_id = current_user_id() and m.is_active
     where s.org_id = current_org_id() and m.role::text = any(s.roles));
end $$;

create function reveal_candidate(p_candidate uuid) returns void
language plpgsql security definer set search_path = public, pg_temp as $$
declare v_candidate uuid := canonical_candidate(p_candidate);
begin
  if current_user_id() is null or not can_access_candidate(v_candidate) then
    raise exception 'You cannot see this candidate' using errcode = 'insufficient_privilege';
  end if;
  insert into candidate_reveal (org_id, user_id, candidate_id)
  values (current_org_id(), current_user_id(), v_candidate)
  on conflict (user_id, candidate_id) do nothing;
  if found then
    insert into audit_log (org_id, actor_kind, actor_user_id, action, entity_type, entity_id)
    values (current_org_id(), 'user', current_user_id(), 'candidate_revealed', 'candidate', v_candidate);
  end if;
end $$;

do $$ declare f text; begin
  foreach f in array array['blind_review_applies()', 'reveal_candidate(uuid)'] loop
    execute format('revoke all on function %s from public', f);
    execute format('grant execute on function %s to ats_app', f);
  end loop;
end $$;
