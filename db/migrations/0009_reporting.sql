-- 0009_reporting.sql
-- The reports that incumbents make you export a spreadsheet to get.
--
-- Every view here is plain SQL over the append-only tables. Nothing is
-- denormalised into a reporting schema and nothing needs a nightly job,
-- because the decision log already holds the facts in the right shape.
--
-- security_invoker makes these views obey the row-level policies of the caller
-- rather than of the view owner. Without it a view is a hole in tenancy.

-- How long each application spent in each stage, closed periods and the
-- currently open one alike.
create view v_stage_duration with (security_invoker = true) as
select
  e.org_id,
  e.application_id,
  a.job_id,
  s.id            as job_stage_id,
  s.name          as stage_name,
  s.kind          as stage_kind,
  s.position      as stage_position,
  e.entered_at,
  e.exited_at,
  coalesce(e.exited_at, now()) - e.entered_at as duration,
  extract(epoch from (coalesce(e.exited_at, now()) - e.entered_at)) / 86400.0
                  as days_in_stage,
  e.exited_at is null as is_current
from application_stage_entry e
join application a on a.id = e.application_id
join job_stage   s on s.id = e.job_stage_id;

-- The board, and the answer to "who has been sitting untouched".
create view v_pipeline_current with (security_invoker = true) as
select
  a.org_id,
  a.job_id,
  j.reference     as job_reference,
  j.title         as job_title,
  s.id            as job_stage_id,
  s.name          as stage_name,
  s.position      as stage_position,
  count(*)                                    as applications,
  avg(extract(epoch from (now() - e.entered_at)) / 86400.0) as avg_days_in_stage,
  max(extract(epoch from (now() - e.entered_at)) / 86400.0) as oldest_days_in_stage
from application a
join job j on j.id = a.job_id
join application_stage_entry e
  on e.application_id = a.id and e.exited_at is null
join job_stage s on s.id = e.job_stage_id
where a.status = 'active'
group by a.org_id, a.job_id, j.reference, j.title, s.id, s.name, s.position;

-- Time to hire per requisition, from application to the hire decision.
create view v_time_to_hire with (security_invoker = true) as
select
  a.org_id,
  a.job_id,
  j.reference as job_reference,
  j.title     as job_title,
  count(*)    as hires,
  avg(extract(epoch from (d.occurred_at - a.applied_at)) / 86400.0)  as avg_days,
  percentile_cont(0.5) within group (
    order by extract(epoch from (d.occurred_at - a.applied_at)) / 86400.0
  ) as median_days
from decision d
join application a on a.id = d.application_id
join job j on j.id = a.job_id
where d.decision_type = 'hire'
group by a.org_id, a.job_id, j.reference, j.title;

-- Why people were rejected, by stage. One query, no note-reading.
create view v_rejection_reason with (security_invoker = true) as
select
  d.org_id,
  a.job_id,
  r.code        as reason_code,
  r.label       as reason_label,
  s.name        as rejected_at_stage,
  d.is_automated,
  count(*)      as rejections,
  min(d.occurred_at) as first_seen,
  max(d.occurred_at) as last_seen
from decision d
join application a on a.id = d.application_id
join reason_code r on r.id = d.reason_code_id
left join job_stage s on s.id = d.from_stage_id
where d.decision_type in ('reject', 'withdraw')
group by d.org_id, a.job_id, r.code, r.label, s.name, d.is_automated;

-- Which sources produce hires rather than merely volume.
create view v_source_effectiveness with (security_invoker = true) as
select
  a.org_id,
  cs.id   as source_id,
  cs.name as source_name,
  cs.kind as source_kind,
  count(*)                                                  as applications,
  count(*) filter (where a.status = 'hired')                as hires,
  count(*) filter (where a.status = 'rejected')             as rejections,
  round(
    100.0 * count(*) filter (where a.status = 'hired')
    / nullif(count(*), 0), 2)                               as hire_rate_pct
