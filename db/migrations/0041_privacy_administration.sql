-- 0041_privacy_administration.sql
-- Consent withdrawal, data subject requests and retention, carried out rather
-- than merely recorded. Migration 0007 created the tables; nothing acted on them.
--
-- Erasure means anonymization. The decision log, the AI register and the
-- consent history are evidence that must survive the person they describe:
-- proof that a rejection had a reason, that a model was overseen, that consent
-- existed, and that the erasure itself happened. So the person's identity and
-- every free-text field that could carry it are removed, and the structure of
-- what happened is kept.

-- ---------------------------------------------------------------------------
-- Redacting append-only records
-- ---------------------------------------------------------------------------

-- Append-only tables refuse every change. The one exception is an erasure run
-- by the functions below: they execute as the schema owner rather than as
-- ats_app, which is what the current_user test establishes, and even then
-- only named free-text columns may change, and only to nothing.
create or replace function forbid_mutation() returns trigger
language plpgsql as $$
declare
  v_allowed text[];
  v_new     jsonb;
  v_old     jsonb;
  v_col     text;
begin
  if tg_op = 'UPDATE'
     and current_setting('ats.erasure', true) = 'on'
     and current_user <> 'ats_app' then
    v_allowed := case tg_table_name
      when 'decision'        then array['note', 'correction_note']
      when 'model_run'       then array['input_snapshot', 'output', 'status_reason',
                                        'document_id', 'candidate_id', 'application_id']
      when 'score_component' then array['evidence']
      when 'consent_record'  then array['ip_address', 'user_agent', 'evidence']
      when 'human_review'    then array['rationale']
      else array[]::text[]
    end;
    v_new := to_jsonb(new);
    v_old := to_jsonb(old);
    if cardinality(v_allowed) > 0 and (v_new - v_allowed) = (v_old - v_allowed) then
      foreach v_col in array v_allowed loop
        if v_new -> v_col is distinct from v_old -> v_col
           and v_new -> v_col not in ('null'::jsonb, '"[redacted]"'::jsonb, '{}'::jsonb) then
          raise exception '% may only be redacted during erasure', tg_table_name
            using errcode = 'restrict_violation';
        end if;
      end loop;
      return new;
    end if;
  end if;

  raise exception '% is append-only; % is not permitted. Insert a correcting row instead.',
    tg_table_name, tg_op
    using errcode = 'restrict_violation';
end $$;

-- ---------------------------------------------------------------------------
-- Stored files outlive their rows until a worker removes them
-- ---------------------------------------------------------------------------

-- Storage keys are content-addressed, so the same file uploaded again after an
-- erasure lands on the same key. A file is deleted only while no document
-- refers to its key, and only after the transaction that removed the rows has
-- committed, which is why this is a queue rather than a call made from inside
-- the erasure.
create table storage_purge (
  id           uuid primary key default uuid_generate_v7(),
  org_id       uuid not null references organization(id) on delete cascade,
  storage_key  text not null,
  requested_at timestamptz not null default now(),
  purged_at    timestamptz
);
create index on storage_purge (requested_at) where purged_at is null;
alter table storage_purge enable row level security;
alter table storage_purge force row level security;
create policy tenant_isolation on storage_purge
  using (org_id = current_org_id()) with check (org_id = current_org_id());

create function pending_storage_purges(p_limit integer default 100)
returns table (id uuid, storage_key text)
language sql stable security definer set search_path = public, pg_temp as $$
 select p.id, p.storage_key from storage_purge p
  where p.purged_at is null
    and not exists (select 1 from document d where d.storage_key = p.storage_key)
  order by p.requested_at
  limit greatest(1, least(p_limit, 1000));
$$;

-- Marks every queued request for the key, since they all describe one file.
create function complete_storage_purge(p_id uuid) returns void
language sql security definer set search_path = public, pg_temp as $$
 update storage_purge set purged_at = now()
  where purged_at is null
    and storage_key = (select storage_key from storage_purge where id = p_id)
    and not exists (select 1 from document d where d.storage_key = storage_purge.storage_key);
