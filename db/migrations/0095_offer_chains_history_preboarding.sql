-- Offers, continued: approval chains chosen by rules, the history of an offer
-- through its negotiation, and getting a new hire ready to start.

-- ---------------------------------------------------------------------------
-- Approval chains
-- ---------------------------------------------------------------------------

-- An organization's offer approvers, in order. Each step is a named member or
-- the job's hiring manager, and may apply only above a base salary (in one
-- currency) or only to one department. With no rules, any owner or
-- administrator other than the author approves, as before.
create table offer_approval_rule (
  id               uuid primary key default uuid_generate_v7(),
  org_id           uuid not null references organization(id) on delete cascade,
  position         integer not null check (position between 1 and 20),
  label            text check (label is null or length(btrim(label)) between 1 and 80),
  approver_kind    text not null check (approver_kind in ('member', 'hiring_manager')),
  approver_id      uuid references app_user(id) on delete cascade,
  min_base_salary  numeric(12,2) check (min_base_salary is null or min_base_salary >= 0),
  currency         char(3) check (currency is null or currency ~ '^[A-Z]{3}$'),
  department_id    uuid references department(id) on delete cascade,
  created_by       uuid references app_user(id) on delete set null,
  created_at       timestamptz not null default now(),
  constraint offer_approval_rule_member check ((approver_kind = 'member') = (approver_id is not null)),
  constraint offer_approval_rule_threshold check ((min_base_salary is null) = (currency is null))
);
create index on offer_approval_rule (org_id, position);
alter table offer_approval_rule enable row level security;
alter table offer_approval_rule force row level security;
create policy tenant_isolation on offer_approval_rule
  using (org_id = current_org_id()) with check (org_id = current_org_id());
-- Read by every member; written by administrators.
create policy offer_approval_rule_insert on offer_approval_rule as restrictive
  for insert with check (is_org_admin());
create policy offer_approval_rule_update on offer_approval_rule as restrictive
  for update using (is_org_admin()) with check (is_org_admin());
create policy offer_approval_rule_delete on offer_approval_rule as restrictive
  for delete using (is_org_admin());
grant select, insert, update, delete on offer_approval_rule to ats_app;
create trigger product_audit after insert or update or delete on offer_approval_rule
  for each row execute function audit_product_change();

-- One step of one submission of an offer. A submission is a round; sending
-- back closes it, and submitting again starts the next with the rules as they
-- then stand. The step whose turn it is has the lowest position still pending.
create table offer_approval_step (
  id              uuid primary key default uuid_generate_v7(),
  org_id          uuid not null references organization(id) on delete cascade,
  offer_id        uuid not null references offer(id) on delete cascade,
  round           integer not null check (round >= 1),
  position        integer not null check (position >= 1),
  label           text,
  approver_id     uuid not null references app_user(id) on delete cascade,
  status          text not null default 'pending'
                  check (status in ('pending', 'approved', 'sent_back', 'skipped')),
  -- When it became this approver's turn, for the reminder.
  turn_started_at timestamptz,
  decided_at      timestamptz,
  note            text check (note is null or length(note) <= 2000),
  unique (offer_id, round, position)
);
create index on offer_approval_step (approver_id) where status = 'pending';
alter table offer_approval_step enable row level security;
alter table offer_approval_step force row level security;
create policy tenant_isolation on offer_approval_step
  using (org_id = current_org_id()) with check (org_id = current_org_id());
-- Changed only through decide_offer_step and start_offer_approval.
grant select on offer_approval_step to ats_app;

-- Build the chain for a submitted offer from the rules; returns how many steps.
-- The author never approves their own offer, and nobody is asked twice.
create function start_offer_approval(p_offer uuid) returns integer
language plpgsql security definer set search_path = public, pg_temp as $$
declare
  v_offer offer;
  v_job   job;
  v_round integer;
  v_pos   integer := 0;
  v_who   uuid;
  r       record;
