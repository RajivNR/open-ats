-- Interviews, continued: debriefs and the decision they reach, preparing the
-- candidate and the adjustments they ask for, interviewers' load and how fast
-- feedback comes back, and whole interview days scheduled as one.

-- ---------------------------------------------------------------------------
-- Feedback stays independent
-- ---------------------------------------------------------------------------

-- Whether the caller may read the panel's feedback on an application: they can
-- see the job, and owe no scorecard of their own on it. The same rule that
-- guards feedback summaries (0057), across every stage, because reading an
-- earlier stage's verdict before writing your own anchors you just the same.
-- PL/pgSQL, so a policy calling it per row reuses its plan (0067).
create function can_read_panel_feedback(p_application uuid) returns boolean
language plpgsql stable security definer set search_path = public, pg_temp as $$
begin
  return can_read_feedback_summary(p_application, null);
end $$;
revoke all on function can_read_panel_feedback(uuid) from public;
grant execute on function can_read_panel_feedback(uuid) to ats_app;

-- ---------------------------------------------------------------------------
-- Debriefs
-- ---------------------------------------------------------------------------

create type debrief_vote_choice as enum ('strong_no', 'no', 'yes', 'strong_yes');

-- After the panel has written, each member says where they now stand on the
-- stage the candidate is at. A vote may change after discussion; the latest
-- one counts. Votes belong to a stage, so the next round starts clean.
create table debrief_vote (
  id             uuid primary key default uuid_generate_v7(),
  org_id         uuid not null references organization(id) on delete cascade,
  application_id uuid not null references application(id) on delete cascade,
  job_stage_id   uuid not null references job_stage(id) on delete cascade,
  user_id        uuid not null references app_user(id) on delete cascade,
  vote           debrief_vote_choice not null,
  note           text check (note is null or length(note) <= 2000),
  voted_at       timestamptz not null default now(),
  unique (application_id, job_stage_id, user_id)
);
alter table debrief_vote enable row level security;
alter table debrief_vote force row level security;
create policy tenant_isolation on debrief_vote
  using (org_id = current_org_id()) with check (org_id = current_org_id());
-- Read by whoever may read the panel's feedback; cast only for oneself, and
-- only once one's own feedback is in.
create policy debrief_vote_read on debrief_vote as restrictive for select
  using (can_read_panel_feedback(application_id));
create policy debrief_vote_write on debrief_vote as restrictive for insert
  with check (user_id = current_user_id() and can_read_panel_feedback(application_id));
create policy debrief_vote_change on debrief_vote as restrictive for update
  using (user_id = current_user_id()) with check (user_id = current_user_id());
create policy debrief_vote_delete on debrief_vote as restrictive for delete
  using (user_id = current_user_id());
grant select, insert, update, delete on debrief_vote to ats_app;
create trigger product_audit after insert or update or delete on debrief_vote
  for each row execute function audit_product_change();

-- What the debrief decided, and the pipeline move that carried it out.
create table debrief_decision (
  id             uuid primary key default uuid_generate_v7(),
  org_id         uuid not null references organization(id) on delete cascade,
  application_id uuid not null references application(id) on delete cascade,
  job_stage_id   uuid references job_stage(id) on delete set null,
  outcome        text not null check (outcome in ('advance', 'reject', 'hold')),
  note           text check (note is null or length(note) <= 2000),
  -- The votes as they stood, so the record does not change if one does later.
  tally          jsonb not null default '{}' check (jsonb_typeof(tally) = 'object'),
  decision_id    uuid references decision(id) on delete set null,
  decided_by     uuid references app_user(id) on delete set null,
  decided_at     timestamptz not null default now()
);
create index on debrief_decision (application_id, decided_at desc);
alter table debrief_decision enable row level security;
alter table debrief_decision force row level security;
create policy tenant_isolation on debrief_decision
  using (org_id = current_org_id()) with check (org_id = current_org_id());
create policy debrief_decision_read on debrief_decision as restrictive for select
  using (can_read_panel_feedback(application_id));
create policy debrief_decision_write on debrief_decision as restrictive for insert
  with check (exists (select 1 from application a
                       where a.id = application_id and can_manage_job(a.job_id)));
grant select, insert on debrief_decision to ats_app;
create trigger product_audit after insert on debrief_decision
  for each row execute function audit_product_change();

-- ---------------------------------------------------------------------------
-- Preparing the candidate
-- ---------------------------------------------------------------------------

