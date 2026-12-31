-- interview, interview_participant, scorecard and scorecard_response (0005)
-- are in the state note and message were before their own scoping
-- migrations: only the blanket tenant-wide RLS since they were created, so
-- any active org member could read or schedule an interview, or read or
-- submit a scorecard, for any application. Scope them to the same
-- application access (can_view_job/can_manage_job) the pipeline itself uses.
--
-- scorecard_template, scorecard_attribute and job_stage_scorecard are left on
-- tenant-wide RLS deliberately: a scorecard template is an org-wide resource,
-- like email_template, not tied to one candidate or application.
create policy interview_read on interview as restrictive using (
  exists (select 1 from application a where a.id = interview.application_id and can_view_job(a.job_id))
);
create policy interview_write on interview as restrictive for insert with check (
  exists (select 1 from application a where a.id = interview.application_id and can_manage_job(a.job_id))
);
create policy interview_update on interview as restrictive for update using (
  exists (select 1 from application a where a.id = interview.application_id and can_manage_job(a.job_id))
) with check (
  exists (select 1 from application a where a.id = interview.application_id and can_manage_job(a.job_id))
);

create policy interview_participant_read on interview_participant as restrictive using (
  exists (
    select 1 from interview i join application a on a.id = i.application_id
     where i.id = interview_participant.interview_id and can_view_job(a.job_id)
  )
);
create policy interview_participant_write on interview_participant as restrictive for insert with check (
  exists (
    select 1 from interview i join application a on a.id = i.application_id
     where i.id = interview_participant.interview_id and can_manage_job(a.job_id)
  )
);
create policy interview_participant_delete on interview_participant as restrictive for delete using (
  exists (
    select 1 from interview i join application a on a.id = i.application_id
     where i.id = interview_participant.interview_id and can_manage_job(a.job_id)
  )
);
-- A participant may record their own invite response even without manage
-- rights on the job; whoever scheduled it may also update it on their behalf.
create policy interview_participant_respond on interview_participant as restrictive for update using (
  user_id = current_user_id() or exists (
    select 1 from interview i join application a on a.id = i.application_id
     where i.id = interview_participant.interview_id and can_manage_job(a.job_id)
  )
) with check (
  user_id = current_user_id() or exists (
    select 1 from interview i join application a on a.id = i.application_id
     where i.id = interview_participant.interview_id and can_manage_job(a.job_id)
  )
);

-- View access is enough to submit a scorecard: an interviewer assigned to
-- the job but with no management rights is exactly who should be able to.
create policy scorecard_read on scorecard as restrictive using (
  exists (select 1 from application a where a.id = scorecard.application_id and can_view_job(a.job_id))
);
create policy scorecard_write on scorecard as restrictive for insert with check (
  submitted_by = current_user_id()
  and exists (select 1 from application a where a.id = scorecard.application_id and can_view_job(a.job_id))
);
-- Only the interviewer who wrote it may revise it -- not even a manager, the
-- same reasoning as a note's author being the only one who can edit it.
create policy scorecard_update on scorecard as restrictive for update
  using (submitted_by = current_user_id()) with check (submitted_by = current_user_id());

create policy scorecard_response_read on scorecard_response as restrictive using (
  exists (
    select 1 from scorecard s join application a on a.id = s.application_id
     where s.id = scorecard_response.scorecard_id and can_view_job(a.job_id)
  )
);
create policy scorecard_response_write on scorecard_response as restrictive for insert with check (
  exists (select 1 from scorecard s where s.id = scorecard_response.scorecard_id
    and s.submitted_by = current_user_id())
);
create policy scorecard_response_update on scorecard_response as restrictive for update
  using (exists (select 1 from scorecard s where s.id = scorecard_response.scorecard_id
    and s.submitted_by = current_user_id()))
  with check (exists (select 1 from scorecard s where s.id = scorecard_response.scorecard_id
    and s.submitted_by = current_user_id()));

-- A default scorecard so submitting feedback works the moment a job stage of
-- kind 'interview' exists, without first building a template editor. Added to
-- install_org_defaults() (0010) so new organizations get it, and applied
-- below to organizations that already exist.
create or replace function install_org_defaults(p_org uuid) returns void
language plpgsql as $$
declare
  v_template uuid;
  v_scorecard_template uuid;