begin
  select o.* into v_offer from offer o
   join application a on a.id = o.application_id
   where o.id = p_offer and o.org_id = current_org_id() and can_manage_job(a.job_id);
  if v_offer.id is null then
    raise exception 'not an offer you manage' using errcode = 'insufficient_privilege';
  end if;
  select j.* into v_job from job j join application a on a.job_id = j.id
   where a.id = v_offer.application_id;
  select coalesce(max(round), 0) + 1 into v_round from offer_approval_step where offer_id = p_offer;
  -- Anything left of an earlier round is closed.
  update offer_approval_step set status = 'skipped'
   where offer_id = p_offer and status = 'pending';
  for r in
    select * from offer_approval_rule
     where org_id = v_offer.org_id
       and (department_id is null or department_id = v_job.department_id)
       and (min_base_salary is null
            or (currency = v_offer.currency and v_offer.base_salary >= min_base_salary))
     order by position, created_at
  loop
    v_who := case r.approver_kind when 'member' then r.approver_id
                                  else v_job.hiring_manager_id end;
    continue when v_who is null or v_who = v_offer.created_by;
    continue when not exists (select 1 from membership m where m.user_id = v_who
                                and m.org_id = v_offer.org_id and m.is_active);
    continue when exists (select 1 from offer_approval_step s where s.offer_id = p_offer
                            and s.round = v_round and s.approver_id = v_who);
    v_pos := v_pos + 1;
    insert into offer_approval_step (org_id, offer_id, round, position, label, approver_id,
                                     turn_started_at)
    values (v_offer.org_id, p_offer, v_round, v_pos,
            coalesce(r.label, case r.approver_kind when 'hiring_manager' then 'Hiring manager' end),
            v_who, case when v_pos = 1 then now() end);
  end loop;
  return v_pos;
end $$;
revoke all on function start_offer_approval(uuid) from public;
grant execute on function start_offer_approval(uuid) to ats_app;

-- The approver whose turn it is decides. Approving the last step approves the
-- offer; sending back returns it to draft and closes the round.
create function decide_offer_step(p_offer uuid, p_approve boolean, p_note text)
returns text
language plpgsql security definer set search_path = public, pg_temp as $$
declare
  v_step offer_approval_step;
  v_next uuid;
begin
  select s.* into v_step from offer_approval_step s
    join offer o on o.id = s.offer_id
   where s.offer_id = p_offer and s.org_id = current_org_id() and s.status = 'pending'
     and o.status = 'pending_approval'
   order by s.round desc, s.position limit 1
   for update of s;
  if v_step.id is null then
    raise exception 'This offer is not waiting for approval.' using errcode = 'no_data_found';
  end if;
  if v_step.approver_id is distinct from current_user_id() then
    raise exception 'It is not your turn to approve this offer.' using errcode = 'insufficient_privilege';
  end if;
  if not p_approve and nullif(btrim(coalesce(p_note, '')), '') is null then
    raise exception 'Say why it is going back.' using errcode = 'check_violation';
  end if;
  perform set_config('ats.offer_note', coalesce(p_note, ''), true);
  if p_approve then
    update offer_approval_step set status = 'approved', decided_at = now(),
           note = nullif(btrim(coalesce(p_note, '')), '')
     where id = v_step.id;
    select id into v_next from offer_approval_step
     where offer_id = p_offer and round = v_step.round and status = 'pending'
     order by position limit 1;
    if v_next is null then
      update offer set status = 'approved', approved_by = current_user_id(), updated_at = now()
       where id = p_offer;
      return 'approved';
    end if;
    update offer_approval_step set turn_started_at = now() where id = v_next;
    -- A step's approval is part of the offer's history too.
    insert into offer_event (org_id, offer_id, kind, note, actor_id)
    values (v_step.org_id, p_offer, 'step_approved',
            nullif(btrim(coalesce(p_note, '')), ''), current_user_id());
    return 'next';
  end if;
  update offer_approval_step set status = 'sent_back', decided_at = now(), note = btrim(p_note)
   where id = v_step.id;
  update offer_approval_step set status = 'skipped'
   where offer_id = p_offer and round = v_step.round and status = 'pending';
  -- The history says it was sent back, not just returned to draft.
  perform set_config('ats.offer_event', 'sent_back', true);
  update offer set status = 'draft', approved_by = null, updated_at = now() where id = p_offer;
  perform set_config('ats.offer_event', '', true);
  return 'sent_back';
end $$;
revoke all on function decide_offer_step(uuid, boolean, text) from public;
grant execute on function decide_offer_step(uuid, boolean, text) to ats_app;

-- An offer returned to draft or rescinded by the team: whatever was still
-- waiting in its chain is closed.
create function close_offer_approval(p_offer uuid) returns integer
language plpgsql security definer set search_path = public, pg_temp as $$
declare
  n integer;
