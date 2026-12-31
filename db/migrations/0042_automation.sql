-- 0042_automation.sql
-- Follow-up automation: rules an administrator configures, run by the worker.
--
-- Three commitments shape this file. Automation never decides anything about
-- a candidate; it sends a templated message or reminds a person. A rule acts
-- only on events after it was switched on, so enabling one never sweeps up a
-- backlog. And every action is re-checked at the moment it runs, because the
-- world changes during a delay: the candidate moved on, was erased, withdrew
-- consent, or the rule was switched off.

create type automation_trigger as enum (
  'application_received',   -- an application's first decision
  'stage_entered',          -- an application enters a stage of the given kind
  'stage_idle',             -- an application has sat in a stage for idle_days
  'application_rejected',   -- a rejection is recorded
  'feedback_overdue'        -- an interviewer owes a scorecard overdue_hours after the interview
);

create type automation_action as enum ('email_candidate', 'follow_up_task');

create type automation_assignee as enum ('job_owner', 'hiring_manager', 'job_recruiter', 'interviewer');

create table automation_rule (
  id            uuid primary key default uuid_generate_v7(),
  org_id        uuid not null references organization(id) on delete cascade,
  name          text not null check (length(trim(name)) between 1 and 200),
  trigger       automation_trigger not null,
  job_id        uuid references job(id) on delete cascade,     -- null: every job
  stage_kind    stage_kind,                                    -- null: any stage
  idle_days     integer check (idle_days between 1 and 365),
  overdue_hours integer check (overdue_hours between 1 and 720),
  action        automation_action not null,
  delay_minutes integer not null default 0 check (delay_minutes between 0 and 43200),
  template_id   uuid references email_template(id) on delete restrict,
  assignee      automation_assignee,
  task_title    text check (task_title is null or length(trim(task_title)) between 1 and 200),
  is_active     boolean not null default false,
  -- The person whose authority the rule acts under, stamped on activation.
  -- Messages are sent as them; if they leave, the rule stops acting.
  activated_by  uuid references app_user(id) on delete set null,
  activated_at  timestamptz,
  created_by    uuid references app_user(id) on delete set null,
  created_at    timestamptz not null default now(),
  updated_at    timestamptz not null default now(),
  unique (org_id, name),
  constraint automation_rule_idle check ((trigger = 'stage_idle') = (idle_days is not null)),
  constraint automation_rule_overdue check ((trigger = 'feedback_overdue') = (overdue_hours is not null)),
  constraint automation_rule_stage check (
    stage_kind is null or trigger in ('stage_entered', 'stage_idle')),
  constraint automation_rule_email check (
    (action = 'email_candidate') = (template_id is not null)),
  constraint automation_rule_task check (
    (action = 'follow_up_task') = (assignee is not null and task_title is not null)),
  -- Overdue feedback is an internal matter: remind the interviewer, never write to the candidate.
  constraint automation_rule_feedback check (
    trigger <> 'feedback_overdue' or (action = 'follow_up_task' and assignee = 'interviewer')),
  constraint automation_rule_interviewer check (
    assignee is distinct from 'interviewer' or trigger = 'feedback_overdue'),
  constraint automation_rule_activation check (
    not is_active or (activated_at is not null and activated_by is not null))
);
create index on automation_rule (org_id) where is_active;

create trigger automation_rule_updated_at before update on automation_rule
  for each row execute function set_updated_at();

create type automation_run_status as enum ('scheduled', 'done', 'skipped', 'cancelled');

-- One row per rule per event, forever. The unique key is what makes the
-- scheduler safe to run as often as it likes.
create table automation_run (
  id             uuid primary key default uuid_generate_v7(),
  org_id         uuid not null references organization(id) on delete cascade,
  rule_id        uuid not null references automation_rule(id) on delete cascade,
  application_id uuid not null references application(id) on delete cascade,
  event_key      text not null,
  -- For feedback: the interview and the interviewer who owes it.
  interview_id   uuid references interview(id) on delete cascade,
  assignee_id    uuid references app_user(id) on delete set null,
  -- For stage rules: the stay in the stage that fired it.
  stage_entry_id uuid references application_stage_entry(id) on delete cascade,
  event_at       timestamptz not null,
  due_at         timestamptz not null,
  status         automation_run_status not null default 'scheduled',
  outcome        text,
  message_id     uuid references message(id) on delete set null,
  task_id        uuid,
  created_at     timestamptz not null default now(),
  finished_at    timestamptz,
  unique (rule_id, event_key),
  constraint automation_run_finished check ((status = 'scheduled') = (finished_at is null))
);
create index on automation_run (due_at) where status = 'scheduled';
create index on automation_run (rule_id, created_at desc);

