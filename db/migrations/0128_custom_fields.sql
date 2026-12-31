-- Custom fields: what an organization records about candidates and jobs
-- beyond what ATS asks, such as a notice period, current pay, a cost centre
-- or a hiring wave.
--
-- Administrators define fields; anyone who can edit a candidate or manage a
-- job fills them in. Values live in a jsonb column keyed by the field's key,
-- checked against its type by the application. A candidate's values are
-- personal data, so erasure clears them.

create table custom_field (
  id         uuid primary key default uuid_generate_v7(),
  org_id     uuid not null references organization(id) on delete cascade,
  entity     text not null check (entity in ('candidate', 'job')),
  key        text not null check (key ~ '^[a-z][a-z0-9_]{0,39}$'),
  label      text not null check (length(btrim(label)) between 1 and 80),
  kind       text not null check (kind in ('text', 'number', 'date', 'choice', 'yes_no')),
  options    jsonb not null default '[]'::jsonb check (jsonb_typeof(options) = 'array'),
  help_text  text check (help_text is null or length(help_text) <= 200),
  position   integer not null default 0,
  archived   boolean not null default false,
  created_at timestamptz not null default now(),
  unique (org_id, entity, key),
  constraint custom_field_choice check (kind <> 'choice' or jsonb_array_length(options) between 2 and 50)
);
alter table custom_field enable row level security;
alter table custom_field force row level security;
create policy tenant_isolation on custom_field
  using (org_id = current_org_id()) with check (org_id = current_org_id());
create policy custom_field_admin_insert on custom_field as restrictive for insert with check (is_org_admin());
create policy custom_field_admin_update on custom_field as restrictive for update
  using (is_org_admin()) with check (is_org_admin());
create policy custom_field_admin_delete on custom_field as restrictive for delete using (is_org_admin());
grant select, insert, update, delete on custom_field to ats_app;

alter table candidate add column custom_fields jsonb not null default '{}'::jsonb
  check (jsonb_typeof(custom_fields) = 'object');
alter table job add column custom_fields jsonb not null default '{}'::jsonb
  check (jsonb_typeof(custom_fields) = 'object');

create function candidate_custom_fields_erased() returns trigger
language plpgsql security definer set search_path = public, pg_temp as $$
begin
  update candidate set custom_fields = '{}'::jsonb where id = new.id and custom_fields <> '{}'::jsonb;
  return null;
end $$;
create trigger candidate_erase_custom_fields after update of redacted_at on candidate
  for each row when (old.redacted_at is null and new.redacted_at is not null)
  execute function candidate_custom_fields_erased();