begin
  if not exists (select 1 from offer o join application a on a.id = o.application_id
                  where o.id = p_offer and o.org_id = current_org_id() and can_manage_job(a.job_id)) then
    raise exception 'not an offer you manage' using errcode = 'insufficient_privilege';
  end if;
  update offer_approval_step set status = 'skipped'
   where offer_id = p_offer and status = 'pending';
  get diagnostics n = row_count;
  return n;
end $$;
revoke all on function close_offer_approval(uuid) from public;
grant execute on function close_offer_approval(uuid) to ats_app;

-- Offers waiting on the caller: their step's turn in a chain, or, for an offer
-- with no chain, any owner or administrator but the author (as before 0095).
-- Through this function because an approver from finance may not otherwise
-- see the candidate or the job.
create function my_offer_approvals()
returns table (offer_id uuid, application_id uuid, candidate_id uuid, candidate_name text,
               job_title text, base_salary numeric, currency text, pay_interval text,
               bonus numeric, equity text, start_date date, drafted_by_name text,
               waiting_since timestamptz, step_label text, step_position integer,
               steps integer, chained boolean)
language sql stable security definer set search_path = public, pg_temp as $$
  select o.id, a.id, a.candidate_id,
         case when c.redacted_at is not null then 'Removed candidate'
              else coalesce(nullif(btrim(concat_ws(' ', coalesce(c.preferred_name, c.first_name),
                                                   c.last_name)), ''), 'Unnamed candidate') end,
         j.title, o.base_salary, o.currency::text, o.pay_interval::text, o.bonus, o.equity,
         o.start_date, u.full_name,
         coalesce(s.turn_started_at, o.updated_at), s.label, s.position,
         (select count(*)::int from offer_approval_step x
           where x.offer_id = o.id and x.round = s.round),
         s.id is not null
    from offer o
    join application a on a.id = o.application_id
    join candidate c on c.id = a.candidate_id
    join job j on j.id = a.job_id
    left join app_user u on u.id = o.created_by
    left join lateral (
      select * from offer_approval_step x
       where x.offer_id = o.id and x.status = 'pending'
       order by x.round desc, x.position limit 1) s on true
   where o.org_id = current_org_id() and o.status = 'pending_approval'
     and (s.approver_id = current_user_id()
          or (s.id is null
              and not exists (select 1 from offer_approval_step y where y.offer_id = o.id
                               and y.round = (select max(round) from offer_approval_step z
                                               where z.offer_id = o.id)
                               and y.status <> 'skipped')
              and o.created_by is distinct from current_user_id()
              and exists (select 1 from membership m where m.org_id = o.org_id
                           and m.user_id = current_user_id() and m.is_active
                           and m.role in ('owner', 'admin'))))
   order by coalesce(s.turn_started_at, o.updated_at)
$$;
revoke all on function my_offer_approvals() from public;
grant execute on function my_offer_approvals() to ats_app;

-- ---------------------------------------------------------------------------
-- An offer's history
-- ---------------------------------------------------------------------------

-- Every change to an offer, in order: drafted, each revision with what changed
-- and why, what the candidate asked for, each approval step, sent back,
-- extended, and how it ended. Written by triggers, so no path forgets.
create table offer_event (
  id        uuid primary key default uuid_generate_v7(),
  org_id    uuid not null references organization(id) on delete cascade,
  offer_id  uuid not null references offer(id) on delete cascade,
  kind      text not null check (kind in (
              'drafted', 'revised', 'submitted', 'step_approved', 'approved', 'sent_back',
              'returned_to_draft', 'extended', 'candidate_asked', 'accepted', 'declined',
              'rescinded')),
  -- For a revision: [{field, from, to}]. For an ask: what they asked for.
  changes   jsonb not null default '[]' check (jsonb_typeof(changes) = 'array'),
  note      text check (note is null or length(note) <= 4000),
  actor_id  uuid references app_user(id) on delete set null,
  at        timestamptz not null default now()
);
create index on offer_event (offer_id, at);
alter table offer_event enable row level security;
alter table offer_event force row level security;
create policy tenant_isolation on offer_event
  using (org_id = current_org_id()) with check (org_id = current_org_id());
create policy offer_event_read on offer_event as restrictive for select
  using (exists (select 1 from offer o join application a on a.id = o.application_id
                  where o.id = offer_id and can_manage_job(a.job_id)));
create policy offer_event_ask on offer_event as restrictive for insert
  with check (kind = 'candidate_asked'
              and exists (select 1 from offer o join application a on a.id = o.application_id
                           where o.id = offer_id and can_manage_job(a.job_id)));
grant select, insert on offer_event to ats_app;

