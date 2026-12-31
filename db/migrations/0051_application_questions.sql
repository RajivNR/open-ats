-- 0051_application_questions.sql
-- Questions a job asks applicants on the careers site, and their answers.
--
-- A question may set a requirement: the answers to a yes/no or single-choice
-- question that meet it, or a minimum for a number. Missing a requirement does
-- not reject anyone. The careers site promises that a person reviews every
-- rejection and records why, so the answer is flagged for that person instead.
-- Applicants are not told which answers meet a requirement.
--
-- An answer keeps the question as it was asked, so rewording a question later
-- does not change what earlier applicants appear to have answered. A question
-- with answers cannot be deleted, only retired from the careers site.

create type question_kind as enum (
  'short_text', 'long_text', 'yes_no', 'single_choice', 'multiple_choice', 'number'
);

create table job_question (
  id               uuid primary key default uuid_generate_v7(),
  org_id           uuid not null references organization(id) on delete cascade,
  job_id           uuid not null references job(id) on delete cascade,
  position         integer not null default 0,
  prompt           text not null check (length(trim(prompt)) between 1 and 500),
  help_text        text check (help_text is null or length(help_text) <= 1000),
  kind             question_kind not null,
  -- [{"id": "...", "label": "..."}] for the two choice kinds, otherwise [].
  options          jsonb not null default '[]',
  is_required      boolean not null default false,
  -- 'yes'/'no' for yes_no, option ids for single_choice. Null: no requirement.
  accepted_answers text[],
  -- For number: the lowest answer that meets the requirement.
  minimum_number   numeric,
  retired_at       timestamptz,
  created_by       uuid references app_user(id),
  created_at       timestamptz not null default now(),
  updated_at       timestamptz not null default now(),
  constraint job_question_options check (
    jsonb_typeof(options) = 'array'
    and (kind in ('single_choice', 'multiple_choice')) = (jsonb_array_length(options) >= 2)
    and jsonb_array_length(options) <= 50
  ),
  constraint job_question_requirement check (
    (accepted_answers is null or (kind in ('yes_no', 'single_choice')
                                  and cardinality(accepted_answers) >= 1))
    and (minimum_number is null or kind = 'number')
    and (kind <> 'yes_no' or accepted_answers is null or accepted_answers <@ array['yes', 'no'])
  )
);
create index on job_question (job_id, position) where retired_at is null;

create trigger job_question_updated_at before update on job_question
  for each row execute function set_updated_at();

alter table job_question enable row level security;
alter table job_question force row level security;
create policy tenant_isolation on job_question
  using (org_id = current_org_id()) with check (org_id = current_org_id());
create policy job_question_read on job_question as restrictive for select
  using (can_view_job(job_id));
create policy job_question_write on job_question as restrictive for insert
  with check (can_manage_job(job_id));
create policy job_question_update on job_question as restrictive for update
  using (can_manage_job(job_id)) with check (can_manage_job(job_id));
create policy job_question_delete on job_question as restrictive for delete
  using (can_manage_job(job_id));
grant select, insert, update, delete on job_question to ats_app;

create table application_answer (
  id                uuid primary key default uuid_generate_v7(),
  org_id            uuid not null references organization(id) on delete cascade,
  application_id    uuid not null references application(id) on delete cascade,
  -- Restrict: a question that has been answered is retired, never deleted.
  question_id       uuid not null references job_question(id) on delete restrict,
  -- The question as the applicant saw it.
  prompt            text not null,
  kind              question_kind not null,
  -- Ready to show: text, true/false, a number, a chosen label, or a list of labels.
  value             jsonb not null,
  -- Null when the question sets no requirement.
  meets_requirement boolean,
  answered_at       timestamptz not null default now(),
  unique (application_id, question_id)
);
create index on application_answer (application_id);
create index on application_answer (question_id);

alter table application_answer enable row level security;
alter table application_answer force row level security;
create policy tenant_isolation on application_answer
  using (org_id = current_org_id()) with check (org_id = current_org_id());
-- Whoever can see the application can see what was answered on it.
create policy application_answer_read on application_answer as restrictive for select using (
  exists (select 1 from application a where a.id = application_answer.application_id
            and can_view_job(a.job_id))
);
-- Answers arrive only through careers_record_answers, and go only with erasure.
grant select on application_answer to ats_app;

-- ---------------------------------------------------------------------------
-- The careers site
-- ---------------------------------------------------------------------------