begin
  insert into reason_code (org_id, code, label, category, description, requires_note, is_system, position)
  values
    (p_org, 'skills_gap',        'Skills or experience gap',      'rejection', 'Did not meet the requirements set out on the requisition.', false, true, 10),
    (p_org, 'stronger_pool',     'Stronger candidates available', 'rejection', 'Qualified, but not among those advanced for this role.',   false, true, 20),
    (p_org, 'compensation',      'Compensation misaligned',       'rejection', 'Expectations outside the approved range.',                 false, true, 30),
    (p_org, 'location_or_rtw',   'Location or right to work',     'rejection', 'Cannot work in the required location or jurisdiction.',    false, true, 40),
    (p_org, 'interview_outcome', 'Interview outcome',             'rejection', 'Did not meet the bar on the recorded scorecards.',          true, true, 50),
    (p_org, 'role_closed',       'Role closed or paused',         'rejection', 'Requisition withdrawn before a decision was reached.',     false, true, 60),
    (p_org, 'duplicate',         'Duplicate application',         'rejection', 'Already in process for this requisition.',                 false, true, 70),
    (p_org, 'other_rejection',   'Other',                         'rejection', 'Anything the codes above do not cover. Requires a note.',   true, true, 99),

    (p_org, 'accepted_other',    'Accepted another offer',        'withdrawal', null, false, true, 10),
    (p_org, 'compensation_gap',  'Compensation expectations',     'withdrawal', null, false, true, 20),
    (p_org, 'timing',            'Timing or availability',        'withdrawal', null, false, true, 30),
    (p_org, 'process_length',    'Process took too long',         'withdrawal', null, false, true, 40),
    (p_org, 'unresponsive',      'Lost contact',                  'withdrawal', null, false, true, 50),
    (p_org, 'other_withdrawal',  'Other',                         'withdrawal', null,  true, true, 99),

    (p_org, 'req_on_hold',       'Requisition on hold',           'hold',      null, false, true, 10),
    (p_org, 'awaiting_panel',    'Awaiting panel availability',   'hold',      null, false, true, 20),
    (p_org, 'candidate_paused',  'Candidate asked to pause',      'hold',      null, false, true, 30),

    (p_org, 'offer_comp',        'Compensation',                  'offer_declined', null, false, true, 10),
    (p_org, 'offer_counter',     'Counter-offer accepted',        'offer_declined', null, false, true, 20),
    (p_org, 'offer_other_role',  'Took another role',             'offer_declined', null, false, true, 30),
    (p_org, 'offer_other',       'Other',                         'offer_declined', null,  true, true, 99)
  on conflict (org_id, code) do nothing;

  insert into pipeline_template (org_id, name, description, is_default)
  values (p_org, 'Standard', 'Six-stage default pipeline.', true)
  on conflict (org_id, name) do nothing
  returning id into v_template;

  if v_template is null then
    select id into v_template from pipeline_template
     where org_id = p_org and name = 'Standard';
  end if;

  if not exists (
    select 1 from pipeline_template_stage where template_id = v_template
  ) then
    insert into pipeline_template_stage (org_id, template_id, name, kind, position, is_terminal)
    values
      (p_org, v_template, 'Applied',   'applied',   10, false),
      (p_org, v_template, 'Review',    'review',    20, false),
      (p_org, v_template, 'Screen',    'screen',    30, false),
      (p_org, v_template, 'Interview', 'interview', 40, false),
      (p_org, v_template, 'Offer',     'offer',     50, false),
      (p_org, v_template, 'Hired',     'hired',     60, true);
  end if;

  insert into retention_policy (org_id, subject, retain_days, method, basis)
  values
    (p_org, 'prospect',         365, 'anonymize', 'Legitimate interest in sourcing. Review annually.'),
    (p_org, 'active_applicant', 730, 'anonymize', 'Necessary for the recruitment process.'),
    (p_org, 'rejected',         365, 'anonymize', 'Retained to defend against a discrimination claim.'),
    (p_org, 'withdrawn',        365, 'anonymize', 'Retained to defend against a discrimination claim.'),
    (p_org, 'hired',           2555, 'anonymize', 'Employment record. Seven years.')
  on conflict (org_id, subject) do nothing;

  insert into posting_channel (org_id, kind, name)
  values (p_org, 'careers_site', 'Careers site')
  on conflict (org_id, name) do nothing;

  insert into candidate_source (org_id, kind, name)
  values
    (p_org, 'inbound',   'Careers site'),
    (p_org, 'referral',  'Employee referral'),
    (p_org, 'sourced',   'Outbound sourcing'),
    (p_org, 'job_board', 'Job board')
  on conflict (org_id, name) do nothing;

  insert into scorecard_template (org_id, name, description)
  values (p_org, 'General interview feedback', 'Default scorecard for any interview stage.')
  on conflict (org_id, name) do nothing
  returning id into v_scorecard_template;

  if v_scorecard_template is null then
    select id into v_scorecard_template from scorecard_template
     where org_id = p_org and name = 'General interview feedback';
  end if;

  if not exists (
    select 1 from scorecard_attribute where template_id = v_scorecard_template
  ) then
    insert into scorecard_attribute (org_id, template_id, name, description, kind,
                                     scale_min, scale_max, weight, is_required, position)
    values
      (p_org, v_scorecard_template, 'Role competency', 'How well they can do the job.',
       'rating', 1, 4, 1, true, 10),
      (p_org, v_scorecard_template, 'Communication', 'Clarity, listening, collaboration signal.',
       'rating', 1, 4, 1, true, 20),
      (p_org, v_scorecard_template, 'Culture add', 'What they would add to the team.',
       'rating', 1, 4, 1, true, 30);
  end if;
end $$;

comment on function install_org_defaults(uuid) is
  'Installs the system reason codes, default pipeline, retention policies and'
  ' default scorecard. Call once per organization at creation.';

do $$ declare r record; begin
 for r in select id from organization loop
   perform install_org_defaults(r.id);
 end loop;
end $$;