create function offer_history() returns trigger
language plpgsql security definer set search_path = public, pg_temp as $$
declare
  v_changes jsonb := '[]';
  v_note    text := nullif(btrim(coalesce(current_setting('ats.offer_note', true), '')), '');
  v_kind    text;
  f         text;
begin
  if tg_op = 'INSERT' then
    insert into offer_event (org_id, offer_id, kind, actor_id)
    values (new.org_id, new.id, 'drafted', current_user_id());
    return new;
  end if;
  foreach f in array array['base_salary', 'currency', 'pay_interval', 'bonus', 'equity',
                           'start_date', 'expires_at'] loop
    if (to_jsonb(old)->f) is distinct from (to_jsonb(new)->f) then
      v_changes := v_changes || jsonb_build_array(jsonb_build_object(
        'field', f, 'from', to_jsonb(old)->f, 'to', to_jsonb(new)->f));
    end if;
  end loop;
  if jsonb_array_length(v_changes) > 0 then
    insert into offer_event (org_id, offer_id, kind, changes, note, actor_id)
    values (new.org_id, new.id, 'revised', v_changes,
            nullif(btrim(coalesce(current_setting('ats.offer_reason', true), '')), ''),
            current_user_id());
  end if;
  if new.status is distinct from old.status then
    v_kind := case new.status::text
      when 'pending_approval' then 'submitted'
      when 'approved' then 'approved'
      when 'extended' then 'extended'
      when 'accepted' then 'accepted'
      when 'declined' then 'declined'
      when 'rescinded' then 'rescinded'
      when 'draft' then coalesce(nullif(current_setting('ats.offer_event', true), ''),
                                 'returned_to_draft')
    end;
    if v_kind is not null then
      insert into offer_event (org_id, offer_id, kind, note, actor_id)
      values (new.org_id, new.id, v_kind, v_note, current_user_id());
    end if;
  end if;
  return new;
end $$;
revoke all on function offer_history() from public;
create trigger offer_history after insert or update on offer
  for each row execute function offer_history();

-- ---------------------------------------------------------------------------
-- Getting a new hire ready to start
-- ---------------------------------------------------------------------------

-- The organization's start checklist, copied for each person whose offer is
-- accepted. Some items are the new hire's own, shown in their portal.
create table onboarding_template_item (
  id                     uuid primary key default uuid_generate_v7(),
  org_id                 uuid not null references organization(id) on delete cascade,
  position               integer not null check (position between 1 and 50),
  title                  text not null check (length(btrim(title)) between 1 and 200),
  for_candidate          boolean not null default false,
  -- Due this many days before the start date.
  due_days_before_start  integer not null default 3 check (due_days_before_start between 0 and 90),
  created_at             timestamptz not null default now()
);
alter table onboarding_template_item enable row level security;
alter table onboarding_template_item force row level security;
create policy tenant_isolation on onboarding_template_item
  using (org_id = current_org_id()) with check (org_id = current_org_id());
create policy onboarding_template_insert on onboarding_template_item as restrictive
  for insert with check (is_org_admin());
create policy onboarding_template_update on onboarding_template_item as restrictive
  for update using (is_org_admin()) with check (is_org_admin());
create policy onboarding_template_delete on onboarding_template_item as restrictive
  for delete using (is_org_admin());
grant select, insert, update, delete on onboarding_template_item to ats_app;
create trigger product_audit after insert or update or delete on onboarding_template_item
  for each row execute function audit_product_change();

-- What every organization starts with, until it writes its own.
create function onboarding_default_items(p_org uuid) returns void
language sql security definer set search_path = public, pg_temp as $$
  insert into onboarding_template_item (org_id, position, title, for_candidate, due_days_before_start)
  select p_org, x.position, x.title, x.mine, x.due
    from (values (1, 'Check the right to work', false, 7),
                 (2, 'Send the signed contract to HR', false, 7),
                 (3, 'Order equipment', false, 7),
                 (4, 'Create accounts and email', false, 3),
                 (5, 'Send first-day details', false, 3),
                 (6, 'Send your right-to-work documents', true, 7),
                 (7, 'Send your bank details to payroll', true, 3)) as x(position, title, mine, due)
   where not exists (select 1 from onboarding_template_item t where t.org_id = p_org)
$$;
revoke all on function onboarding_default_items(uuid) from public;
-- Settings fills in the defaults the first time the checklist is opened.
grant execute on function onboarding_default_items(uuid) to ats_app;
select onboarding_default_items(id) from organization;