create function careers_job_is_public(p_org uuid, p_job uuid) returns boolean
language sql stable security definer set search_path = public, pg_temp as $$
  select exists (
    select 1 from job j
      join job_posting p on p.job_id = j.id
      join posting_channel ch on ch.id = p.channel_id
     where j.id = p_job and j.org_id = p_org and j.status = 'open' and not j.is_confidential
       and p.status = 'published' and ch.kind = 'careers_site' and ch.is_active
  );
$$;
revoke all on function careers_job_is_public(uuid, uuid) from public;

-- What an applicant is asked, without which answers meet a requirement.
create function careers_job_questions(p_org uuid, p_job uuid)
returns table (id uuid, prompt text, help_text text, kind question_kind, options jsonb,
               is_required boolean)
language sql stable security definer set search_path = public, pg_temp as $$
  select q.id, q.prompt, q.help_text, q.kind, q.options, q.is_required
    from job_question q
   where q.org_id = p_org and q.job_id = p_job and q.retired_at is null
     and careers_job_is_public(p_org, p_job)
   order by q.position, q.created_at;
$$;
revoke all on function careers_job_questions(uuid, uuid) from public;
grant execute on function careers_job_questions(uuid, uuid) to ats_app;

-- Records an applicant's answers in the transaction that created the
-- application, so an unanswered required question means no application.
-- p_answers is [{"question_id": uuid, "value": ...}]: text for the text kinds,
-- true/false, a number, an option id, or a list of option ids. Blank answers
-- count as unanswered. Answering the same role again replaces earlier answers.
create function careers_record_answers(p_application uuid, p_answers jsonb) returns integer
language plpgsql security definer set search_path = public, pg_temp as $$
declare
  v_app      application;
  v_item     jsonb;
  v_value    jsonb;
  v_stored   jsonb;
  v_meets    boolean;
  v_question job_question;
  v_seen     uuid[] := '{}';
  v_answered uuid[] := '{}';
  v_missing  text;
  v_limit    integer;