$$;

revoke all on function pending_storage_purges(integer), complete_storage_purge(uuid) from public;
grant execute on function pending_storage_purges(integer), complete_storage_purge(uuid) to ats_app;

-- ---------------------------------------------------------------------------
-- Erasure
-- ---------------------------------------------------------------------------

create function erase_candidate_internal(
  p_candidate uuid, p_reason text, p_dsr uuid, p_actor uuid
) returns integer
language plpgsql security definer set search_path = public, pg_temp as $$
declare
  v_org      uuid;
  v_prev_org text := current_setting('ats.org_id', true);
  v_family   uuid[];
  v_apps     uuid[];
  v_docs     uuid[];
  v_runs     uuid[];
  v_reason   uuid;
  v_app      uuid;
begin
  select org_id into v_org from candidate where id = p_candidate;
  if not found then
    raise exception 'candidate % does not exist', p_candidate using errcode = 'no_data_found';
  end if;
  perform set_config('ats.org_id', v_org::text, true);
  perform set_config('ats.erasure', 'on', true);

  -- A merged record is one person. Erasing half of them erases nobody.
  v_family := candidate_family(p_candidate);
  perform 1 from candidate where id = any(v_family) for update;
  if not exists (select 1 from candidate where id = any(v_family) and redacted_at is null) then
    perform set_config('ats.erasure', '', true);
    perform set_config('ats.org_id', coalesce(v_prev_org, ''), true);
    return 0;
  end if;

  v_apps := array(select id from application where candidate_id = any(v_family));
  v_docs := array(select id from document
                   where candidate_id = any(v_family) or application_id = any(v_apps));
  v_runs := array(select id from model_run
                   where candidate_id = any(v_family) or application_id = any(v_apps)
                      or document_id = any(v_docs));

  -- An application still in progress is closed through the decision log, so
  -- the pipeline and its reports stay consistent with what happened.
  select id into v_reason from reason_code
   where org_id = v_org and category = 'withdrawal' and is_active
   order by (code = 'other_withdrawal') desc, position
   limit 1;
  for v_app in
    select id from application
     where id = any(v_apps) and status not in ('hired', 'rejected', 'withdrawn')
     order by id
  loop
    if v_reason is null then
      raise exception 'No active withdrawal reason exists to close application %', v_app
        using errcode = 'restrict_violation';
    end if;
    insert into decision (org_id, application_id, decision_type, reason_code_id, note, actor_kind)
    values (v_org, v_app, 'withdraw', v_reason,
            'Closed because the candidate''s personal data was erased.', 'system');
  end loop;

  -- Evidence that stays, with anything that could identify the person removed.
  update model_run set input_snapshot = null, output = null, status_reason = null
   where id = any(v_runs)
     and (input_snapshot is not null or output is not null or status_reason is not null);
  update score_component set evidence = null
   where model_run_id = any(v_runs) and evidence is not null;
  update human_review
     set rationale = case when action = 'overridden' then '[redacted]' end
   where model_run_id = any(v_runs) and rationale is not null;
  update decision
     set note = null,
         correction_note = case when supersedes_id is not null then '[redacted]' end
   where application_id = any(v_apps) and (note is not null or correction_note is not null);
  update consent_record set ip_address = null, user_agent = null, evidence = '{}'::jsonb
   where candidate_id = any(v_family)
     and (ip_address is not null or user_agent is not null or evidence <> '{}'::jsonb);

  -- Correspondence is kept as a record that messages were exchanged.
  delete from message_attachment
   where message_id in (select m.id from message m join conversation c on c.id = m.conversation_id
                         where c.candidate_id = any(v_family));
  update message m
     set from_address = '[redacted]', to_addresses = array['[redacted]'], cc_addresses = null,
         subject = null, body_text = null, body_html = null,
         status = case when m.status = 'queued' then 'failed'::delivery_status else m.status end,
         failed_reason = case when m.status = 'queued'
                              then 'Not sent: the recipient''s personal data was erased.' end
    from conversation c
   where c.id = m.conversation_id and c.candidate_id = any(v_family);
  update conversation set subject = null where candidate_id = any(v_family);

  update scorecard set summary = null where application_id = any(v_apps);
  update scorecard_response set text_value = null, note = null
   where scorecard_id in (select id from scorecard where application_id = any(v_apps));
  update interview
     set title = 'Interview', location_text = null, video_url = null,
         cancelled_reason = null, external_event_id = null
   where application_id = any(v_apps);
  update offer set equity = null where application_id = any(v_apps);
  update candidate_merge set loser_snapshot = '{}'::jsonb
   where winner_id = any(v_family) or loser_id = any(v_family);

  -- Personal data with no evidential value goes entirely.
  delete from eeo_response where application_id = any(v_apps);
  delete from note where candidate_id = any(v_family) or application_id = any(v_apps);
  delete from referral where candidate_id = any(v_family);
  delete from candidate_tag where candidate_id = any(v_family);
  delete from careers_draft where document_id = any(v_docs);
  insert into storage_purge (org_id, storage_key)
    select distinct v_org, storage_key from document where id = any(v_docs);
  delete from document where id = any(v_docs);
  delete from candidate_email where candidate_id = any(v_family);
  delete from candidate_phone where candidate_id = any(v_family);
  delete from candidate_link where candidate_id = any(v_family);
  delete from candidate_work_experience where candidate_id = any(v_family);
  delete from candidate_education where candidate_id = any(v_family);
  delete from candidate_skill where candidate_id = any(v_family);

  update candidate
     set first_name = null, last_name = null, preferred_name = null, headline = null,
         current_title = null, current_company = null, city = null, region = null,
         country_code = null, timezone = null, redacted_at = now()
   where id = any(v_family);

  insert into audit_log (org_id, actor_kind, actor_user_id, action, entity_type, entity_id, after)
  select v_org,
         case when p_actor is null then 'system'::actor_kind else 'user'::actor_kind end,
         p_actor, 'erase', 'candidate', member,
         jsonb_build_object('reason', p_reason, 'dsr_request_id', p_dsr, 'method', 'anonymize',
                            'applications', cardinality(v_apps), 'documents', cardinality(v_docs))
    from unnest(v_family) as member;

  perform set_config('ats.erasure', '', true);
  perform set_config('ats.org_id', coalesce(v_prev_org, ''), true);
  return cardinality(v_family);
