-- 0010_defaults.sql
-- What a new organization starts with.
--
-- Written as a function rather than as a seed script, because these are not
-- demo data. A reason-code vocabulary that ships empty gets filled with free
-- text, and the reporting promise dies on day one.

create or replace function install_org_defaults(p_org uuid) returns void
language plpgsql as $$
declare
  v_template uuid;
begin
  -- Rejection reasons. Deliberately short: a taxonomy nobody can hold in mind
  -- gets used at random, and a random taxonomy reports as noise. The split
  -- between capability, logistics and process is what later answers whether a
  -- funnel is losing people for reasons the company controls.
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

  -- Default pipeline. Deliberately six stages: the research names click cost as
  -- the loudest complaint, and every extra stage is a mandatory click on every
  -- candidate forever.
  insert into pipeline_template (org_id, name, description, is_default)
  values (p_org, 'Standard', 'Six-stage default pipeline.', true)
  on conflict (org_id, name) do nothing
  returning id into v_template;

  if v_template is null then
    select id into v_template from pipeline_template
     where org_id = p_org and name = 'Standard';
  end if;

  -- Guarded by an existence check rather than ON CONFLICT: the position
  -- constraint is deferrable so that stages can be reordered in one
  -- transaction, and Postgres will not accept a deferrable constraint as a
  -- conflict arbiter.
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

  -- Retention. Values are a starting point, not legal advice: every one of them
  -- is a decision the organization has to make and record a basis for. They are
  -- present because a system that ships with no retention policy retains
  -- everything forever, which is the one option that is definitely wrong.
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
end $$;

comment on function install_org_defaults(uuid) is
  'Installs the system reason codes, default pipeline and retention policies. Call once per organization at creation.';