-- What the candidate should know beforehand: the agenda, what to bring, what
-- to prepare. Shown in their portal and their invitation.
alter table interview add column prep_notes text
  check (prep_notes is null or length(prep_notes) <= 4000);

-- How a member is introduced to candidates they will meet.
alter table app_user add column job_title text
  check (job_title is null or length(btrim(job_title)) between 1 and 120);

-- Each person sets their own; nobody else's.
create function set_my_job_title(p_title text) returns void
language sql security definer set search_path = public, pg_temp as $$
  update app_user set job_title = nullif(btrim(coalesce(p_title, '')), '')
   where id = current_user_id()
$$;
revoke all on function set_my_job_title(text) from public;
grant execute on function set_my_job_title(text) to ats_app;

-- Something a candidate asks for so they can do their best: step-free access,
-- extra time, captions. The team acknowledges each before the interview.
create table interview_adjustment (
  id              uuid primary key default uuid_generate_v7(),
  org_id          uuid not null references organization(id) on delete cascade,
  interview_id    uuid not null references interview(id) on delete cascade,
  kinds           text[] not null check (
    cardinality(kinds) between 1 and 8
    and kinds <@ array['step_free_access', 'extra_time', 'captions', 'sign_language',
                       'quiet_room', 'breaks', 'screen_reader', 'other']),
  note            text check (note is null or length(note) <= 2000),
  requested_at    timestamptz not null default now(),
  acknowledged_by uuid references app_user(id) on delete set null,
  acknowledged_at timestamptz,
  response_note   text check (response_note is null or length(response_note) <= 2000),
  constraint interview_adjustment_note check (
    not ('other' = any(kinds)) or nullif(btrim(note), '') is not null),
  constraint interview_adjustment_acknowledged check (
    (acknowledged_at is null) = (acknowledged_by is null))
);
create index on interview_adjustment (interview_id);
create index on interview_adjustment (org_id) where acknowledged_at is null;
alter table interview_adjustment enable row level security;
alter table interview_adjustment force row level security;
create policy tenant_isolation on interview_adjustment
  using (org_id = current_org_id()) with check (org_id = current_org_id());
-- Seen by whoever can see the interview's job; answered by whoever runs it.
create policy interview_adjustment_read on interview_adjustment as restrictive for select
  using (exists (select 1 from interview i join application a on a.id = i.application_id
                  where i.id = interview_id and can_view_job(a.job_id)));
create policy interview_adjustment_answer on interview_adjustment as restrictive for update
  using (exists (select 1 from interview i join application a on a.id = i.application_id
                  where i.id = interview_id and can_manage_job(a.job_id)))
  with check (true);
grant select, update on interview_adjustment to ats_app;
create trigger product_audit after insert or update on interview_adjustment
  for each row execute function audit_product_change();

-- A candidate asks from their portal. The session must be theirs and the
-- interview one of their own, still ahead. Whoever booked it and the job's
-- recruiters are told, so it is answered before the day.
create function portal_request_adjustment(
  p_session_hash text, p_interview uuid, p_kinds text[], p_note text, p_base text
) returns uuid
language plpgsql security definer set search_path = public, pg_temp as $$
declare
  s     record;
  v_row record;
  v_id  uuid;
  v_who text;
begin
  select * into s from portal_session_for(p_session_hash);
  select i.id, i.org_id, i.title, i.created_by, i.scheduled_start, a.job_id, j.title as job_title,
         canonical_candidate(a.candidate_id) as candidate_id
    into v_row
    from interview i join application a on a.id = i.application_id join job j on j.id = a.job_id
   where i.id = p_interview
     and a.candidate_id = any(s.candidates)
     and i.status in ('scheduled', 'rescheduled')
     and i.scheduled_start > now();
  if v_row.id is null then
    raise exception 'No such interview' using errcode = 'no_data_found';
  end if;
  perform set_config('ats.org_id', v_row.org_id::text, true);
  insert into interview_adjustment (org_id, interview_id, kinds, note)
  values (v_row.org_id, v_row.id, p_kinds, nullif(btrim(coalesce(p_note, '')), ''))
  returning id into v_id;
  select nullif(btrim(concat_ws(' ', coalesce(c.preferred_name, c.first_name), c.last_name)), '')
    into v_who from candidate c where c.id = v_row.candidate_id;
  insert into system_email (org_id, purpose, to_address, subject, body_text, send_before)
  select v_row.org_id, 'interview_adjustment', u.email,
         left('Adjustment asked for: ' || coalesce(v_who, 'a candidate') || ', ' || v_row.title, 300),
         coalesce(v_who, 'A candidate') || ' asked for an adjustment for their interview "'
           || v_row.title || '" (' || v_row.job_title || '): '
           || array_to_string(p_kinds, ', ')
           || coalesce(E'\n\n"' || nullif(btrim(coalesce(p_note, '')), '') || '"', '')
           || E'\n\nPlease acknowledge it before the interview: '
           || p_base || '/candidates/' || v_row.candidate_id || '?tab=interviews',
         now() + interval '2 days'
    from app_user u
    join membership m on m.user_id = u.id and m.org_id = v_row.org_id and m.is_active
   where u.is_active and not u.is_service and u.email_notifications and p_base <> ''
     and u.id in (select v_row.created_by
                  union select t.user_id from job_team_member t
                         where t.job_id = v_row.job_id and t.role in ('recruiter', 'coordinator'));
  return v_id;