end $$;
revoke all on function erase_candidate_internal(uuid, text, uuid, uuid) from public;

-- ---------------------------------------------------------------------------
-- Data subject requests
-- ---------------------------------------------------------------------------

-- Article 12(3): one month, extendable by two further months where necessary.
alter table dsr_request
  add constraint dsr_due_limit check (due_at <= received_at + interval '3 months'),
  add constraint dsr_due_after_receipt check (due_at >= received_at);

create function guard_dsr_request() returns trigger
language plpgsql as $$
begin
  if (new.subject_email, new.kind, new.received_at) is distinct from
     (old.subject_email, old.kind, old.received_at) then
    raise exception 'A data request''s subject, kind and receipt date are fixed'
      using errcode = 'restrict_violation';
  end if;
  if old.status in ('completed', 'refused', 'withdrawn')
     and (new.status, new.candidate_id, new.due_at, new.completed_at, new.method,
          new.refusal_reason)
         is distinct from
         (old.status, old.candidate_id, old.due_at, old.completed_at, old.method,
          old.refusal_reason) then
    raise exception 'This data request is closed' using errcode = 'restrict_violation';
  end if;
  if new.status = 'completed' and old.status <> 'completed' and new.kind = 'erasure'
     and new.method is null then
    raise exception 'An erasure request is completed by carrying out the erasure'
      using errcode = 'restrict_violation';
  end if;
  if new.status is distinct from old.status and current_user_id() is not null then
    new.handled_by := current_user_id();
  end if;
  return new;