create table onboarding (
  id               uuid primary key default uuid_generate_v7(),
  org_id           uuid not null references organization(id) on delete cascade,
  application_id   uuid not null unique references application(id) on delete cascade,
  offer_id         uuid references offer(id) on delete set null,
  start_date       date,
  -- Where to go and when, whom to ask for: shown to the new hire.
  first_day_notes  text check (first_day_notes is null or length(first_day_notes) <= 4000),
  welcome_note     text check (welcome_note is null or length(welcome_note) <= 4000),
  status           text not null default 'preparing'
                   check (status in ('preparing', 'started', 'cancelled')),
  reminded_week_at timestamptz,
  reminded_day_at  timestamptz,
  created_at       timestamptz not null default now(),
  updated_at       timestamptz not null default now()
);
alter table onboarding enable row level security;
alter table onboarding force row level security;
create policy tenant_isolation on onboarding
  using (org_id = current_org_id()) with check (org_id = current_org_id());
create policy onboarding_read on onboarding as restrictive for select
  using (exists (select 1 from application a where a.id = application_id and can_view_job(a.job_id)));
create policy onboarding_write on onboarding as restrictive for update
  using (exists (select 1 from application a where a.id = application_id and can_manage_job(a.job_id)))
  with check (true);
grant select, update on onboarding to ats_app;
create trigger product_audit after insert or update on onboarding
  for each row execute function audit_product_change();

create table onboarding_task (
  id             uuid primary key default uuid_generate_v7(),
  org_id         uuid not null references organization(id) on delete cascade,
  onboarding_id  uuid not null references onboarding(id) on delete cascade,
  position       integer not null,
  title          text not null check (length(btrim(title)) between 1 and 200),
  for_candidate  boolean not null default false,
  assignee_id    uuid references app_user(id) on delete set null,
  due_date       date,
  done_at        timestamptz,
  done_by        uuid references app_user(id) on delete set null,
  done_by_candidate boolean not null default false
);
create index on onboarding_task (onboarding_id, position);
alter table onboarding_task enable row level security;
alter table onboarding_task force row level security;
create policy tenant_isolation on onboarding_task
  using (org_id = current_org_id()) with check (org_id = current_org_id());
create policy onboarding_task_read on onboarding_task as restrictive for select
  using (exists (select 1 from onboarding b join application a on a.id = b.application_id
                  where b.id = onboarding_id and can_view_job(a.job_id)));
create policy onboarding_task_write on onboarding_task as restrictive for all
  using (exists (select 1 from onboarding b join application a on a.id = b.application_id
                  where b.id = onboarding_id and can_manage_job(a.job_id)))
  with check (exists (select 1 from onboarding b join application a on a.id = b.application_id
                       where b.id = onboarding_id and can_manage_job(a.job_id)));
grant select, insert, update, delete on onboarding_task to ats_app;
create trigger product_audit after insert or update or delete on onboarding_task
  for each row execute function audit_product_change();

-- An accepted offer, however it was accepted (by the team, or the candidate
-- signing in their portal), starts getting the new hire ready, once.
create function offer_accepted_onboarding() returns trigger
language plpgsql security definer set search_path = public, pg_temp as $$
declare
  v_id   uuid;
  v_app  application;
  v_owner uuid;
begin
  if new.status <> 'accepted' or old.status = 'accepted' then
    return new;
  end if;
  select * into v_app from application where id = new.application_id;
  perform onboarding_default_items(new.org_id);
  insert into onboarding (org_id, application_id, offer_id, start_date)
  values (new.org_id, new.application_id, new.id, new.start_date)
  on conflict (application_id) do update
    set offer_id = excluded.offer_id, start_date = coalesce(excluded.start_date, onboarding.start_date),
        status = 'preparing', updated_at = now()
  returning id into v_id;
  -- The team's items go to the job's first recruiter, else whoever drafted the offer.
  select coalesce((select t.user_id from job_team_member t
                    where t.job_id = v_app.job_id and t.role = 'recruiter'
                    order by t.user_id limit 1), new.created_by) into v_owner;
  if not exists (select 1 from onboarding_task where onboarding_id = v_id) then
    insert into onboarding_task (org_id, onboarding_id, position, title, for_candidate,
                                 assignee_id, due_date)
    select new.org_id, v_id, t.position, t.title, t.for_candidate,
           case when t.for_candidate then null else v_owner end,
           new.start_date - t.due_days_before_start
      from onboarding_template_item t where t.org_id = new.org_id
     order by t.position;
  end if;
  -- The HR system hears a new starter is on the way: identifiers and the date,
  -- as for every other event, never names or pay (0044).
  perform webhook_emit(new.org_id, 'onboarding.started',
    jsonb_build_object('onboarding_id', v_id, 'application_id', new.application_id,
                       'candidate_id', canonical_candidate(v_app.candidate_id),
                       'job_id', v_app.job_id, 'offer_id', new.id,
                       'start_date', new.start_date),
    now());
  return new;