from application a
join candidate_source cs on cs.id = a.source_id
group by a.org_id, cs.id, cs.name, cs.kind;

-- Interviewer calibration: whose ratings run hot or cold against the mean for
-- the same attribute. Structured scorecards are what make this possible.
create view v_interviewer_calibration with (security_invoker = true) as
select
  sc.org_id,
  sc.submitted_by            as interviewer_id,
  att.id                     as attribute_id,
  att.name                   as attribute_name,
  count(*)                   as ratings,
  avg(sr.rating::numeric)    as avg_rating,
  avg(avg(sr.rating::numeric)) over (partition by sc.org_id, att.id)
                             as peer_avg_rating
from scorecard_response sr
join scorecard sc  on sc.id = sr.scorecard_id
join scorecard_attribute att on att.id = sr.attribute_id
where sr.rating is not null
  and sc.submitted_at is not null
group by sc.org_id, sc.submitted_by, att.id, att.name;

-- ---------------------------------------------------------------------------
-- Compliance reporting
-- ---------------------------------------------------------------------------

-- The EU AI Act decision register, generated rather than maintained. One row
-- per automated decision, with the model that drove it, whether a human
-- reviewed it, and whether that human overrode it.
create view v_ai_decision_register with (security_invoker = true) as
select
  d.org_id,
  d.id             as decision_id,
  d.occurred_at,
  d.application_id,
  a.job_id,
  d.decision_type,
  rc.code          as reason_code,
  m.key            as model_key,
  m.version        as model_version,
  m.purpose        as model_purpose,
  m.risk_tier,
  mr.id            as model_run_id,
  mr.score,
  (select count(*) from score_component c where c.model_run_id = mr.id)
                   as explanation_factors,
  hr.id is not null as human_reviewed,
  hr.action        as review_action,
  hr.reviewer_id,
  hr.reviewed_at
from decision d
join application a on a.id = d.application_id
join model_run mr on mr.id = d.model_run_id
join ai_model m    on m.id = mr.ai_model_id
left join reason_code rc  on rc.id = d.reason_code_id
left join human_review hr on hr.id = d.human_review_id
where d.is_automated;

-- Data subject requests against their statutory clock.
create view v_dsr_sla with (security_invoker = true) as
select
  org_id,
  id as dsr_id,
  kind,
  status,
  subject_email,
  received_at,
  due_at,
  completed_at,
  extract(epoch from (due_at - now())) / 86400.0 as days_remaining,
  status not in ('completed', 'refused', 'withdrawn') and now() > due_at as is_overdue
from dsr_request;

-- Records due for erasure under the org's own retention policy. The scheduled
-- job reads this; nothing is deleted without a policy row authorising it.
create view v_retention_due with (security_invoker = true) as
select
  a.org_id,
  a.candidate_id,
  a.id            as application_id,
  a.status,
  rp.subject      as policy_subject,
  rp.retain_days,
  rp.method,
  coalesce(a.closed_at, a.last_activity_at) as clock_started_at,
  coalesce(a.closed_at, a.last_activity_at)
    + make_interval(days => rp.retain_days)  as erase_after
from application a
join retention_policy rp
  on rp.org_id = a.org_id
 and rp.is_active
 and rp.subject = case a.status
                    when 'hired'     then 'hired'
                    when 'rejected'  then 'rejected'
                    when 'withdrawn' then 'withdrawn'
                    else case when a.is_prospect then 'prospect'
                              else 'active_applicant' end
                  end::retention_subject
join candidate c on c.id = a.candidate_id
where c.redacted_at is null
  and coalesce(a.closed_at, a.last_activity_at)
      + make_interval(days => rp.retain_days) <= now()
  -- Consent to stay in the talent pool overrides the default clock.
  and not has_consent(a.candidate_id, 'talent_pool');

grant select on
  v_stage_duration, v_pipeline_current, v_time_to_hire, v_rejection_reason,
  v_source_effectiveness, v_interviewer_calibration, v_ai_decision_register,
  v_dsr_sla, v_retention_due
to ats_app;