end $$;

create trigger dsr_request_guard before update on dsr_request
  for each row execute function guard_dsr_request();

create function erase_candidate_for_request(p_request uuid) returns integer
language plpgsql security definer set search_path = public, pg_temp as $$
declare
  r dsr_request;
  n integer;
begin
  if not is_org_admin() then
    raise exception 'Only an owner or administrator can erase personal data'
      using errcode = 'insufficient_privilege';
  end if;
  select * into r from dsr_request where id = p_request and org_id = current_org_id() for update;
  if not found then
    raise exception 'dsr_request % does not exist', p_request using errcode = 'no_data_found';
  end if;
  if r.kind <> 'erasure' then
    raise exception 'dsr_request % is not an erasure request', p_request
      using errcode = 'restrict_violation';
  end if;
  if r.status in ('completed', 'refused', 'withdrawn') then
    raise exception 'This data request is closed' using errcode = 'restrict_violation';
  end if;
  if r.candidate_id is null then
    raise exception 'dsr_request % is not linked to a candidate', p_request
      using errcode = 'restrict_violation';
  end if;

  n := erase_candidate_internal(r.candidate_id, 'data_subject_request', r.id, current_user_id());
  update dsr_request
     set status = 'completed', completed_at = now(), method = 'anonymize',
         handled_by = current_user_id()
   where id = p_request;
  return n;
end $$;
revoke all on function erase_candidate_for_request(uuid) from public;
grant execute on function erase_candidate_for_request(uuid) to ats_app;

-- ---------------------------------------------------------------------------
-- Retention
-- ---------------------------------------------------------------------------

-- Opt-in per organization. Enabling enforcement erases everything already past
-- its period, so an administrator turns it on after reading the due list.
alter table organization add column retention_auto_erase boolean not null default false;

-- Erasure removes a person rather than one application, so a person is due
-- only when every application in their merge family is past its period.
-- Someone who never applied is a prospect, timed from their last update.
create function retention_due(p_org uuid)
returns table (candidate_id uuid, candidate_name text, subjects text[], erase_after timestamptz)
language sql stable security definer set search_path = public, pg_temp as $$
 with people as (
   select c.id, c.org_id, c.first_name, c.last_name, c.updated_at,
          array[c.id] || array(select m.loser_id from candidate_merge m
                                where m.winner_id = c.id and m.org_id = c.org_id) as family
     from candidate c
    where c.org_id = p_org
      and c.redacted_at is null
      and not exists (select 1 from candidate_merge m where m.loser_id = c.id and m.org_id = c.org_id)
 ), clocks as (
   select p.id,
          (case a.status
             when 'hired' then 'hired'
             when 'rejected' then 'rejected'
             when 'withdrawn' then 'withdrawn'
             else case when a.is_prospect then 'prospect' else 'active_applicant' end
           end)::retention_subject as subject,
          coalesce(a.closed_at, a.last_activity_at) as started
     from people p
     join application a on a.candidate_id = any(p.family)
 ), due as (
   select p.id,
          coalesce(array_agg(distinct k.subject::text) filter (where k.id is not null),
                   array['prospect']) as subjects,
          case when count(k.id) = 0 then
                 p.updated_at + make_interval(days => max(pp.retain_days))
               when bool_and(rp.id is not null) then
                 max(k.started + make_interval(days => rp.retain_days))
          end as erase_after
     from people p
     left join clocks k on k.id = p.id
     left join retention_policy rp
            on rp.org_id = p.org_id and rp.is_active and rp.subject = k.subject
     left join retention_policy pp
            on pp.org_id = p.org_id and pp.is_active and pp.subject = 'prospect'
    group by p.id, p.updated_at
 )
 select p.id,
        nullif(trim(concat_ws(' ', p.first_name, p.last_name)), ''),
        d.subjects,
        d.erase_after
   from due d
   join people p on p.id = d.id
  where d.erase_after is not null
    and d.erase_after <= now()
    -- Consent to stay in the talent pool overrides the clock while it stands.
    and coalesce((select cr.granted from consent_record cr
                   where cr.candidate_id = any(p.family) and cr.purpose = 'talent_pool'
                   order by cr.occurred_at desc, cr.id desc limit 1), false) = false
  order by d.erase_after, p.id;
