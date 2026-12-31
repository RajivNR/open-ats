-- Candidates, continued: searches people keep and are told about, and pairs of
-- records an administrator has looked at and found to be different people.
--
-- The activity timeline, bulk actions and rediscovering past candidates need
-- no tables of their own: they read and write what already exists, under the
-- policies already on it.

-- ---------------------------------------------------------------------------
-- Saved searches
-- ---------------------------------------------------------------------------

-- A search on the Candidates page kept under a name, by and for one person.
-- `filters` holds what the page puts in its address: q, status, job_id,
-- stage_id, source_id, skill, tag_id, unreviewed_only.
create table saved_search (
  id              uuid primary key default uuid_generate_v7(),
  org_id          uuid not null references organization(id) on delete cascade,
  user_id         uuid not null references app_user(id) on delete cascade,
  name            text not null check (length(btrim(name)) between 1 and 120),
  filters         jsonb not null default '{}' check (jsonb_typeof(filters) = 'object'),
  -- Email the owner, at most daily, when new people match.
  alert           boolean not null default false,
  -- "New" on the page means added or applied since the owner last opened it.
  last_viewed_at  timestamptz not null default now(),
  -- Background work: when it last looked, and when it last emailed.
  last_checked_at timestamptz,
  last_alerted_at timestamptz,
  created_at      timestamptz not null default now(),
  updated_at      timestamptz not null default now()
);
create unique index saved_search_name on saved_search (org_id, user_id, lower(btrim(name)));
create index saved_search_alerting on saved_search (last_checked_at) where alert;

alter table saved_search enable row level security;
alter table saved_search force row level security;
create policy tenant_isolation on saved_search
  using (org_id = current_org_id()) with check (org_id = current_org_id());
-- Each person's searches are their own.
create policy saved_search_owner on saved_search as restrictive
  using (user_id = current_user_id()) with check (user_id = current_user_id());
grant select, insert, update, delete on saved_search to ats_app;

-- Searches whose owners want an email and are due one: alerts on, the owner
-- still an active member who takes email notifications, not checked in the
-- last hour and not emailed in the last day. `since` is when new begins.
create function saved_search_alerts_due(p_limit integer)
returns table (id uuid, org_id uuid, user_id uuid, name text, filters jsonb, since timestamptz)
language sql security definer set search_path = public, pg_temp as $$
  select s.id, s.org_id, s.user_id, s.name, s.filters,
         coalesce(s.last_alerted_at, s.created_at)
    from saved_search s
    join app_user u on u.id = s.user_id
    join membership m on m.user_id = s.user_id and m.org_id = s.org_id and m.is_active
   where s.alert and u.is_active and u.email_notifications
     and (s.last_checked_at is null or s.last_checked_at < now() - interval '1 hour')
     and (s.last_alerted_at is null or s.last_alerted_at < now() - interval '23 hours')
   order by s.last_checked_at nulls first
   limit p_limit
$$;
revoke all on function saved_search_alerts_due(integer) from public;
grant execute on function saved_search_alerts_due(integer) to ats_app;

-- Record a check; with something found, queue the owner's email too.
create function saved_search_checked(p_id uuid, p_found integer, p_subject text, p_body text)
returns void
language plpgsql security definer set search_path = public, pg_temp as $$
begin
  if p_found > 0 then
    insert into system_email (org_id, purpose, to_address, subject, body_text, send_before)
    select s.org_id, 'saved_search', u.email, left(p_subject, 300), left(p_body, 20000),
           now() + interval '1 day'
      from saved_search s join app_user u on u.id = s.user_id
     where s.id = p_id;
    update saved_search set last_checked_at = now(), last_alerted_at = now() where id = p_id;
  else
    update saved_search set last_checked_at = now() where id = p_id;
  end if;
end $$;
revoke all on function saved_search_checked(uuid, integer, text, text) from public;
grant execute on function saved_search_checked(uuid, integer, text, text) to ats_app;

-- ---------------------------------------------------------------------------
-- Possible duplicates
-- ---------------------------------------------------------------------------

-- Two records an administrator looked at and decided are different people, so
-- the duplicate finder stops offering them. Stored with the smaller id first.
create table candidate_distinct_pair (
  id          uuid primary key default uuid_generate_v7(),
  org_id      uuid not null references organization(id) on delete cascade,
  first_id    uuid not null references candidate(id) on delete cascade,
  second_id   uuid not null references candidate(id) on delete cascade,
  decided_by  uuid references app_user(id) on delete set null,
  decided_at  timestamptz not null default now(),
  unique (org_id, first_id, second_id),
  check (first_id < second_id)
);
alter table candidate_distinct_pair enable row level security;
alter table candidate_distinct_pair force row level security;
create policy tenant_isolation on candidate_distinct_pair
  using (org_id = current_org_id()) with check (org_id = current_org_id());
-- Merging is administrators' work (0036), and so is deciding not to.
create policy candidate_distinct_pair_admin on candidate_distinct_pair as restrictive
  using (is_org_admin()) with check (is_org_admin());
grant select, insert, delete on candidate_distinct_pair to ats_app;
create trigger product_audit after insert or delete on candidate_distinct_pair
  for each row execute function audit_product_change();

-- ---------------------------------------------------------------------------
-- Exporting people
-- ---------------------------------------------------------------------------

-- Personal data leaving as a spreadsheet is recorded: who, when, and whom.
create function record_candidate_export(p_ids uuid[]) returns void
language plpgsql security definer set search_path = public, pg_temp as $$
begin
  if current_user_id() is null or current_org_id() is null then
    raise exception 'no tenant context' using errcode = 'insufficient_privilege';
  end if;
  insert into audit_log (org_id, actor_kind, actor_user_id, action, entity_type, after)
  values (current_org_id(), 'user', current_user_id(), 'export', 'candidate',
          jsonb_build_object('count', cardinality(p_ids), 'candidate_ids', to_jsonb(p_ids)));
end $$;
revoke all on function record_candidate_export(uuid[]) from public;
grant execute on function record_candidate_export(uuid[]) to ats_app;
