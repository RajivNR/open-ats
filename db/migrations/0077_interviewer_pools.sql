-- 0077_interviewer_pools.sql
-- Who may interview for what, how people learn to, and how many interviews
-- each person takes in a week.
--
-- An interviewer pool is a kind of interview the organization trains people
-- for, such as "System design". Its members are qualified, or in training:
-- first shadowing (watching a qualified interviewer), then reverse shadowing
-- (leading while a qualified interviewer watches). The pool says how many of
-- each a trainee does before moving on; a person who manages pools signs off
-- each move, and every sign-off is kept.
--
-- An interview may name the pool it draws from. A trainee put on its panel
-- then takes their part from their stage, whichever way they were added:
-- shadowing, they join in the existing 'shadow' role; reverse shadowing, they
-- lead it, so they join as an interviewer, invited and owing feedback like any
-- other, with the stage recorded beside them. Those records are what count a
-- trainee's progress.
--
-- Each person may also set how many interviews they will take in a week, and
-- an administrator may set it for them. Scheduling uses it to suggest the
-- qualified interviewer with the lightest week and to warn before a limit is
-- passed; it does not refuse, because the person scheduling may know better.

create type interviewer_stage as enum ('shadow', 'reverse_shadow', 'qualified');

create table interviewer_pool (
  id                       uuid primary key default uuid_generate_v7(),
  org_id                   uuid not null references organization(id) on delete cascade,
  name                     citext not null,
  description              text check (description is null or length(description) <= 1000),
  shadows_required         integer not null default 2 check (shadows_required between 0 and 20),
  reverse_shadows_required integer not null default 2
                           check (reverse_shadows_required between 0 and 20),
  is_active                boolean not null default true,
  created_by               uuid references app_user(id) on delete set null,
  created_at               timestamptz not null default now(),
  updated_at               timestamptz not null default now(),
  unique (org_id, name),
  unique (org_id, id),
  constraint interviewer_pool_name check (name = btrim(name) and length(name) between 1 and 80)
);

create table interviewer_pool_member (
  id          uuid primary key default uuid_generate_v7(),
  org_id      uuid not null references organization(id) on delete cascade,
  pool_id     uuid not null,
  user_id     uuid not null references app_user(id) on delete cascade,
  stage       interviewer_stage not null default 'shadow',
  -- Progress in a stage counts interviews from here on.
  stage_since timestamptz not null default now(),
  added_by    uuid references app_user(id) on delete set null,
  created_at  timestamptz not null default now(),
  updated_at  timestamptz not null default now(),
  unique (pool_id, user_id),
  foreign key (org_id, pool_id) references interviewer_pool (org_id, id) on delete cascade
);
create index on interviewer_pool_member (user_id);

-- Every move between stages, and who decided it. Never edited.
create table interviewer_pool_step (
  id          uuid primary key default uuid_generate_v7(),
  org_id      uuid not null references organization(id) on delete cascade,
  member_id   uuid not null references interviewer_pool_member(id) on delete cascade,
  from_stage  interviewer_stage,
  to_stage    interviewer_stage not null,
  -- Moved before the pool's count was reached; the note says why.
  early       boolean not null default false,
  note        text check (note is null or length(note) <= 1000),
  decided_by  uuid references app_user(id) on delete set null,
  decided_at  timestamptz not null default now(),
  constraint interviewer_pool_step_early_note check (not early or nullif(btrim(note), '') is not null)
);
create index on interviewer_pool_step (member_id, decided_at);

create table interviewer_load_limit (
  org_id       uuid not null references organization(id) on delete cascade,
  user_id      uuid not null references app_user(id) on delete cascade,
  weekly_limit integer not null check (weekly_limit between 1 and 50),
  updated_by   uuid references app_user(id) on delete set null,
  updated_at   timestamptz not null default now(),
  primary key (org_id, user_id)
);

alter table interview add column pool_id uuid;
alter table interview add constraint interview_pool_fkey
  foreign key (org_id, pool_id) references interviewer_pool (org_id, id)
  on delete set null (pool_id);
create index on interview (pool_id) where pool_id is not null;

alter table interview_participant add column training_stage interviewer_stage;
alter table interview_participant add constraint interview_participant_training
  check (training_stage is null or training_stage in ('shadow', 'reverse_shadow'));

-- ---------------------------------------------------------------------------
-- Who may do what
-- ---------------------------------------------------------------------------

create function can_manage_interviewer_pools()
returns boolean
language plpgsql stable security definer
set search_path = public, pg_temp
as $$
begin
  return exists (
    select 1 from membership m
     where m.org_id = current_org_id() and m.user_id = current_user_id() and m.is_active
       and m.role in ('owner', 'admin', 'recruiter'));
end;
$$;
revoke all on function can_manage_interviewer_pools() from public;
grant execute on function can_manage_interviewer_pools() to ats_app;

do $$ declare t text; begin
  foreach t in array array['interviewer_pool', 'interviewer_pool_member', 'interviewer_pool_step',
                           'interviewer_load_limit'] loop
    execute format('alter table %I enable row level security', t);
    execute format('alter table %I force row level security', t);
    execute format('create policy tenant_isolation on %I using (org_id = current_org_id())'
                   ' with check (org_id = current_org_id())', t);
  end loop;
  -- Every member reads pools, since scheduling offers them; managers change them.
  foreach t in array array['interviewer_pool', 'interviewer_pool_member'] loop
    execute format('create policy pool_managers_insert on %I as restrictive for insert'
                   ' with check (can_manage_interviewer_pools())', t);
    execute format('create policy pool_managers_update on %I as restrictive for update'
                   ' using (can_manage_interviewer_pools()) with check (can_manage_interviewer_pools())', t);
    execute format('create policy pool_managers_delete on %I as restrictive for delete'
                   ' using (can_manage_interviewer_pools())', t);
  end loop;