begin
  select * into v_app from application where id = p_application and org_id = current_org_id();
  if not found then
    raise exception 'No such application' using errcode = 'no_data_found';
  end if;
  if p_answers is null then
    p_answers := '[]'::jsonb;
  end if;
  if jsonb_typeof(p_answers) <> 'array' then
    raise exception 'Answers must be a list' using errcode = 'check_violation';
  end if;

  for v_item in select * from jsonb_array_elements(p_answers) loop
    select * into v_question from job_question
     where id = case when (v_item->>'question_id') ~* '^[0-9a-f-]{36}$'
                     then (v_item->>'question_id')::uuid end
       and job_id = v_app.job_id and retired_at is null;
    if not found then
      raise exception 'A question in this application is no longer asked. Reload the page and try again'
        using errcode = 'check_violation';
    end if;
    if v_question.id = any(v_seen) then
      raise exception 'The question "%" was answered twice', v_question.prompt
        using errcode = 'check_violation';
    end if;
    v_seen := v_seen || v_question.id;

    v_value := v_item->'value';
    if v_value is null or jsonb_typeof(v_value) = 'null'
       or (jsonb_typeof(v_value) = 'string' and trim(v_value #>> '{}') = '')
       or (jsonb_typeof(v_value) = 'array' and jsonb_array_length(v_value) = 0) then
      continue;
    end if;

    v_meets := null;
    case v_question.kind
      when 'short_text', 'long_text' then
        v_limit := case when v_question.kind = 'short_text' then 300 else 5000 end;
        if jsonb_typeof(v_value) <> 'string' or length(trim(v_value #>> '{}')) > v_limit then
          raise exception 'Answer "%" with text of at most % characters', v_question.prompt, v_limit
            using errcode = 'check_violation';
        end if;
        v_stored := to_jsonb(trim(v_value #>> '{}'));
      when 'yes_no' then
        if jsonb_typeof(v_value) <> 'boolean' then
          raise exception 'Answer "%" with yes or no', v_question.prompt
            using errcode = 'check_violation';
        end if;
        v_stored := v_value;
        if v_question.accepted_answers is not null then
          v_meets := (case when (v_value #>> '{}')::boolean then 'yes' else 'no' end)
                     = any(v_question.accepted_answers);
        end if;
      when 'number' then
        if jsonb_typeof(v_value) <> 'number' or abs((v_value #>> '{}')::numeric) > 1e9 then
          raise exception 'Answer "%" with a number', v_question.prompt
            using errcode = 'check_violation';
        end if;
        v_stored := v_value;
        if v_question.minimum_number is not null then
          v_meets := (v_value #>> '{}')::numeric >= v_question.minimum_number;
        end if;
      when 'single_choice' then
        select to_jsonb(o->>'label') into v_stored
          from jsonb_array_elements(v_question.options) o
         where jsonb_typeof(v_value) = 'string' and o->>'id' = v_value #>> '{}';
        if v_stored is null then
          raise exception 'Choose one of the options for "%"', v_question.prompt
            using errcode = 'check_violation';
        end if;
        if v_question.accepted_answers is not null then
          v_meets := (v_value #>> '{}') = any(v_question.accepted_answers);
        end if;
      when 'multiple_choice' then
        if jsonb_typeof(v_value) <> 'array' or exists (
             select 1 from jsonb_array_elements(v_value) e
              where jsonb_typeof(e) <> 'string' or not exists (
                select 1 from jsonb_array_elements(v_question.options) o where o->>'id' = e #>> '{}'))
        then
          raise exception 'Choose from the options for "%"', v_question.prompt
            using errcode = 'check_violation';
        end if;
        select jsonb_agg(t.o->>'label' order by t.ord) into v_stored
          from jsonb_array_elements(v_question.options) with ordinality as t(o, ord)
         where exists (select 1 from jsonb_array_elements_text(v_value) e where e = t.o->>'id');
    end case;

    insert into application_answer (org_id, application_id, question_id, prompt, kind, value,
                                    meets_requirement)
    values (v_app.org_id, v_app.id, v_question.id, v_question.prompt, v_question.kind, v_stored,
            v_meets)
    on conflict (application_id, question_id) do update
      set prompt = excluded.prompt, kind = excluded.kind, value = excluded.value,
          meets_requirement = excluded.meets_requirement, answered_at = now();
    v_answered := v_answered || v_question.id;
  end loop;

  select q.prompt into v_missing from job_question q
   where q.job_id = v_app.job_id and q.retired_at is null and q.is_required
     and not (q.id = any(v_answered))
   order by q.position, q.created_at
   limit 1;
  if v_missing is not null then
    raise exception 'Answer the question "%"', v_missing using errcode = 'check_violation';
  end if;
  return cardinality(v_answered);
end $$;
revoke all on function careers_record_answers(uuid, jsonb) from public;
grant execute on function careers_record_answers(uuid, jsonb) to ats_app;

-- ---------------------------------------------------------------------------
-- Privacy
-- ---------------------------------------------------------------------------

-- An access export includes what the person answered and whether each answer
-- met the role's requirement, which is an assessment made about them.
alter function candidate_export(uuid) rename to candidate_export_before_answers;
revoke all on function candidate_export_before_answers(uuid) from public, ats_app;

create function candidate_export(p_candidate uuid) returns jsonb
language plpgsql stable security definer set search_path = public, pg_temp as $$
declare
  v_base jsonb := candidate_export_before_answers(p_candidate);
begin
  return v_base || jsonb_build_object('application_answers', coalesce((
    select jsonb_agg(jsonb_build_object(
             'job_title', j.title, 'question', ans.prompt, 'answer', ans.value,
             'meets_requirement', ans.meets_requirement, 'answered_at', ans.answered_at)
           order by ans.answered_at, ans.id)
      from application_answer ans
      join application a on a.id = ans.application_id
      join job j on j.id = a.job_id
     where a.candidate_id = any(candidate_family(p_candidate))), '[]'::jsonb));
end $$;
revoke all on function candidate_export(uuid) from public;
grant execute on function candidate_export(uuid) to ats_app;

-- Erasure removes answers entirely: they are the person's own words, with no
-- evidential value once the decisions they informed are kept.
alter function erase_candidate_internal(uuid, text, uuid, uuid)
  rename to erase_candidate_before_answers;
revoke all on function erase_candidate_before_answers(uuid, text, uuid, uuid) from public, ats_app;

create function erase_candidate_internal(
  p_candidate uuid, p_reason text, p_dsr uuid, p_actor uuid
) returns integer
language plpgsql security definer set search_path = public, pg_temp as $$
declare
  v_apps   uuid[];
  v_erased integer;
begin
  v_apps := array(select id from application
                   where candidate_id = any(candidate_family(p_candidate)));
  v_erased := erase_candidate_before_answers(p_candidate, p_reason, p_dsr, p_actor);
  if v_erased > 0 then
    delete from application_answer where application_id = any(v_apps);
  end if;
  return v_erased;
end $$;
revoke all on function erase_candidate_internal(uuid, text, uuid, uuid) from public;

comment on table application_answer is
  'An applicant''s answer, with the question as asked. meets_requirement flags for human review; it never rejects.';