end $$;
revoke all on function offer_accepted_onboarding() from public;
create trigger offer_accepted_onboarding after update of status on offer
  for each row execute function offer_accepted_onboarding();

-- The new hire ticks off their own items from the portal.
create function portal_finish_onboarding_task(p_session_hash text, p_task uuid) returns void
language plpgsql security definer set search_path = public, pg_temp as $$
declare
  s record;
begin
  select * into s from portal_session_for(p_session_hash);
  update onboarding_task t set done_at = now(), done_by_candidate = true
    from onboarding b join application a on a.id = b.application_id
   where t.id = p_task and t.onboarding_id = b.id and t.for_candidate and t.done_at is null
     and a.candidate_id = any(s.candidates);
  if not found then
    raise exception 'No such task' using errcode = 'no_data_found';
  end if;
end $$;
revoke all on function portal_finish_onboarding_task(text, uuid) from public;
grant execute on function portal_finish_onboarding_task(text, uuid) to ats_app;

-- A week and a day before a start, whoever has team items still open is told.
create function onboarding_reminders(p_base text) returns integer
language plpgsql security definer set search_path = public, pg_temp as $$
declare
  r record;
  n integer := 0;
  v_window text;
begin
  if coalesce(p_base, '') = '' then return 0; end if;
  for r in
    select b.id, b.org_id, b.start_date, b.reminded_week_at, b.reminded_day_at,
           canonical_candidate(a.candidate_id) as candidate_id, j.title as job_title,
           nullif(btrim(concat_ws(' ', coalesce(c.preferred_name, c.first_name), c.last_name)), '')
             as name
      from onboarding b
      join application a on a.id = b.application_id
      join job j on j.id = a.job_id
      join candidate c on c.id = canonical_candidate(a.candidate_id)
     where b.status = 'preparing' and b.start_date is not null
       and b.start_date >= current_date
       and ((b.start_date <= current_date + 7 and b.reminded_week_at is null)
            or (b.start_date <= current_date + 1 and b.reminded_day_at is null))
  loop
    v_window := case when r.start_date <= current_date + 1 then 'day' else 'week' end;
    if v_window = 'day' then
      update onboarding set reminded_day_at = now(), reminded_week_at = coalesce(reminded_week_at, now())
       where id = r.id;
    else
      update onboarding set reminded_week_at = now() where id = r.id;
    end if;
    insert into system_email (org_id, purpose, to_address, subject, body_text, send_before)
    select r.org_id, 'onboarding_reminder', u.email,
           left(coalesce(r.name, 'A new starter') || ' starts '
                || case when v_window = 'day' then 'tomorrow' else to_char(r.start_date, 'FMDay DD Mon') end
                || ': ' || count(*) || ' to do', 300),
           coalesce(r.name, 'A new starter') || ' starts as ' || r.job_title || ' on '
             || to_char(r.start_date, 'FMDay DD Month') || '. Still to do for you:' || E'\n'
             || string_agg('- ' || t.title, E'\n' order by t.position)
             || E'\n\n' || p_base || '/onboarding'
             || E'\n\nYou get these emails because notifications are on for your account.',
           now() + interval '1 day'
      from onboarding_task t
      join app_user u on u.id = t.assignee_id
      join membership m on m.user_id = u.id and m.org_id = r.org_id and m.is_active
     where t.onboarding_id = r.id and t.done_at is null and not t.for_candidate
       and u.is_active and u.email_notifications
     group by u.email;
    n := n + 1;
  end loop;
  return n;
end $$;
revoke all on function onboarding_reminders(text) from public;
grant execute on function onboarding_reminders(text) to ats_app;