end $$;

create policy pool_step_managers on interviewer_pool_step as restrictive for insert
  with check (can_manage_interviewer_pools() and decided_by = current_user_id());

-- A person sets their own limit; an administrator sets anyone's.
create policy own_or_admin_insert on interviewer_load_limit as restrictive for insert
  with check (user_id = current_user_id() or is_org_admin());
create policy own_or_admin_update on interviewer_load_limit as restrictive for update
  using (user_id = current_user_id() or is_org_admin())
  with check (user_id = current_user_id() or is_org_admin());
create policy own_or_admin_delete on interviewer_load_limit as restrictive for delete
  using (user_id = current_user_id() or is_org_admin());

grant select, insert, update, delete on interviewer_pool, interviewer_pool_member,
  interviewer_load_limit to ats_app;
grant select, insert on interviewer_pool_step to ats_app;

create trigger interviewer_pool_updated_at before update on interviewer_pool
  for each row execute function set_updated_at();
create trigger interviewer_pool_member_updated_at before update on interviewer_pool_member
  for each row execute function set_updated_at();
create trigger product_audit after insert or update or delete on interviewer_pool
  for each row execute function audit_product_change();
create trigger product_audit after insert or update or delete on interviewer_pool_member
  for each row execute function audit_product_change();

-- ---------------------------------------------------------------------------
-- A trainee's part on a panel follows their stage
-- ---------------------------------------------------------------------------

create function interview_participant_training() returns trigger
language plpgsql security definer
set search_path = public, pg_temp
as $$
declare
  v_stage interviewer_stage;
begin
  if new.role = 'organizer' then
    return new;
  end if;
  select m.stage into v_stage
    from interview i
    join interviewer_pool_member m on m.pool_id = i.pool_id and m.user_id = new.user_id
   where i.id = new.interview_id;
  if v_stage = 'shadow' then
    new.role := 'shadow';
    new.training_stage := 'shadow';
  elsif v_stage = 'reverse_shadow' then
    new.role := 'interviewer';
    new.training_stage := 'reverse_shadow';
  else
    new.training_stage := null;
  end if;
  return new;
end;
$$;
revoke all on function interview_participant_training() from public;

create trigger interview_participant_training before insert on interview_participant
  for each row execute function interview_participant_training();

-- ---------------------------------------------------------------------------
-- Counting
-- ---------------------------------------------------------------------------

-- Interviews a member of the caller's organization takes between two times:
-- every interview they are on, whatever job, counted without saying which, so
-- a recruiter balancing a panel sees a colleague's week without its contents.
create function interviewer_load(p_users uuid[], p_from timestamptz, p_to timestamptz)
returns table (user_id uuid, interviews integer)
language plpgsql stable security definer
set search_path = public, pg_temp
as $$
begin
  if current_user_id() is null or not exists (
       select 1 from membership m
        where m.org_id = current_org_id() and m.user_id = current_user_id() and m.is_active) then
    raise exception 'Sign in first' using errcode = 'insufficient_privilege';
  end if;
  return query
    select u.id, (select count(*)::int
                    from interview_participant p
                    join interview i on i.id = p.interview_id
                   where p.user_id = u.id and p.org_id = current_org_id()
                     and p.role <> 'organizer'
                     and i.status in ('scheduled', 'rescheduled', 'completed')
                     and i.scheduled_start >= p_from and i.scheduled_start < p_to)
      from unnest(p_users) as u(id)
      join membership m on m.user_id = u.id and m.org_id = current_org_id();
end;
$$;
revoke all on function interviewer_load(uuid[], timestamptz, timestamptz) from public;
grant execute on function interviewer_load(uuid[], timestamptz, timestamptz) to ats_app;

-- A pool's members with how far each has come in their stage: interviews in
-- this pool they were put on since reaching it, that have ended and were not
-- called off. Counted from when they joined the panel rather than when the
-- interview began, so one recorded after the fact still counts.
create function interviewer_pool_progress(p_pool uuid)
returns table (member_id uuid, user_id uuid, stage interviewer_stage, stage_since timestamptz,
               shadows integer, reverse_shadows integer)
language plpgsql stable security definer
set search_path = public, pg_temp
as $$
begin
  if not exists (select 1 from interviewer_pool where id = p_pool and org_id = current_org_id())
     or current_user_id() is null then
    return;
  end if;
  return query
    select m.id, m.user_id, m.stage, m.stage_since,
           (select count(*)::int from interview_participant p join interview i on i.id = p.interview_id
             where p.user_id = m.user_id and i.pool_id = m.pool_id and p.training_stage = 'shadow'
               and p.created_at >= m.stage_since
               and i.status in ('scheduled', 'rescheduled', 'completed')
               and coalesce(i.scheduled_end, i.scheduled_start + interval '1 hour') <= now()),
           (select count(*)::int from interview_participant p join interview i on i.id = p.interview_id
             where p.user_id = m.user_id and i.pool_id = m.pool_id
               and p.training_stage = 'reverse_shadow'
               and p.created_at >= m.stage_since
               and i.status in ('scheduled', 'rescheduled', 'completed')
               and coalesce(i.scheduled_end, i.scheduled_start + interval '1 hour') <= now())
      from interviewer_pool_member m
     where m.pool_id = p_pool;
end;
$$;
revoke all on function interviewer_pool_progress(uuid) from public;
grant execute on function interviewer_pool_progress(uuid) to ats_app;
