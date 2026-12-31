-- 0131_automation_branches.sql
-- Automation rules get conditions, an "otherwise" step, a dry run and a
-- history across rules.
--
-- Conditions are a short list that must all hold, checked when the run is
-- due (not when it was scheduled), on things an administrator already sees:
-- the source, department, location, tags and custom fields. A rule whose
-- conditions do not hold takes its "otherwise" step, or skips. Both steps are
-- the same kinds as before: a templated email or a follow-up for a person.
-- Nothing here lets automation move, reject or hire anyone.
--
-- The dry run uses the real execution path inside a subtransaction that is
-- always rolled back, so what it reports is exactly what would happen.

alter table automation_rule
  add column conditions jsonb not null default '[]'::jsonb
    check (jsonb_typeof(conditions) = 'array' and jsonb_array_length(conditions) <= 10),
  add column else_action automation_action,
  add column else_template_id uuid references email_template(id) on delete restrict,
  add column else_assignee automation_assignee,
  add column else_task_title text
    check (else_task_title is null or length(trim(else_task_title)) between 1 and 200),
  add constraint automation_rule_else_email check (
    (else_action is not distinct from 'email_candidate') = (else_template_id is not null)),
  add constraint automation_rule_else_task check (
    (else_action is not distinct from 'follow_up_task')
      = (else_assignee is not null and else_task_title is not null)),
  add constraint automation_rule_else_needs_conditions check (
    else_action is null or jsonb_array_length(conditions) > 0),
  add constraint automation_rule_else_feedback check (
    trigger <> 'feedback_overdue' or else_action is null
    or (else_action = 'follow_up_task' and else_assignee = 'interviewer')),
  add constraint automation_rule_else_interviewer check (
    else_assignee is distinct from 'interviewer' or trigger = 'feedback_overdue');

-- Which path a run took: main, otherwise, or none (conditions failed, no otherwise).
alter table automation_run add column branch text
  check (branch is null or branch in ('main', 'otherwise', 'none'));

-- Shared templates only, as for the main step (0097).
create function automation_else_template_is_shared() returns trigger
language plpgsql security definer set search_path = public, pg_temp as $$
begin
  if exists (select 1 from email_template t where t.id = new.else_template_id
                                              and t.owner_id is not null) then
    raise exception 'Automation can only send shared templates'
      using errcode = 'check_violation';
  end if;
  return new;
end $$;
create trigger automation_rule_else_shared_template before insert or update of else_template_id
  on automation_rule for each row when (new.else_template_id is not null)
  execute function automation_else_template_is_shared();

-- Text compares ignore case. A custom field holding a list matches when any
-- item matches. An unknown field never holds, so a mistake skips, never sends.
create function automation_condition_holds(p_cond jsonb, a application, c candidate, j job)
returns boolean language plpgsql stable security definer set search_path = public, pg_temp as $$
declare
  v_field text := p_cond->>'field';
  v_value text := lower(coalesce(p_cond->>'value', ''));
  v_key   text := p_cond->>'key';
  v_doc   jsonb;
  v_hit   boolean;
begin
  if v_field = 'source' then
    v_hit := exists (select 1 from candidate_source s where s.id = a.source_id
                                                        and lower(s.name) = v_value);
  elsif v_field = 'department' then
    v_hit := exists (select 1 from department d where d.id = j.department_id
                                                  and lower(d.name) = v_value);
  elsif v_field = 'location' then
    v_hit := exists (select 1 from job_location jl join location l on l.id = jl.location_id
                      where jl.job_id = j.id
                        and (lower(l.name) = v_value or lower(coalesce(l.city, '')) = v_value));
  elsif v_field = 'tag' then
    v_hit := exists (select 1 from candidate_tag ct join tag t on t.id = ct.tag_id
                      where ct.candidate_id = any(candidate_family(c.id))
                        and lower(t.name::text) = v_value);
  elsif v_field = 'prospect' then
    v_hit := a.is_prospect = (v_value = 'true');
  elsif v_field in ('candidate_field', 'job_field') then
    v_doc := case v_field when 'candidate_field' then c.custom_fields else j.custom_fields end;
    if v_key is null or not (v_doc ? v_key) then
      v_hit := false;
    elsif jsonb_typeof(v_doc->v_key) = 'array' then
      v_hit := exists (select 1 from jsonb_array_elements_text(v_doc->v_key) e
                        where lower(e) = v_value);
    else
      v_hit := lower(v_doc->>v_key) = v_value;
    end if;
  else
    return false;
  end if;
  return case when p_cond->>'op' = 'is_not' then not v_hit else v_hit end;
end $$;
revoke all on function automation_condition_holds(jsonb, application, candidate, job) from public;