create table follow_up_task (
  id             uuid primary key default uuid_generate_v7(),
  org_id         uuid not null references organization(id) on delete cascade,
  application_id uuid not null references application(id) on delete cascade,
  rule_id        uuid references automation_rule(id) on delete set null,
  interview_id   uuid references interview(id) on delete set null,
  assignee_id    uuid not null references app_user(id) on delete cascade,
  title          text not null,
  due_at         timestamptz not null,
  completed_at   timestamptz,
  completed_by   uuid references app_user(id) on delete set null,
  created_at     timestamptz not null default now()
);
create index on follow_up_task (assignee_id, due_at) where completed_at is null;
alter table automation_run
  add constraint automation_run_task foreign key (task_id) references follow_up_task(id) on delete set null;

-- ---------------------------------------------------------------------------
-- Access
-- ---------------------------------------------------------------------------

do $$ declare t text; begin
  foreach t in array array['automation_rule', 'automation_run', 'follow_up_task'] loop
    execute format('alter table %I enable row level security', t);
    execute format('alter table %I force row level security', t);
    execute format('create policy tenant_isolation on %I using (org_id = current_org_id())'
                   ' with check (org_id = current_org_id())', t);
  end loop;
end $$;

-- Rules and their run log are configuration: administrators only.
create policy automation_admin on automation_rule as restrictive
  using (is_org_admin()) with check (is_org_admin());
grant select, insert, update on automation_rule to ats_app;
create policy automation_run_admin on automation_run as restrictive for select
  using (is_org_admin());
grant select on automation_run to ats_app;

-- A task belongs to its assignee, and stays within what they may see.
create policy task_read on follow_up_task as restrictive for select using (
  (assignee_id = current_user_id() or is_org_admin())
  and exists (select 1 from application a where a.id = application_id and can_view_job(a.job_id))
);
create policy task_complete on follow_up_task as restrictive for update
  using (assignee_id = current_user_id()) with check (assignee_id = current_user_id());
grant select, update (completed_at, completed_by) on follow_up_task to ats_app;

-- ---------------------------------------------------------------------------
-- Scheduling: turn events into runs
-- ---------------------------------------------------------------------------

-- Idempotent. Only events at or after a rule's activation qualify, so running
-- this late, twice, or after a restart schedules each event exactly once.
create function automation_schedule(p_org uuid default null) returns integer
language plpgsql security definer set search_path = public, pg_temp as $$
declare
  r automation_rule;
  n integer := 0;
  added integer;