$$;
revoke all on function retention_due(uuid) from public;

create function retention_due_candidates()
returns table (candidate_id uuid, candidate_name text, subjects text[], erase_after timestamptz)
language plpgsql stable security definer set search_path = public, pg_temp as $$
begin
  if not is_org_admin() then
    raise exception 'Only an owner or administrator can review retention'
      using errcode = 'insufficient_privilege';
  end if;
  return query select * from retention_due(current_org_id());
end $$;

create function retention_erase_due(p_limit integer default 100) returns integer
language plpgsql security definer set search_path = public, pg_temp as $$
declare
  v_candidate uuid;
  n integer := 0;
begin
  if not is_org_admin() then
    raise exception 'Only an owner or administrator can erase personal data'
      using errcode = 'insufficient_privilege';
  end if;
  for v_candidate in
    select d.candidate_id from retention_due(current_org_id()) d
     limit greatest(1, least(p_limit, 1000))
  loop
    n := n + erase_candidate_internal(v_candidate, 'retention', null, current_user_id());
  end loop;
  return n;
end $$;

-- The worker's entry point. Only organizations that enabled enforcement.
create function retention_sweep(p_limit integer default 500)
returns table (org_id uuid, erased integer)
language plpgsql security definer set search_path = public, pg_temp as $$
declare
  v_org uuid;
  v_candidate uuid;
  n integer;
begin
  for v_org in select o.id from organization o where o.retention_auto_erase order by o.id loop
    n := 0;
    for v_candidate in
      select d.candidate_id from retention_due(v_org) d
       limit greatest(1, least(p_limit, 5000))
    loop
      n := n + erase_candidate_internal(v_candidate, 'retention', null, null);
    end loop;
    org_id := v_org;
    erased := n;
    return next;
  end loop;
end $$;

revoke all on function retention_due_candidates(), retention_erase_due(integer),
  retention_sweep(integer) from public;
grant execute on function retention_due_candidates(), retention_erase_due(integer),
  retention_sweep(integer) to ats_app;

-- Erasure-only policies. Hard deletion would have to delete the decision log,
-- which the database refuses, so a policy cannot promise it.
update retention_policy set method = 'anonymize' where method <> 'anonymize';
alter table retention_policy
  add constraint retention_policy_anonymizes check (method = 'anonymize');

-- ---------------------------------------------------------------------------
-- Consent is as private as the candidate
-- ---------------------------------------------------------------------------

-- Until now any member could read and add consent records for anyone. The
-- careers site records consent through a security definer function, which
-- these policies do not affect.
create policy consent_read on consent_record as restrictive for select
  using (can_access_candidate(candidate_id));
create policy consent_insert on consent_record as restrictive for insert
  with check (can_access_candidate(candidate_id, true));

-- ---------------------------------------------------------------------------
-- Access and portability
-- ---------------------------------------------------------------------------

-- Everything held about one person, for Articles 15 and 20. Security definer
-- because the answer must not depend on who asks: row-level security would hide
-- another recruiter's private notes and, without the EEO grant, the person's
-- own equality answers, and a data subject is owed both.
create function candidate_export(p_candidate uuid) returns jsonb
language plpgsql stable security definer set search_path = public, pg_temp as $$
declare
  v_family uuid[];
  v_apps   uuid[];
  v_docs   uuid[];
  v_person candidate;