-- A list of new starters leaving as a spreadsheet for the HR system is recorded.
create function record_onboarding_export(p_ids uuid[]) returns void
language plpgsql security definer set search_path = public, pg_temp as $$
begin
  if current_user_id() is null or current_org_id() is null then
    raise exception 'no tenant context' using errcode = 'insufficient_privilege';
  end if;
  insert into audit_log (org_id, actor_kind, actor_user_id, action, entity_type, after)
  values (current_org_id(), 'user', current_user_id(), 'export', 'onboarding',
          jsonb_build_object('count', cardinality(p_ids), 'onboarding_ids', to_jsonb(p_ids)));
end $$;
revoke all on function record_onboarding_export(uuid[]) from public;
grant execute on function record_onboarding_export(uuid[]) to ats_app;

-- ---------------------------------------------------------------------------
-- Telling approvers it is their turn, and reminding them
-- ---------------------------------------------------------------------------

alter table team_notice drop constraint team_notice_kind_check;
alter table team_notice add constraint team_notice_kind_check
  check (kind in ('follow_up', 'requisition_approval', 'offer_approval', 'feedback_owed', 'mention',
                  'requisition_decided', 'offer_approved', 'data_request', 'offer_step',
                  'offer_step_reminder'));

create or replace view team_notices_owed as
    select 'follow_up'::text as kind, t.id as ref_id, t.org_id, t.assignee_id as user_id,
           t.title as about, a.candidate_id, a.job_id, t.due_at
      from follow_up_task t
      join application a on a.id = t.application_id
     where t.completed_at is null and t.created_at > now() - interval '2 days'
    union all
    select 'requisition_approval', s.id, s.org_id, s.approver_id, null, null, r.job_id, null
      from requisition_approval s
      join requisition_approval_round r on r.id = s.round_id and r.outcome = 'pending'
     where s.status = 'pending'
       and s.position = (select min(x.position) from requisition_approval x
                          where x.round_id = r.id and x.status = 'pending')
    union all
    -- An offer with no approval chain: every owner and administrator but its author.
    select 'offer_approval', o.id, o.org_id, m.user_id, null, a.candidate_id, a.job_id, null
      from offer o
      join application a on a.id = o.application_id
      join membership m on m.org_id = o.org_id and m.is_active and m.role in ('owner', 'admin')
     where o.status = 'pending_approval' and m.user_id is distinct from o.created_by
       and not exists (select 1 from offer_approval_step s
                        where s.offer_id = o.id and s.status = 'pending')
    union all
    select 'feedback_owed', p.id, p.org_id, p.user_id, i.title, a.candidate_id, a.job_id, null
      from interview_participant p
      join interview i on i.id = p.interview_id
      join application a on a.id = i.application_id
     where p.role = 'interviewer'
       and i.status in ('scheduled', 'rescheduled', 'completed')
       and coalesce(i.scheduled_end, i.scheduled_start + interval '1 hour')
           between now() - interval '3 days' and now() - interval '1 hour'
       and not exists (select 1 from scorecard sc
                        where sc.interview_id = i.id and sc.submitted_by = p.user_id
                          and sc.submitted_at is not null)
    union all
    select 'mention', nm.note_id, nm.org_id, nm.user_id,
           coalesce(nullif(au.full_name, ''), 'A colleague'), n.candidate_id, null, null
      from note_mention nm
      join note n on n.id = nm.note_id
      left join app_user au on au.id = n.author_id
     where nm.created_at > now() - interval '2 days' and n.candidate_id is not null
    union all
    select 'requisition_decided', r.id, r.org_id, r.submitted_by, r.outcome::text, null, r.job_id, null
      from requisition_approval_round r
     where r.outcome in ('approved', 'rejected') and r.submitted_by is not null
       and r.decided_at > now() - interval '2 days'
    union all
    select 'offer_approved', o.id, o.org_id, o.created_by, null, a.candidate_id, a.job_id, null
      from offer o
      join application a on a.id = o.application_id
     where o.status = 'approved' and o.created_by is not null
       and o.approved_by is distinct from o.created_by
       and o.updated_at > now() - interval '2 days'
    union all
    select 'data_request', r.id, r.org_id, m.user_id, r.kind::text, r.candidate_id, null, r.due_at
      from dsr_request r
      join membership m on m.org_id = r.org_id and m.is_active and m.role in ('owner', 'admin')
     where r.status = 'received' and r.created_at > now() - interval '2 days'
    union all
    -- The approver whose turn it is in an offer's chain (0095).
    select 'offer_step', s.id, s.org_id, s.approver_id, s.label, a.candidate_id, a.job_id, null
      from offer_approval_step s
      join offer o on o.id = s.offer_id and o.status = 'pending_approval'
      join application a on a.id = o.application_id
     where s.status = 'pending' and s.turn_started_at is not null
       and s.position = (select min(x.position) from offer_approval_step x
                          where x.offer_id = s.offer_id and x.round = s.round
                            and x.status = 'pending')
    union all
    -- And once more, a day later, if it still waits on them.
    select 'offer_step_reminder', s.id, s.org_id, s.approver_id, s.label, a.candidate_id,
           a.job_id, null
      from offer_approval_step s
      join offer o on o.id = s.offer_id and o.status = 'pending_approval'
      join application a on a.id = o.application_id
     where s.status = 'pending' and s.turn_started_at < now() - interval '1 day'
       and s.position = (select min(x.position) from offer_approval_step x
                          where x.offer_id = s.offer_id and x.round = s.round
                            and x.status = 'pending');

