-- Importing candidates from Greenhouse, Lever, Ashby and Workable.
--
-- An administrator starts an import with the other system's API key. The
-- worker reads one page of people per pass (ats.core.candidate_imports), as
-- the administrator, so row-level security and the usual duplicate checks
-- apply to every person it adds. The key is sealed by the application and
-- removed when the import ends, however it ends.
--
-- candidate_import_link remembers which outside record became which candidate,
-- so an import run again, or resumed, never adds the same person twice.

create table candidate_import (
  id                 uuid primary key default uuid_generate_v7(),
  org_id             uuid not null references organization(id) on delete cascade,
  source             text not null check (source in ('greenhouse', 'lever', 'ashby', 'workable')),
  -- Workable's account name; empty for the others.
  account            text not null default '' check (length(account) <= 63),
  credentials_sealed text,
  include_cvs        boolean not null default true,
  status             text not null default 'queued'
                     check (status in ('queued', 'running', 'done', 'failed', 'cancelled')),
  cursor             text,
  pages              integer not null default 0,
  imported           integer not null default 0,
  duplicates         integer not null default 0,
  skipped            integer not null default 0,
  cvs                integer not null default 0,
  failed             integer not null default 0,
  last_error         text check (last_error is null or length(last_error) <= 500),
  next_attempt_at    timestamptz not null default now(),
  created_by         uuid not null references app_user(id),
  created_at         timestamptz not null default now(),
  started_at         timestamptz,
  finished_at        timestamptz,
  updated_at         timestamptz not null default now(),
  -- The key is only ever kept while the import can still use it.
  check (status in ('queued', 'running') or credentials_sealed is null)
);
create trigger candidate_import_updated_at before update on candidate_import
  for each row execute function set_updated_at();
-- One import at a time per organization.
create unique index candidate_import_one_active on candidate_import (org_id)
  where status in ('queued', 'running');
create index on candidate_import (org_id, created_at desc);

create table candidate_import_link (
  org_id       uuid not null references organization(id) on delete cascade,
  source       text not null,
  external_id  text not null check (length(external_id) <= 200),
  candidate_id uuid not null references candidate(id) on delete cascade,
  import_id    uuid references candidate_import(id) on delete set null,
  created_at   timestamptz not null default now(),
  primary key (org_id, source, external_id)
);
create index on candidate_import_link (candidate_id);

alter table candidate_import enable row level security;
alter table candidate_import force row level security;
create policy tenant_isolation on candidate_import
  using (org_id = current_org_id()) with check (org_id = current_org_id());
create policy import_admin on candidate_import as restrictive
  using (is_org_admin()) with check (is_org_admin());
grant select, insert, update on candidate_import to ats_app;

alter table candidate_import_link enable row level security;
alter table candidate_import_link force row level security;
create policy tenant_isolation on candidate_import_link
  using (org_id = current_org_id()) with check (org_id = current_org_id());
grant select, insert on candidate_import_link to ats_app;

-- The worker takes one import that is due, oldest first, and marks it running.
-- A running import whose pass died is picked up again after ten minutes.
create function claim_candidate_import()
returns table (id uuid, org_id uuid, created_by uuid, source text, account text,
               credentials_sealed text, include_cvs boolean, cursor text)
language sql security definer set search_path = public, pg_temp as $$
  update candidate_import c
     set status = 'running', started_at = coalesce(c.started_at, now()),
         next_attempt_at = now() + interval '10 minutes'
   where c.id = (
     select x.id from candidate_import x
      where x.status in ('queued', 'running') and x.next_attempt_at <= now()
      order by x.created_at
      limit 1
      for update skip locked)
  returning c.id, c.org_id, c.created_by, c.source, c.account, c.credentials_sealed,
            c.include_cvs, c.cursor;
$$;

-- After a page: add its counts and move the cursor on, or finish. An import
-- that has ended loses its key.
create function advance_candidate_import(
  p_import uuid, p_cursor text, p_done boolean, p_imported integer, p_duplicates integer,
  p_skipped integer, p_cvs integer, p_failed integer
) returns void language sql security definer set search_path = public, pg_temp as $$
  update candidate_import
     set cursor = p_cursor,
         pages = pages + 1,
         imported = imported + p_imported,
         duplicates = duplicates + p_duplicates,
         skipped = skipped + p_skipped,
         cvs = cvs + p_cvs,
         failed = failed + p_failed,
         last_error = null,
         status = case when p_done then 'done' else status end,
         finished_at = case when p_done then now() end,
         credentials_sealed = case when p_done then null else credentials_sealed end,
         next_attempt_at = now()
   where id = p_import and status = 'running';
$$;

-- A page that could not be read: try again later, or, when the service
-- refused the key, stop.
create function hold_candidate_import(p_import uuid, p_error text, p_stop boolean)
returns void language sql security definer set search_path = public, pg_temp as $$
  update candidate_import
     set last_error = left(p_error, 500),
         status = case when p_stop then 'failed' else status end,
         finished_at = case when p_stop then now() end,
         credentials_sealed = case when p_stop then null else credentials_sealed end,
         next_attempt_at = now() + interval '5 minutes'
   where id = p_import and status = 'running';
$$;

revoke all on function claim_candidate_import(),
  advance_candidate_import(uuid, text, boolean, integer, integer, integer, integer, integer),
  hold_candidate_import(uuid, text, boolean) from public;
grant execute on function claim_candidate_import(),
  advance_candidate_import(uuid, text, boolean, integer, integer, integer, integer, integer),
  hold_candidate_import(uuid, text, boolean) to ats_app;