end $$;
revoke all on function portal_request_adjustment(text, uuid, text[], text, text) from public;
grant execute on function portal_request_adjustment(text, uuid, text[], text, text) to ats_app;

-- ---------------------------------------------------------------------------
-- Interview days
-- ---------------------------------------------------------------------------

-- Several sessions back to back, each its own interview with its own panel.
-- Interviewers are invited to their own session; the candidate gets one
-- itinerary for the day.
create table interview_loop (
  id             uuid primary key default uuid_generate_v7(),
  org_id         uuid not null references organization(id) on delete cascade,
  application_id uuid not null references application(id) on delete cascade,
  title          text not null check (length(btrim(title)) between 1 and 200),
  break_minutes  integer not null default 0 check (break_minutes between 0 and 120),
  created_by     uuid references app_user(id) on delete set null,
  created_at     timestamptz not null default now()
);
create index on interview_loop (application_id);
alter table interview_loop enable row level security;
alter table interview_loop force row level security;
create policy tenant_isolation on interview_loop
  using (org_id = current_org_id()) with check (org_id = current_org_id());
create policy interview_loop_read on interview_loop as restrictive for select
  using (exists (select 1 from application a
                  where a.id = application_id and can_view_job(a.job_id)));
create policy interview_loop_write on interview_loop as restrictive for insert
  with check (exists (select 1 from application a
                       where a.id = application_id and can_manage_job(a.job_id)));
grant select, insert on interview_loop to ats_app;
create trigger product_audit after insert on interview_loop
  for each row execute function audit_product_change();

alter table interview add column loop_id uuid references interview_loop(id) on delete set null;
alter table interview add column loop_position integer
  check (loop_position is null or loop_position between 1 and 12);
create index on interview (loop_id) where loop_id is not null;

-- ---------------------------------------------------------------------------
-- Late feedback goes to the recruiter
-- ---------------------------------------------------------------------------

-- An interviewer is reminded themselves soon after the interview (0072). If
-- feedback is still missing past the organization's own limit (0092's
-- feedback_days), the job's recruiters and whoever booked the interview are
-- told, once per interviewer and interview.
create table feedback_escalation (
  interview_id uuid not null references interview(id) on delete cascade,
  user_id      uuid not null references app_user(id) on delete cascade,
  org_id       uuid not null references organization(id) on delete cascade,
  escalated_at timestamptz not null default now(),
  primary key (interview_id, user_id)
);
alter table feedback_escalation enable row level security;
alter table feedback_escalation force row level security;
create policy tenant_isolation on feedback_escalation
  using (org_id = current_org_id()) with check (org_id = current_org_id());
grant select on feedback_escalation to ats_app;

create function escalate_late_feedback(p_base text, p_limit integer) returns integer
language plpgsql security definer set search_path = public, pg_temp as $$
declare
  r record;
  n integer := 0;