begin
  for r in
    select * from automation_rule
     where is_active and (p_org is null or org_id = p_org)
     order by created_at
  loop
    added := 0;
    if r.trigger in ('application_received', 'application_rejected') then
      insert into automation_run (org_id, rule_id, application_id, event_key, event_at, due_at)
      select r.org_id, r.id, d.application_id, 'decision:' || d.id, d.occurred_at,
             d.occurred_at + make_interval(mins => r.delay_minutes)
        from decision d
        join application a on a.id = d.application_id
       where d.org_id = r.org_id
         and d.decision_type = case r.trigger when 'application_received' then 'apply'::decision_type
                                              else 'reject'::decision_type end
         and d.occurred_at >= r.activated_at
         and (r.job_id is null or a.job_id = r.job_id)
      on conflict (rule_id, event_key) do nothing;
      get diagnostics added = row_count;

    elsif r.trigger = 'stage_entered' then
      insert into automation_run (org_id, rule_id, application_id, event_key, stage_entry_id,
                                  event_at, due_at)
      select r.org_id, r.id, e.application_id, 'entry:' || e.id, e.id, e.entered_at,
             e.entered_at + make_interval(mins => r.delay_minutes)
        from application_stage_entry e
        join application a on a.id = e.application_id
        join job_stage s on s.id = e.job_stage_id
       where e.org_id = r.org_id
         and e.entered_at >= r.activated_at
         and (r.stage_kind is null or s.kind = r.stage_kind)
         and (r.job_id is null or a.job_id = r.job_id)
      on conflict (rule_id, event_key) do nothing;
      get diagnostics added = row_count;

    elsif r.trigger = 'stage_idle' then
      -- The event is the moment the stay became idle, which must itself fall
      -- after activation: switching the rule on does not chase every old stall.
      insert into automation_run (org_id, rule_id, application_id, event_key, stage_entry_id,
                                  event_at, due_at)
      select r.org_id, r.id, e.application_id, 'idle:' || e.id, e.id,
             e.entered_at + make_interval(days => r.idle_days),
             e.entered_at + make_interval(days => r.idle_days, mins => r.delay_minutes)
        from application_stage_entry e
        join application a on a.id = e.application_id
        join job_stage s on s.id = e.job_stage_id
       where e.org_id = r.org_id
         and e.exited_at is null
         and a.status = 'active'
         and not s.is_terminal
         and e.entered_at + make_interval(days => r.idle_days) <= now()
         and e.entered_at + make_interval(days => r.idle_days) >= r.activated_at
         and (r.stage_kind is null or s.kind = r.stage_kind)
         and (r.job_id is null or a.job_id = r.job_id)
      on conflict (rule_id, event_key) do nothing;
      get diagnostics added = row_count;

    elsif r.trigger = 'feedback_overdue' then
      insert into automation_run (org_id, rule_id, application_id, event_key, interview_id,
                                  assignee_id, event_at, due_at)
      select r.org_id, r.id, i.application_id, 'feedback:' || i.id || ':' || p.user_id, i.id,
             p.user_id, x.overdue_at, x.overdue_at + make_interval(mins => r.delay_minutes)
        from interview i
        join application a on a.id = i.application_id
        join interview_participant p on p.interview_id = i.id and p.role = 'interviewer'
        cross join lateral (
          select coalesce(i.scheduled_end, i.scheduled_start + interval '1 hour')
                 + make_interval(hours => r.overdue_hours) as overdue_at
        ) x
       where i.org_id = r.org_id
         and i.status in ('scheduled', 'rescheduled', 'completed')
         and i.scheduled_start is not null
         and x.overdue_at <= now()
         and x.overdue_at >= r.activated_at
         and not exists (select 1 from scorecard sc
                          where sc.interview_id = i.id and sc.submitted_by = p.user_id)
         and (r.job_id is null or a.job_id = r.job_id)
      on conflict (rule_id, event_key) do nothing;
      get diagnostics added = row_count;
    end if;
    n := n + added;
  end loop;
  return n;
end $$;

-- ---------------------------------------------------------------------------
-- Execution: re-check, then act, in one transaction per run
-- ---------------------------------------------------------------------------

create function automation_finish(p_run uuid, p_status automation_run_status, p_outcome text)
returns void language sql security definer set search_path = public, pg_temp as $$
  update automation_run set status = p_status, outcome = p_outcome, finished_at = now()
   where id = p_run and status = 'scheduled';
$$;
revoke all on function automation_finish(uuid, automation_run_status, text) from public;

create function automation_execute(p_run uuid) returns automation_run_status
language plpgsql security definer set search_path = public, pg_temp as $$
declare
  run        automation_run;
  r          automation_rule;
  a          application;
  c          candidate;
  j          job;
  entry      application_stage_entry;
  tpl        email_template;
  v_family   uuid[];
  v_email    text;
  v_sender   app_user;
  v_assignee uuid;
  v_subject  text;
  v_body     text;
  v_conv     uuid;
  v_msg      uuid;
  v_task     uuid;
  v_withdrawn boolean;
  v_unknown  text;
  v_prev_org text := current_setting('ats.org_id', true);
