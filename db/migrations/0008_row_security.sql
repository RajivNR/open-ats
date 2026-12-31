-- 0008_row_security.sql
-- Tenant isolation in the database rather than in every query.
--
-- The application connects as ats_app, which owns nothing and therefore cannot
-- bypass these policies. It sets two settings per request. A forgotten WHERE
-- clause then returns nothing instead of returning another organization's
-- candidates, which is the failure mode worth engineering against.

do $$
begin
  if not exists (select 1 from pg_roles where rolname = 'ats_app') then
    create role ats_app nologin;
  end if;
end $$;

create or replace function current_org_id() returns uuid
language sql stable as $$
  select nullif(current_setting('ats.org_id', true), '')::uuid;
$$;

create or replace function current_user_id() returns uuid
language sql stable as $$
  select nullif(current_setting('ats.user_id', true), '')::uuid;
$$;

-- Every table carrying org_id gets the same policy. Generated rather than
-- written out, so a table added later cannot be forgotten: the test suite
-- re-runs this query and fails if any org-scoped table lacks RLS.
do $$
declare
  t record;
begin
  for t in
    select c.relname
      from pg_class c
      join pg_namespace n on n.oid = c.relnamespace
      join pg_attribute a on a.attrelid = c.oid
     where n.nspname = 'public'
       and c.relkind in ('r', 'p')
       and a.attname = 'org_id'
       and not a.attisdropped
     order by c.relname
  loop
    execute format('alter table public.%I enable row level security', t.relname);
    execute format('alter table public.%I force row level security', t.relname);
    execute format(
      'create policy tenant_isolation on public.%I
         using (org_id = current_org_id())
         with check (org_id = current_org_id())', t.relname);
    execute format('grant select, insert, update, delete on public.%I to ats_app', t.relname);
  end loop;
end $$;

-- Tables keyed on something other than org_id.
alter table organization enable row level security;
alter table organization force row level security;
create policy tenant_isolation on organization
  using (id = current_org_id())
  with check (id = current_org_id());
grant select, update on organization to ats_app;

-- A user row is visible to a session that shares an organization with it.
alter table app_user enable row level security;
alter table app_user force row level security;
create policy visible_to_shared_org on app_user
  using (
    exists (
      select 1 from membership m
       where m.user_id = app_user.id
         and m.org_id = current_org_id()
    )
  )
  with check (id = current_user_id());
grant select, insert, update on app_user to ats_app;

grant select, insert, update, delete on note_mention to ats_app;

-- ---------------------------------------------------------------------------
-- EEO is stricter than tenancy
-- ---------------------------------------------------------------------------

-- A restrictive policy is ANDed with the permissive tenant policy rather than
-- ORed, so this narrows access instead of widening it. Being in the right
-- organization is not sufficient; the grant is per member and deliberate.
create policy eeo_requires_grant on eeo_response
  as restrictive
  using (
    exists (
      select 1 from membership m
       where m.org_id = current_org_id()
         and m.user_id = current_user_id()
         and m.is_active
         and m.can_view_eeo
    )
  );

-- The AI register is read-only to the application. Runs, components and reviews
-- are inserted, never revised; correcting one means recording another.
revoke update, delete on model_run, score_component, consent_record, decision
  from ats_app;

grant usage on schema public to ats_app;
grant execute on all functions in schema public to ats_app;
