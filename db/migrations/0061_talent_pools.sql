-- 0061_talent_pools.sql
-- Talent pools: named groups of people to come back to for future roles.
--
-- Being kept on file is something a person agrees to (the "keep me on file"
-- box on the careers site, or consent recorded by the team), so the database
-- holds the line rather than the interface:
--   - someone can be added to a pool only while they consent to 'talent_pool';
--   - withdrawing that consent takes them out of every pool at once.
-- Consent is followed across merged records, as has_consent does.
--
-- Owners, administrators and recruiters manage pools. A pool's members are
-- visible only where the reader could see the candidate anyway.

create table talent_pool (
  id          uuid primary key default uuid_generate_v7(),
  org_id      uuid not null references organization(id) on delete cascade,
  name        text not null check (char_length(trim(name)) between 1 and 120),
  description text check (char_length(description) <= 1000),
  created_by  uuid references app_user(id) on delete set null,
  created_at  timestamptz not null default now(),
  updated_at  timestamptz not null default now(),
  unique (org_id, name)
);

create table talent_pool_member (
  id           uuid primary key default uuid_generate_v7(),
  org_id       uuid not null references organization(id) on delete cascade,
  pool_id      uuid not null references talent_pool(id) on delete cascade,
  candidate_id uuid not null references candidate(id) on delete cascade,
  note         text check (char_length(note) <= 500),
  added_by     uuid references app_user(id) on delete set null,
  added_at     timestamptz not null default now(),
  unique (pool_id, candidate_id)
);

create index on talent_pool_member (candidate_id);

create trigger talent_pool_updated_at before update on talent_pool
  for each row execute function set_updated_at();

-- Who manages pools: the people who manage candidates.
create function can_manage_talent_pools() returns boolean
language sql stable security definer set search_path = public, pg_temp as $$
  select exists (
    select 1 from membership m
     where m.org_id = current_org_id() and m.user_id = current_user_id() and m.is_active
       and m.role in ('owner', 'admin', 'recruiter'));
$$;
revoke all on function can_manage_talent_pools() from public;
grant execute on function can_manage_talent_pools() to ats_app;

alter table talent_pool enable row level security;
alter table talent_pool force row level security;
create policy tenant_isolation on talent_pool using (org_id = current_org_id())
  with check (org_id = current_org_id());
create policy pool_managers on talent_pool as restrictive
  for all using (can_manage_talent_pools()) with check (can_manage_talent_pools());

alter table talent_pool_member enable row level security;
alter table talent_pool_member force row level security;
create policy tenant_isolation on talent_pool_member using (org_id = current_org_id())
  with check (org_id = current_org_id());
create policy pool_managers on talent_pool_member as restrictive
  for all using (can_manage_talent_pools()) with check (can_manage_talent_pools());
-- Seeing a member means being allowed to see that candidate.
create policy member_visible on talent_pool_member as restrictive
  for select using (can_access_candidate(candidate_id));

grant select, insert, update, delete on talent_pool, talent_pool_member to ats_app;

-- Only people who agreed to be kept on file.
create function talent_pool_requires_consent() returns trigger
language plpgsql security definer set search_path = public, pg_temp as $$
begin
  if not has_consent(new.candidate_id, 'talent_pool') then
    raise exception 'This person has not agreed to be kept on file for other roles.'
      using errcode = 'check_violation';
  end if;
  return new;
end $$;
revoke all on function talent_pool_requires_consent() from public;

create trigger talent_pool_member_consent before insert or update of candidate_id
  on talent_pool_member for each row execute function talent_pool_requires_consent();

-- Withdrawing consent takes the person out of every pool.
create function talent_pool_on_consent() returns trigger
language plpgsql security definer set search_path = public, pg_temp as $$
begin
  if new.purpose = 'talent_pool' and not new.granted then
    delete from talent_pool_member
     where candidate_id = any(candidate_family(new.candidate_id)) and org_id = new.org_id;
  end if;
  return new;
end $$;
revoke all on function talent_pool_on_consent() from public;

create trigger talent_pool_consent_withdrawn after insert on consent_record
  for each row execute function talent_pool_on_consent();

create trigger product_audit after insert or update or delete on talent_pool
  for each row execute function audit_product_change();
create trigger product_audit after insert or update or delete on talent_pool_member
  for each row execute function audit_product_change();