begin
  select * into run from automation_run where id = p_run and status = 'scheduled' for update skip locked;
  if not found then return null; end if;
  if run.due_at > now() then return 'scheduled'; end if;
  perform set_config('ats.org_id', run.org_id::text, true);

  select * into r from automation_rule where id = run.rule_id;
  select * into a from application where id = run.application_id;
  select * into j from job where id = a.job_id;
  select * into c from candidate where id = canonical_candidate(a.candidate_id);

  -- Conditions that make acting wrong, checked now rather than when scheduled.
  if not r.is_active then
    perform automation_finish(p_run, 'cancelled', 'The rule was switched off.');
    return 'cancelled';
  end if;
  if c.redacted_at is not null then
    perform automation_finish(p_run, 'skipped', 'The candidate''s personal data was erased.');
    return 'skipped';
  end if;
  if r.trigger in ('application_received', 'stage_entered', 'stage_idle', 'feedback_overdue')
     and a.status not in ('active', 'on_hold') then
    perform automation_finish(p_run, 'skipped', 'The application is closed.');
    return 'skipped';
  end if;
  if r.trigger = 'application_rejected' and a.status <> 'rejected' then
    perform automation_finish(p_run, 'skipped', 'The application is no longer rejected.');
    return 'skipped';
  end if;
  if run.stage_entry_id is not null then
    select * into entry from application_stage_entry where id = run.stage_entry_id;
    if entry.exited_at is not null then
      perform automation_finish(p_run, 'skipped', 'The candidate has moved on from that stage.');
      return 'skipped';
    end if;
  end if;
  if r.trigger = 'feedback_overdue' and (
       exists (select 1 from scorecard sc where sc.interview_id = run.interview_id
                                            and sc.submitted_by = run.assignee_id)
    or exists (select 1 from interview i where i.id = run.interview_id
                                           and i.status in ('cancelled', 'no_show'))) then
    perform automation_finish(p_run, 'skipped', 'The feedback is no longer owed.');
    return 'skipped';
  end if;

  select u.* into v_sender from app_user u
    join membership m on m.user_id = u.id and m.org_id = r.org_id
   where u.id = r.activated_by and m.is_active and m.role in ('owner', 'admin');
  if not found then
    perform automation_finish(p_run, 'skipped',
      'The administrator who switched the rule on is no longer an active administrator.');
    return 'skipped';
  end if;

  if r.action = 'email_candidate' then
    v_family := candidate_family(c.id);
    select cr.granted = false into v_withdrawn from consent_record cr
     where cr.candidate_id = any(v_family) and cr.purpose = 'application_processing'
     order by cr.occurred_at desc, cr.id desc limit 1;
    if coalesce(v_withdrawn, false) then
      perform automation_finish(p_run, 'skipped', 'The candidate withdrew consent to processing.');
      return 'skipped';
    end if;
    select e.email into v_email from candidate_email e
     where e.candidate_id = any(v_family) order by e.is_primary desc, e.email limit 1;
    if v_email is null then
      perform automation_finish(p_run, 'skipped', 'The candidate has no email address.');
      return 'skipped';
    end if;
    select * into tpl from email_template where id = r.template_id;
    if not tpl.is_active then
      perform automation_finish(p_run, 'skipped', 'The email template is inactive.');
      return 'skipped';
    end if;

    v_subject := tpl.subject;
    v_body := tpl.body_md;
    -- A fixed vocabulary, so a template cannot reach anything else.
    v_subject := replace(replace(replace(replace(v_subject,
      '{{candidate_first_name}}', coalesce(c.preferred_name, c.first_name, 'there')),
      '{{candidate_name}}', coalesce(nullif(trim(concat_ws(' ', coalesce(c.preferred_name, c.first_name), c.last_name)), ''), 'there')),
      '{{job_title}}', j.title),
      '{{organization_name}}', (select name from organization where id = r.org_id));
    v_body := replace(replace(replace(replace(v_body,
      '{{candidate_first_name}}', coalesce(c.preferred_name, c.first_name, 'there')),
      '{{candidate_name}}', coalesce(nullif(trim(concat_ws(' ', coalesce(c.preferred_name, c.first_name), c.last_name)), ''), 'there')),
      '{{job_title}}', j.title),
      '{{organization_name}}', (select name from organization where id = r.org_id));
    v_unknown := substring(v_subject || ' ' || v_body from '\{\{[^}]*\}\}');
    if v_unknown is not null then
      perform automation_finish(p_run, 'skipped',
        format('The template uses %s, which automation cannot fill in.', v_unknown));
      return 'skipped';
    end if;

    select id into v_conv from conversation
     where candidate_id = c.id and not is_archived order by created_at desc limit 1;
    if v_conv is null then
      insert into conversation (org_id, candidate_id, application_id, subject)
      values (r.org_id, c.id, a.id, v_subject) returning id into v_conv;
    end if;
    insert into message (org_id, conversation_id, direction, status, from_address, to_addresses,
                         subject, body_text, template_id, sent_by)
    values (r.org_id, v_conv, 'outbound', 'queued', v_sender.email, array[v_email],
            v_subject, v_body, tpl.id, v_sender.id)
    returning id into v_msg;
    update automation_run set message_id = v_msg where id = p_run;
    perform automation_finish(p_run, 'done', 'Email queued.');

  else
    v_assignee := case r.assignee
      when 'interviewer' then run.assignee_id
      when 'hiring_manager' then j.hiring_manager_id
      when 'job_owner' then j.created_by
      when 'job_recruiter' then coalesce(
        (select t.user_id from job_team_member t where t.job_id = j.id and t.role = 'recruiter'
          order by t.created_at, t.user_id limit 1),
        j.created_by)
    end;
    if v_assignee is null or not exists (
         select 1 from membership m where m.org_id = r.org_id and m.user_id = v_assignee
                                      and m.is_active) then
      perform automation_finish(p_run, 'skipped', 'Nobody active holds that responsibility for the job.');
      return 'skipped';
    end if;
    insert into follow_up_task (org_id, application_id, rule_id, interview_id, assignee_id,
                                title, due_at)
    values (r.org_id, a.id, r.id, run.interview_id, v_assignee,
            replace(replace(r.task_title,
              '{{candidate_name}}', coalesce(nullif(trim(concat_ws(' ', c.first_name, c.last_name)), ''), 'a candidate')),
              '{{job_title}}', j.title),
            now())
    returning id into v_task;
    update automation_run set task_id = v_task where id = p_run;
    perform automation_finish(p_run, 'done', 'Follow-up created.');
  end if;

  perform set_config('ats.org_id', coalesce(v_prev_org, ''), true);
  return 'done';