create or replace function team_notice_queue(
  p_kind text, p_ref uuid, p_user uuid, p_subject text, p_body text
) returns boolean
language plpgsql security definer
set search_path = public, pg_temp
as $$
declare
  v_org   uuid;
  v_email citext;
  v_mail  uuid;
begin
  select m.org_id, u.email into v_org, v_email
    from app_user u
    join membership m on m.user_id = u.id and m.is_active
   where u.id = p_user and u.is_active and not u.is_service and u.email_notifications
     and m.org_id = case p_kind
       when 'follow_up' then (select t.org_id from follow_up_task t where t.id = p_ref)
       when 'requisition_approval' then (select s.org_id from requisition_approval s where s.id = p_ref)
       when 'offer_approval' then (select o.org_id from offer o where o.id = p_ref)
       when 'feedback_owed' then (select p.org_id from interview_participant p where p.id = p_ref)
       when 'requisition_decided' then (select r.org_id from requisition_approval_round r where r.id = p_ref)
       when 'offer_approved' then (select o.org_id from offer o where o.id = p_ref)
       when 'data_request' then (select r.org_id from dsr_request r where r.id = p_ref)
       when 'mention' then (select nm.org_id from note_mention nm
                             where nm.note_id = p_ref and nm.user_id = p_user)
       when 'offer_step' then (select s.org_id from offer_approval_step s where s.id = p_ref)
       when 'offer_step_reminder' then (select s.org_id from offer_approval_step s where s.id = p_ref)
     end;
  if v_org is null then
    return false;
  end if;
  insert into team_notice (org_id, kind, ref_id, user_id) values (v_org, p_kind, p_ref, p_user)
  on conflict do nothing;
  if not found then
    return false;
  end if;
  insert into system_email (org_id, purpose, to_address, subject, body_text, send_before)
  values (v_org, 'team_notice', v_email, p_subject, p_body, now() + interval '1 day')
  returning id into v_mail;
  update team_notice set email_id = v_mail
   where kind = p_kind and ref_id = p_ref and user_id = p_user;
  return true;
end;
$$;

-- ---------------------------------------------------------------------------
-- The new hire's portal
-- ---------------------------------------------------------------------------

-- Each accepted offer still being prepared for: the start date, the first-day
-- details and welcome the team wrote, and the new hire's own checklist.
alter function portal_overview(text) rename to portal_overview_before_onboarding;
create function portal_overview(p_session_hash text) returns jsonb
language plpgsql security definer set search_path = public, pg_temp as $$
declare
  v_base jsonb;
  s      record;
begin
  v_base := portal_overview_before_onboarding(p_session_hash);
  if v_base is null then
    return v_base;
  end if;
  select * into s from portal_session_for(p_session_hash);
  return v_base || jsonb_build_object('onboarding', coalesce((
    select jsonb_agg(jsonb_build_object(
             'onboarding_id', b.id, 'job_title', j.title, 'start_date', b.start_date,
             'first_day_notes', b.first_day_notes, 'welcome_note', b.welcome_note,
             'tasks', coalesce((
               select jsonb_agg(jsonb_build_object('id', t.id, 'title', t.title,
                                                   'due_date', t.due_date,
                                                   'done', t.done_at is not null)
                                order by t.position)
                 from onboarding_task t where t.onboarding_id = b.id and t.for_candidate), '[]'))
           order by b.start_date nulls last)
      from onboarding b
      join application a on a.id = b.application_id
      join job j on j.id = a.job_id
     where a.candidate_id = any(s.candidates) and b.status = 'preparing'), '[]'::jsonb));
end $$;
revoke all on function portal_overview(text) from public;
grant execute on function portal_overview(text) to ats_app;