begin
  if not is_org_admin() then
    raise exception 'Only an owner or administrator can export personal data'
      using errcode = 'insufficient_privilege';
  end if;
  select * into v_person from candidate
   where id = canonical_candidate(p_candidate) and org_id = current_org_id();
  if not found then
    raise exception 'candidate % does not exist', p_candidate using errcode = 'no_data_found';
  end if;
  v_family := candidate_family(v_person.id);
  v_apps := array(select id from application where candidate_id = any(v_family));
  v_docs := array(select id from document
                   where candidate_id = any(v_family) or application_id = any(v_apps));

  return jsonb_build_object(
    'generated_at', now(),
    'redacted_at', v_person.redacted_at,
    'person', jsonb_build_object(
      'first_name', v_person.first_name, 'last_name', v_person.last_name,
      'preferred_name', v_person.preferred_name, 'headline', v_person.headline,
      'current_title', v_person.current_title, 'current_company', v_person.current_company,
      'city', v_person.city, 'region', v_person.region, 'country_code', v_person.country_code,
      'timezone', v_person.timezone, 'created_at', v_person.created_at),
    'emails', coalesce((
      select jsonb_agg(jsonb_build_object('email', e.email, 'is_primary', e.is_primary)
                       order by e.email)
        from candidate_email e where e.candidate_id = any(v_family)), '[]'::jsonb),
    'phones', coalesce((
      select jsonb_agg(jsonb_build_object('phone', p.phone, 'is_primary', p.is_primary)
                       order by p.phone)
        from candidate_phone p where p.candidate_id = any(v_family)), '[]'::jsonb),
    'links', coalesce((
      select jsonb_agg(jsonb_build_object('kind', l.kind, 'url', l.url) order by l.url)
        from candidate_link l where l.candidate_id = any(v_family)), '[]'::jsonb),
    'work_experience', coalesce((
      select jsonb_agg(jsonb_build_object(
               'company', w.company, 'title', w.title, 'location', w.location,
               'start_date', w.start_date, 'end_date', w.end_date, 'is_current', w.is_current,
               'description', w.description, 'source', w.source) order by w.position, w.id)
        from candidate_work_experience w where w.candidate_id = any(v_family)), '[]'::jsonb),
    'education', coalesce((
      select jsonb_agg(jsonb_build_object(
               'institution', ed.institution, 'degree', ed.degree,
               'field_of_study', ed.field_of_study, 'start_date', ed.start_date,
               'end_date', ed.end_date, 'grade', ed.grade, 'source', ed.source)
               order by ed.position, ed.id)
        from candidate_education ed where ed.candidate_id = any(v_family)), '[]'::jsonb),
    'skills', coalesce((
      select jsonb_agg(jsonb_build_object('name', s.name, 'years', cs.years, 'source', cs.source)
                       order by s.name)
        from candidate_skill cs join skill s on s.id = cs.skill_id
       where cs.candidate_id = any(v_family)), '[]'::jsonb),
    'documents', coalesce((
      select jsonb_agg(jsonb_build_object('filename', d.filename, 'kind', d.kind,
               'mime_type', d.mime_type, 'byte_size', d.byte_size, 'uploaded_at', d.created_at)
               order by d.created_at)
        from document d where d.id = any(v_docs)), '[]'::jsonb),
    'applications', coalesce((
      select jsonb_agg(jsonb_build_object(
               'job_title', j.title, 'job_reference', j.reference, 'status', a.status,
               'applied_at', a.applied_at, 'closed_at', a.closed_at,
               'decisions', coalesce((
                 select jsonb_agg(jsonb_build_object(
                          'decision', d.decision_type, 'occurred_at', d.occurred_at,
                          'from_stage', fs.name, 'to_stage', ts.name, 'reason', rc.label,
                          'note', d.note, 'automated', d.is_automated)
                          order by d.occurred_at, d.id)
                   from decision d
                   left join job_stage fs on fs.id = d.from_stage_id
                   left join job_stage ts on ts.id = d.to_stage_id
                   left join reason_code rc on rc.id = d.reason_code_id
                  where d.application_id = a.id), '[]'::jsonb),
               'interviews', coalesce((
                 select jsonb_agg(jsonb_build_object(
                          'title', i.title, 'kind', i.kind, 'status', i.status,
                          'scheduled_start', i.scheduled_start, 'scheduled_end', i.scheduled_end)
                          order by i.scheduled_start nulls last, i.id)
                   from interview i where i.application_id = a.id), '[]'::jsonb),
               'feedback', coalesce((
                 select jsonb_agg(jsonb_build_object(
                          'overall', sc.overall, 'summary', sc.summary,
                          'submitted_at', sc.submitted_at)
                          order by sc.submitted_at nulls last, sc.id)
                   from scorecard sc where sc.application_id = a.id), '[]'::jsonb),
               'offers', coalesce((
                 select jsonb_agg(jsonb_build_object(
                          'status', o.status, 'base_salary', o.base_salary,
                          'currency', o.currency, 'pay_interval', o.pay_interval,
                          'bonus', o.bonus, 'equity', o.equity, 'start_date', o.start_date,
                          'extended_at', o.extended_at, 'decided_at', o.decided_at)
                          order by o.created_at)
                   from offer o where o.application_id = a.id), '[]'::jsonb),
               'equality_monitoring', (
                 select jsonb_build_object('declined', e.declined, 'gender', e.gender,
                          'ethnicity', e.ethnicity, 'veteran_status', e.veteran_status,
                          'disability_status', e.disability_status,
                          'submitted_at', e.submitted_at)
                   from eeo_response e where e.application_id = a.id)
             ) order by a.applied_at)
        from application a join job j on j.id = a.job_id
       where a.id = any(v_apps)), '[]'::jsonb),
    'notes', coalesce((
      select jsonb_agg(jsonb_build_object('body', n.body_md, 'created_at', n.created_at)
                       order by n.created_at)
        from note n
       where n.candidate_id = any(v_family) or n.application_id = any(v_apps)), '[]'::jsonb),
    'messages', coalesce((
      select jsonb_agg(jsonb_build_object('direction', m.direction, 'subject', m.subject,
               'body', m.body_text, 'status', m.status,
               'sent_at', coalesce(m.sent_at, m.created_at)) order by m.created_at)
        from message m join conversation c on c.id = m.conversation_id
       where c.candidate_id = any(v_family)), '[]'::jsonb),
    'consent', coalesce((
      select jsonb_agg(jsonb_build_object('purpose', cr.purpose, 'granted', cr.granted,
               'captured_via', cr.captured_via, 'occurred_at', cr.occurred_at,
               'notice_version', pn.version) order by cr.occurred_at, cr.id)
        from consent_record cr left join privacy_notice pn on pn.id = cr.notice_id
       where cr.candidate_id = any(v_family)), '[]'::jsonb),
    -- Article 22 and the AI Act: what automated systems concluded, and why.
    'automated_processing', coalesce((
      select jsonb_agg(jsonb_build_object(
               'system', am.name, 'provider', am.provider, 'version', am.version,
               'purpose', am.purpose, 'risk_tier', am.risk_tier, 'occurred_at', r.started_at,
               'score', r.score,
               'explanation', coalesce((
                 select jsonb_agg(jsonb_build_object('factor', f.factor_label,
                          'weight', f.weight, 'value', f.value,
                          'contribution', f.contribution, 'evidence', f.evidence)
                          order by f.position, f.factor_key)
                   from score_component f where f.model_run_id = r.id), '[]'::jsonb),
               'human_reviews', coalesce((
                 select jsonb_agg(jsonb_build_object('action', h.action,
                          'rationale', h.rationale, 'reviewed_at', h.reviewed_at)
                          order by h.reviewed_at)
                   from human_review h where h.model_run_id = r.id), '[]'::jsonb)
             ) order by r.started_at)
        from model_run r join ai_model am on am.id = r.ai_model_id
       where r.candidate_id = any(v_family) or r.application_id = any(v_apps)
          or r.document_id = any(v_docs)), '[]'::jsonb)
  );
end $$;
revoke all on function candidate_export(uuid) from public;
grant execute on function candidate_export(uuid) to ats_app;