end $$;
revoke all on function automation_execute(uuid) from public;

-- The worker's entry point: schedule, then run whatever is due.
create function automation_process(p_limit integer default 200, p_org uuid default null)
returns table (done integer, skipped integer, cancelled integer)
language plpgsql security definer set search_path = public, pg_temp as $$
declare
  v_run uuid;
  v_status automation_run_status;
begin
  done := 0; skipped := 0; cancelled := 0;
  perform automation_schedule(p_org);
  for v_run in
    select id from automation_run
     where status = 'scheduled' and due_at <= now() and (p_org is null or org_id = p_org)
     order by due_at, id
     limit greatest(1, least(p_limit, 5000))
  loop
    v_status := automation_execute(v_run);
    if v_status = 'done' then done := done + 1;
    elsif v_status = 'skipped' then skipped := skipped + 1;
    elsif v_status = 'cancelled' then cancelled := cancelled + 1;
    end if;
  end loop;
  return next;
end $$;
revoke all on function automation_process(integer, uuid) from public;
grant execute on function automation_process(integer, uuid) to ats_app;

-- An administrator's "run now", limited to their own organization.
create function automation_process_mine() returns table (done integer, skipped integer, cancelled integer)
language plpgsql security definer set search_path = public, pg_temp as $$
begin
  if not is_org_admin() then
    raise exception 'Only an owner or administrator can run automation'
      using errcode = 'insufficient_privilege';
  end if;
  return query select * from automation_process(1000, current_org_id());
end $$;
revoke all on function automation_process_mine() from public;
grant execute on function automation_process_mine() to ats_app;

-- Switching a rule off cancels what it had scheduled.
create function automation_rule_deactivated() returns trigger
language plpgsql security definer set search_path = public, pg_temp as $$
begin
  if old.is_active and not new.is_active then
    update automation_run
       set status = 'cancelled', outcome = 'The rule was switched off.', finished_at = now()
     where rule_id = new.id and status = 'scheduled';
  end if;
  -- An active rule's meaning is fixed; changing it means switching it off first,
  -- so every run on record was scheduled under the rule as it now reads.
  if old.is_active and new.is_active and
     (new.trigger, new.job_id, new.stage_kind, new.idle_days, new.overdue_hours, new.action,
      new.delay_minutes, new.template_id, new.assignee, new.task_title)
     is distinct from
     (old.trigger, old.job_id, old.stage_kind, old.idle_days, old.overdue_hours, old.action,
      old.delay_minutes, old.template_id, old.assignee, old.task_title) then
    raise exception 'Switch the rule off before changing what it does'
      using errcode = 'restrict_violation';
  end if;
  -- Activation is signed by whoever is signed in. Without a session (a
  -- migration or an operator's script) the supplied activator stands.
  if new.is_active and not old.is_active then
    new.activated_at := now();
    new.activated_by := coalesce(current_user_id(), new.activated_by);
  end if;
  return new;
end $$;
create trigger automation_rule_state before update on automation_rule
  for each row execute function automation_rule_deactivated();
