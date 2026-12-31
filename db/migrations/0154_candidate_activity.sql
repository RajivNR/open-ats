-- 0154_candidate_activity.sql
-- Keep each candidate's latest application activity, so search can order by it
-- without aggregating every application on every search.
--
-- Candidate search orders by recent activity. Until now it worked that out per
-- search: every application the caller could see, grouped by candidate, then
-- every visible candidate sorted, before the first 25 could be picked. At
-- 100,000 profiles that was most of a blank search (see
-- docs/reports/2026-11-22-search-and-reports-load.md).
--
-- The stored value covers every application in the family, including ones on
-- jobs the reader cannot see. Decided 22 November 2026: ordering may reflect
-- that activity. What a reader is shown is not: search still displays the
-- latest activity on applications they can see.
--
-- A separate table rather than a column on candidate: an activity change is
-- not an edit to the profile, so it must not move candidate.updated_at or write
-- a product audit row for every stage move.
--
-- Family means what search already used: a profile and the profiles merged
-- into it (one level, as candidate_family() and the search query).

create table candidate_activity (
  candidate_id     uuid primary key references candidate(id) on delete cascade,
  org_id           uuid not null references organization(id) on delete cascade,
  last_activity_at timestamptz
);
create index candidate_activity_recent_idx
  on candidate_activity (org_id, last_activity_at desc nulls last, candidate_id);

alter table candidate_activity enable row level security;
alter table candidate_activity force row level security;
-- Read only inside the tenant; search joins it to candidate, whose own policy
-- decides who appears. Only the triggers below write it.
create policy tenant_isolation on candidate_activity
  using (org_id = (select current_org_id()))
  with check (org_id = (select current_org_id()));
grant select on candidate_activity to ats_app;

create function refresh_candidate_activity(p_org uuid, p_candidate uuid)
returns void language plpgsql security definer set search_path = public, pg_temp as $$
declare
  v_root uuid;
begin
  if p_candidate is null then return; end if;
  select winner_id into v_root from candidate_merge
   where loser_id = p_candidate and org_id = p_org;
  v_root := coalesce(v_root, p_candidate);
  insert into candidate_activity (candidate_id, org_id, last_activity_at)
  select v_root, p_org, (
    select max(a.last_activity_at) from application a
     where a.org_id = p_org and a.candidate_id = any(array[v_root] || array(
       select cm.loser_id from candidate_merge cm
        where cm.winner_id = v_root and cm.org_id = p_org)))
  where exists (select 1 from candidate where id = v_root)
  on conflict (candidate_id) do update
    set last_activity_at = excluded.last_activity_at
    where candidate_activity.last_activity_at is distinct from excluded.last_activity_at;
end;
$$;
revoke all on function refresh_candidate_activity(uuid, uuid) from public;

create function candidate_activity_from_application() returns trigger
language plpgsql security definer set search_path = public, pg_temp as $$
begin
  if tg_op in ('INSERT', 'UPDATE') then
    perform refresh_candidate_activity(new.org_id, new.candidate_id);
  end if;
  if tg_op = 'DELETE'
     or (tg_op = 'UPDATE' and old.candidate_id is distinct from new.candidate_id) then
    perform refresh_candidate_activity(old.org_id, old.candidate_id);
  end if;
  return null;
end;
$$;
create trigger candidate_activity_application
  after insert or delete or update of last_activity_at, candidate_id on application
  for each row execute function candidate_activity_from_application();

create function candidate_activity_from_candidate() returns trigger
language plpgsql security definer set search_path = public, pg_temp as $$
begin
  insert into candidate_activity (candidate_id, org_id) values (new.id, new.org_id)
  on conflict (candidate_id) do nothing;
  return null;
end;
$$;
create trigger candidate_activity_candidate
  after insert on candidate
  for each row execute function candidate_activity_from_candidate();

create function candidate_activity_from_merge() returns trigger
language plpgsql security definer set search_path = public, pg_temp as $$
begin
  perform refresh_candidate_activity(new.org_id, new.winner_id);
  return null;
end;
$$;
create trigger candidate_activity_merge
  after insert on candidate_merge
  for each row execute function candidate_activity_from_merge();

-- One grouped pass; a per-candidate subquery took minutes at 100,000 profiles.
insert into candidate_activity (candidate_id, org_id, last_activity_at)
select c.id, c.org_id, latest.at
  from candidate c
  left join (
    select coalesce(cm.winner_id, a.candidate_id) as id, max(a.last_activity_at) as at
      from application a
      left join candidate_merge cm on cm.loser_id = a.candidate_id and cm.org_id = a.org_id
     group by coalesce(cm.winner_id, a.candidate_id)
  ) latest on latest.id = c.id;