create function automation_conditions_hold(p_conds jsonb, a application, c candidate, j job)
returns boolean language plpgsql stable security definer set search_path = public, pg_temp as $$
declare
  cond jsonb;
begin
  for cond in select * from jsonb_array_elements(coalesce(p_conds, '[]'::jsonb)) loop
    if not automation_condition_holds(cond, a, c, j) then
      return false;
    end if;
  end loop;
  return true;
end $$;
revoke all on function automation_conditions_hold(jsonb, application, candidate, job) from public;

create or replace function automation_execute(p_run uuid) returns automation_run_status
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
  v_branch   text := 'main';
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
  if r.trigger in ('application_received', 'stage_entered', 'stage_idle', 'feedback_overdue',
                   'requirement_missed')
     and a.status not in ('active', 'on_hold') then
    perform automation_finish(p_run, 'skipped', 'The application is closed.');
    return 'skipped';
  end if;
  if r.trigger = 'requirement_missed' and not automation_requirement_still_missed(a.id) then
    perform automation_finish(p_run, 'skipped', 'Nothing on this application misses a requirement.');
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

  -- Conditions (0131): checked now, like everything else. When they do not
  -- hold, the rule takes its "otherwise" step if it has one, or skips.
  if not automation_conditions_hold(r.conditions, a, c, j) then
    if r.else_action is null then
      update automation_run set branch = 'none' where id = p_run;
      perform automation_finish(p_run, 'skipped', 'The rule''s conditions did not match.');
      return 'skipped';
    end if;
    v_branch := 'otherwise';
    r.action := r.else_action;
    r.template_id := r.else_template_id;
    r.assignee := r.else_assignee;
    r.task_title := r.else_task_title;
  end if;
  update automation_run set branch = v_branch where id = p_run;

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

-- The dry run. Runs the rule against one application through the real
-- execution path, reports what happened, then rolls all of it back: no email
-- is queued, no follow-up made, no run recorded. A rule that is switched off
-- is tested as if the caller had switched it on.
create function automation_test(p_rule uuid, p_application uuid)
returns table (status text, branch text, outcome text, recipient text, subject text,
               body text, task_title text, assignee_name text)
language plpgsql security definer set search_path = public, pg_temp as $$
declare
  r       automation_rule;
  a       application;
  v_run   uuid;
  v_entry uuid;
  v_interview uuid;
  v_interviewer uuid;
  v_status automation_run_status;
begin
  if not is_org_admin() then
    raise exception 'Only an owner or administrator can test automation'
      using errcode = 'insufficient_privilege';
  end if;
  select * into r from automation_rule where id = p_rule and org_id = current_org_id();
  if not found then
    raise exception 'No such rule' using errcode = 'no_data_found';
  end if;
  select * into a from application where id = p_application and org_id = current_org_id();
  if not found then
    raise exception 'No such application' using errcode = 'no_data_found';
  end if;
  select e.id into v_entry from application_stage_entry e
   where e.application_id = a.id and e.exited_at is null order by e.entered_at desc limit 1;
  if r.trigger = 'feedback_overdue' then
    select i.id, p.user_id into v_interview, v_interviewer
      from interview i
      join interview_participant p on p.interview_id = i.id and p.role = 'interviewer'
     where i.application_id = a.id and i.status in ('scheduled', 'rescheduled', 'completed')
     order by i.scheduled_start desc nulls last limit 1;
    if v_interview is null then
      status := 'skipped';
      outcome := 'This application has no interview with an interviewer to remind.';
      return next;
      return;
    end if;
  end if;

  begin
    if not r.is_active then
      update automation_rule set is_active = true, activated_by = current_user_id(),
                                 activated_at = now()
       where id = r.id;
    end if;
    insert into automation_run (org_id, rule_id, application_id, event_key, stage_entry_id,
                                interview_id, assignee_id, event_at, due_at)
    values (r.org_id, r.id, a.id, 'test:' || gen_random_uuid(),
            case when r.trigger in ('stage_entered', 'stage_idle') then v_entry end,
            v_interview, v_interviewer, now(), now())
    returning id into v_run;
    v_status := automation_execute(v_run);
    select ar.status::text, ar.branch, ar.outcome,
           array_to_string(m.to_addresses, ', '), m.subject, m.body_text, t.title, u.full_name
      into status, branch, outcome, recipient, subject, body, task_title, assignee_name
      from automation_run ar
      left join message m on m.id = ar.message_id
      left join follow_up_task t on t.id = ar.task_id
      left join app_user u on u.id = t.assignee_id
     where ar.id = v_run;
    raise exception 'automation test rolled back' using errcode = 'ATST1';
  exception when sqlstate 'ATST1' then
    null;
  end;
  return next;
end $$;
revoke all on function automation_test(uuid, uuid) from public;
grant execute on function automation_test(uuid, uuid) to ats_app;
