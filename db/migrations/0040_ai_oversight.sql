-- 0040_ai_oversight.sql
-- The AI register and human review get an interface in this change. Anything
-- an interface could get wrong or route around moves into the database first,
-- in the same way the decision log refuses what it must never hold.

-- ---------------------------------------------------------------------------
-- The register is configured by administrators
-- ---------------------------------------------------------------------------

-- Members and the public careers site still read it: the AI disclosure names
-- the systems in use. Only changing it is restricted.
create policy admin_insert on ai_model as restrictive for insert
  with check (is_org_admin());
create policy admin_update on ai_model as restrictive for update
  using (is_org_admin()) with check (is_org_admin());
-- A model is retired, never deleted. Runs reference it and the register is
-- expected to show what was running when.
revoke delete on ai_model from ats_app;

alter table ai_model
  add constraint ai_model_retired_inactive check (retired_at is null or not is_active);

create function guard_ai_model() returns trigger
language plpgsql security definer set search_path = public, pg_temp as $$
begin
  if tg_op = 'UPDATE' then
    -- A retired entry is history. approved_by is left out only so deleting a
    -- user can still null it through the foreign key.
    if old.retired_at is not null
       and (new.key, new.name, new.provider, new.version, new.purpose, new.risk_tier,
            new.documentation_url, new.is_active, new.retired_at)
         is distinct from
           (old.key, old.name, old.provider, old.version, old.purpose, old.risk_tier,
            old.documentation_url, old.is_active, old.retired_at) then
      raise exception 'ai_model % is retired; register a new version instead', old.id
        using errcode = 'restrict_violation';
    end if;

    -- Once a model has run, what it is and how risky it is are facts about the
    -- runs already recorded. Downgrading a high-risk model after the fact
    -- would also switch off the oversight trigger for its outstanding runs.
    if (new.key, new.version, new.provider, new.purpose, new.risk_tier)
         is distinct from (old.key, old.version, old.provider, old.purpose, old.risk_tier)
       and exists (select 1 from model_run where ai_model_id = old.id) then
      raise exception 'ai_model % has recorded runs; its identity and risk tier are fixed', old.id
        using errcode = 'restrict_violation';
    end if;
  end if;

  -- An approval names the person who gave it. A user cannot sign a model off
  -- in someone else's name, or rewrite who signed it off earlier.
  if current_user_id() is not null then
    if new.is_active and (tg_op = 'INSERT' or not old.is_active) then
      new.approved_by := current_user_id();
      new.approved_at := now();
    elsif tg_op = 'UPDATE' then
      new.approved_by := old.approved_by;
      new.approved_at := old.approved_at;
    elsif not new.is_active then
      new.approved_by := null;
      new.approved_at := null;
    end if;
  end if;

  return new;
end $$;
revoke all on function guard_ai_model() from public;

create trigger ai_model_guard before insert or update on ai_model
  for each row execute function guard_ai_model();

-- ---------------------------------------------------------------------------
-- A model run is as private as the thing it ran on
-- ---------------------------------------------------------------------------

-- Runs carry scores and model output about a person. Until now any member of
-- the organization could read every one of them.
create function can_view_model_run(p_application uuid, p_candidate uuid, p_document uuid)
returns boolean language sql stable security definer set search_path = public, pg_temp as $$
 select is_org_admin()
   or (p_application is not null and exists (
         select 1 from application a
          where a.id = p_application and a.org_id = current_org_id()
            and can_view_job(a.job_id)))
   or (p_candidate is not null and can_access_candidate(p_candidate))
   or (p_document is not null and can_access_document(p_document));
$$;
revoke all on function can_view_model_run(uuid, uuid, uuid) from public;
grant execute on function can_view_model_run(uuid, uuid, uuid) to ats_app;

create policy run_read on model_run as restrictive for select
  using (can_view_model_run(application_id, candidate_id, document_id));

-- Invoker's rights, so model_run's own policy decides.
create policy component_read on score_component as restrictive for select
  using (exists (select 1 from model_run r where r.id = model_run_id));

-- ---------------------------------------------------------------------------
-- Human review is a record, not a setting
-- ---------------------------------------------------------------------------

revoke update, delete on human_review from ats_app;
create trigger human_review_append_only before update or delete on human_review
  for each row execute function forbid_mutation();

alter table human_review
  add constraint human_review_agreement check (action = 'ignored' or agreed = (action = 'accepted'));

create policy review_read on human_review as restrictive for select
  using (exists (select 1 from model_run r where r.id = model_run_id));

-- The reviewer is the person signed in, and only someone who could make the
-- decision may review the output behind it.
create policy review_insert on human_review as restrictive for insert
  with check (
    reviewer_id = current_user_id()
    and exists (
      select 1 from model_run r
       where r.id = model_run_id
         and r.status = 'succeeded'
         and case when r.application_id is null then is_org_admin()
                  else exists (select 1 from application a
                                where a.id = r.application_id and can_manage_job(a.job_id))
             end
    )
  );

-- ---------------------------------------------------------------------------
-- Oversight has to match the decision it authorizes
-- ---------------------------------------------------------------------------

-- Security definer now that runs are scoped: a check that reads the run under
-- the caller's policies would find nothing for a run the caller cannot see,
-- and a check that finds nothing passes.
create or replace function enforce_high_risk_oversight() returns trigger
language plpgsql security definer set search_path = public, pg_temp as $$
declare
  v_tier        text;
  v_status      model_run_status;
  v_application uuid;
  v_action      review_action;
  v_review_run  uuid;
begin
  if new.human_review_id is not null then
    select model_run_id, action into v_review_run, v_action
      from human_review where id = new.human_review_id;
    if new.model_run_id is null or v_review_run is distinct from new.model_run_id then
      raise exception 'human_review % does not review model_run %',
        new.human_review_id, new.model_run_id
        using errcode = 'restrict_violation';
    end if;
  end if;

  if new.model_run_id is null then
    return new;
  end if;

  select m.risk_tier, r.status, r.application_id
    into v_tier, v_status, v_application
    from model_run r
    join ai_model m on m.id = r.ai_model_id
   where r.id = new.model_run_id;

  if v_application is not null and v_application <> new.application_id then
    raise exception 'model_run % was not run on application %',
      new.model_run_id, new.application_id
      using errcode = 'restrict_violation';
  end if;

  if not new.is_automated then
    return new;
  end if;

  if v_status <> 'succeeded' then
    raise exception 'model_run % did not succeed and cannot drive a decision', new.model_run_id
      using errcode = 'restrict_violation';
  end if;

  if v_tier = 'high' and new.human_review_id is null then
    raise exception
      'Decision on application % is driven by a high-risk AI system and requires a recorded human review (EU AI Act Art. 14)',
      new.application_id
      using errcode = 'restrict_violation';
  end if;

  -- A reviewer who overrode or set aside the output did not authorize the
  -- system to decide. What they decided instead is their own decision.
  if new.human_review_id is not null and v_action <> 'accepted' then
    raise exception 'human_review % did not accept the output of model_run %',
      new.human_review_id, new.model_run_id
      using errcode = 'restrict_violation';
  end if;

  return new;
end $$;
revoke all on function enforce_high_risk_oversight() from public;
