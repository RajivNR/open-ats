-- Live updates: open pages refresh when someone else changes what they show.
--
-- Changes announce themselves on the channel ats_live with identifiers only:
-- the organization, what kind of thing changed, and the job, candidate and
-- application it concerns. Each API process listens once and passes these on
-- to the browsers of that organization (ats.core.live), which then re-read the
-- data through the normal endpoints, so nobody sees anything their role
-- would not already show them.

create function live_announce(p_org uuid, p_kind text, p_job uuid, p_candidate uuid,
                              p_application uuid) returns void
language sql as $$
  select pg_notify('ats_live', json_build_object(
    'org', p_org, 'kind', p_kind, 'job', p_job, 'candidate', p_candidate,
    'application', p_application)::text);
$$;

create function live_application() returns trigger
language plpgsql as $$
begin
  perform live_announce(new.org_id, 'application', new.job_id, new.candidate_id, new.id);
  return null;
end $$;
create trigger live_application after insert or update of status, current_stage_id on application
  for each row execute function live_application();

create function live_note() returns trigger
language plpgsql as $$
begin
  perform live_announce(new.org_id, 'note', new.job_id, new.candidate_id, new.application_id);
  return null;
end $$;
create trigger live_note after insert on note for each row execute function live_note();

create function live_interview() returns trigger
language plpgsql as $$
declare a application;
begin
  select * into a from application where id = new.application_id;
  perform live_announce(new.org_id, 'interview', a.job_id, a.candidate_id, new.application_id);
  return null;
end $$;
create trigger live_interview after insert or update of status, scheduled_start, video_url
  on interview for each row execute function live_interview();

create function live_scorecard() returns trigger
language plpgsql as $$
declare a application;
begin
  select * into a from application where id = new.application_id;
  perform live_announce(new.org_id, 'feedback', a.job_id, a.candidate_id, a.id);
  return null;
end $$;
create trigger live_scorecard after insert or update of submitted_at on scorecard
  for each row execute function live_scorecard();
