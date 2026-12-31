-- 0133_url_checks_and_indexes.sql
-- Readiness review fixes.
--
-- 1. Every URL a page renders as a link must be http(s). A candidate's links
--    can come from an AI reading their CV, and text in a CV can ask the model
--    for a "javascript:" link; rendered as href, one click would run it in a
--    recruiter's session. The parser now drops such links; these checks are
--    the backstop for every other way in.
-- 2. Indexes on the candidate, application, job and interview references that
--    had none, so erasing a candidate or deleting a job does not scan whole
--    tables through each cascade.

-- Older rows written as "linkedin.com/in/ada" get the scheme browsers need
-- (skipping any that would then duplicate a row the candidate already has);
-- anything with another scheme, javascript: included, is removed.
delete from candidate_link l
 where l.url !~* '^[a-z][a-z0-9+.-]*:'
   and exists (select 1 from candidate_link o
                where o.candidate_id = l.candidate_id and o.url = 'https://' || l.url);
update candidate_link set url = 'https://' || url where url !~* '^[a-z][a-z0-9+.-]*:';
delete from candidate_link where url !~* '^https?://';
alter table candidate_link add constraint candidate_link_url_http
  check (url ~* '^https?://' and length(url) <= 2000);

update interview set video_url = null where video_url !~* '^https?://';
update interview set zoom_join_url = null where zoom_join_url !~* '^https?://';
alter table interview
  add constraint interview_video_url_http check (video_url is null or video_url ~* '^https?://'),
  add constraint interview_zoom_join_url_http
    check (zoom_join_url is null or zoom_join_url ~* '^https?://');

update job_posting set apply_url = null where apply_url !~* '^https?://';
alter table job_posting add constraint job_posting_apply_url_http
  check (apply_url is null or apply_url ~* '^https?://');

update app_user set avatar_url = null where avatar_url !~* '^https?://';
alter table app_user add constraint app_user_avatar_url_http
  check (avatar_url is null or avatar_url ~* '^https?://');

create index on application_attribution (job_id);
create index on automation_rule (job_id);
create index on automation_run (application_id);
create index on automation_run (interview_id);
create index on candidate_reveal (candidate_id);
create index on candidate_status_update (application_id);
create index on careers_metric (job_id);
create index on conversation (application_id);
create index on document_request (application_id);
create index on dsr_request (candidate_id);
create index on experience_survey_response (job_id);
create index on follow_up_task (application_id);
create index on follow_up_task (interview_id);
create index on job_alert (candidate_id);
create index on job_alert_sent (job_id);
create index on model_run (candidate_id);
create index on outreach_enrollment (job_id);
create index on outreach_stop_token (candidate_id);
create index on requisition_approval (job_id);
create index on text_message (application_id);
create index on tracking_link (job_id);