begin
  if coalesce(p_base, '') = '' then return 0; end if;
  for r in
    select i.id as interview_id, i.org_id, i.title, i.created_by, a.job_id, j.title as job_title,
           canonical_candidate(a.candidate_id) as candidate_id, p.user_id,
           u.full_name as interviewer,
           coalesce(i.scheduled_end, i.scheduled_start + interval '1 hour') as ended,
           nullif(btrim(concat_ws(' ', coalesce(c.preferred_name, c.first_name), c.last_name)), '')
             as candidate_name
      from interview i
      join interview_participant p on p.interview_id = i.id and p.role = 'interviewer'
      join app_user u on u.id = p.user_id
      join application a on a.id = i.application_id
      join job j on j.id = a.job_id
      join candidate c on c.id = canonical_candidate(a.candidate_id)
      cross join lateral job_health_setting(i.org_id) hs
     where i.status in ('scheduled', 'rescheduled', 'completed')
       and a.status in ('active', 'on_hold')
       and coalesce(i.scheduled_end, i.scheduled_start + interval '1 hour')
           < now() - make_interval(days => hs.feedback_days)
       -- Not interviews from long ago, from before this existed.
       and coalesce(i.scheduled_end, i.scheduled_start) > now() - interval '30 days'
       and not exists (select 1 from scorecard s where s.interview_id = i.id
                        and s.submitted_by = p.user_id and s.submitted_at is not null)
       and not exists (select 1 from feedback_escalation f
                        where f.interview_id = i.id and f.user_id = p.user_id)
     limit p_limit
  loop
    insert into feedback_escalation (interview_id, user_id, org_id)
    values (r.interview_id, r.user_id, r.org_id);
    insert into system_email (org_id, purpose, to_address, subject, body_text, send_before)
    select r.org_id, 'feedback_escalation', u.email,
           left('Feedback late: ' || coalesce(r.interviewer, 'an interviewer') || ' on '
                || coalesce(r.candidate_name, 'a candidate'), 300),
           coalesce(r.interviewer, 'An interviewer') || ' has not sent feedback for "'
             || r.title || '" with ' || coalesce(r.candidate_name, 'a candidate') || ' ('
             || r.job_title || '), which ended ' || to_char(r.ended, 'DD Mon') || '.'
             || E'\n\nA nudge from you may help, or the debrief can go ahead without it: '
             || p_base || '/candidates/' || r.candidate_id || '?tab=interviews'
             || E'\n\nYou get these emails because notifications are on for your account.',
           now() + interval '2 days'
      from app_user u
      join membership m on m.user_id = u.id and m.org_id = r.org_id and m.is_active
     where u.is_active and not u.is_service and u.email_notifications
       and u.id <> r.user_id
       and u.id in (select r.created_by
                    union select t.user_id from job_team_member t
                           where t.job_id = r.job_id and t.role = 'recruiter');
    n := n + 1;
  end loop;
  return n;
end $$;
revoke all on function escalate_late_feedback(text, integer) from public;
grant execute on function escalate_late_feedback(text, integer) to ats_app;

-- ---------------------------------------------------------------------------
-- What the candidate sees in their portal
-- ---------------------------------------------------------------------------

-- Each interview gains who they will meet, the prep notes, the adjustments
-- they asked for and how they were answered, and the interview day it is part
-- of. Built on the overview as it stood (0091).
alter function portal_overview(text) rename to portal_overview_before_prep;
create function portal_overview(p_session_hash text) returns jsonb
language plpgsql security definer set search_path = public, pg_temp as $$
declare
  v_base jsonb;
begin
  v_base := portal_overview_before_prep(p_session_hash);
  if v_base is null or v_base->'interviews' is null then
    return v_base;
  end if;
  return v_base || jsonb_build_object('interviews', coalesce((
    select jsonb_agg(item.value || jsonb_build_object(
             'prep_notes', i.prep_notes,
             'panel', coalesce((
               select jsonb_agg(jsonb_build_object('name', u.full_name, 'job_title', u.job_title)
                                order by u.full_name)
                 from interview_participant p join app_user u on u.id = p.user_id
                where p.interview_id = i.id and p.role in ('interviewer', 'organizer')), '[]'),
             'adjustments', coalesce((
               select jsonb_agg(jsonb_build_object(
                        'id', x.id, 'kinds', to_jsonb(x.kinds), 'note', x.note,
                        'requested_at', x.requested_at, 'acknowledged_at', x.acknowledged_at,
                        'response_note', x.response_note) order by x.requested_at)
                 from interview_adjustment x where x.interview_id = i.id), '[]'),
             'loop', (select jsonb_build_object('id', l.id, 'title', l.title,
                                                'position', i.loop_position)
                        from interview_loop l where l.id = i.loop_id))
           order by item.ordinality)
      from jsonb_array_elements(v_base->'interviews') with ordinality item
      join interview i on i.id = (item.value->>'interview_id')::uuid), '[]'::jsonb));
end $$;
revoke all on function portal_overview(text) from public;
grant execute on function portal_overview(text) to ats_app;
