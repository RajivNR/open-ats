-- 0066_requirement_missed_automation.sql
-- Scheduling and running the rule migration 0065 added.
--
-- A separate file because a new enum value cannot be read in the transaction
-- that added it, and these function bodies read 'requirement_missed'.
--
-- One run per application, not per answer: an applicant who misses three
-- requirements is one person to look at, not three follow-ups. The event is the
-- first missed answer on the application, which is also what decides whether it
-- falls after the rule was switched on.

create or replace function automation_schedule(p_org uuid default null) returns integer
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

    elsif r.trigger = 'requirement_missed' then
      insert into automation_run (org_id, rule_id, application_id, event_key, event_at, due_at)
      select r.org_id, r.id, x.application_id, 'missed:' || x.application_id, x.missed_at,
             x.missed_at + make_interval(mins => r.delay_minutes)
        from (
          select ans.application_id, min(ans.answered_at) as missed_at
            from application_answer ans
           where ans.org_id = r.org_id and ans.meets_requirement = false
           group by ans.application_id
        ) x
        join application a on a.id = x.application_id
       where x.missed_at >= r.activated_at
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

-- The re-check before acting. A missed requirement is settled once it is
-- looked at, so the follow-up is skipped when the application has closed or
-- when nothing on it misses a requirement any more.
create function automation_requirement_still_missed(p_application uuid) returns boolean
language sql stable security definer set search_path = public, pg_temp as $$
  select exists (select 1 from application_answer ans
                  where ans.application_id = p_application and ans.meets_requirement = false);
$$;
revoke all on function automation_requirement_still_missed(uuid) from public;


-- Running one. Unchanged from migration 0042 except for the two checks a
-- missed requirement needs: the application must still be open, and something
-- on it must still miss a requirement when the follow-up is about to be made.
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
