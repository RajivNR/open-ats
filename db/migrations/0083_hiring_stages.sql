-- 0083_hiring_stages.sql
-- Editing hiring stages: the organization's pipelines, and each job's own.
--
-- Pipelines (0002) have existed since the start, and a job copies one when it
-- is created (0018), but nothing could change either. This adds the rules that
-- make changing them safe, enforced here so every path obeys them:
--
--   * A pipeline ends in exactly one Hired stage, and it is the only terminal
--     one. apply_decision() refuses to apply, advance or reopen into a terminal
--     stage and requires a hire to land in a stage of kind 'hired' (0024), so a
--     pipeline without one could never hire anybody, and a second terminal
--     stage would be a column nobody could move a person into.
--   * There is at least one stage before Hired, for people to apply into.
--   * A job's stage that anyone has ever been in keeps its kind and cannot be
--     removed. Reports read stage history by kind, so changing the kind would
--     rewrite what already happened; removal is refused by the foreign key from
--     application_stage_entry (0004) anyway, and the API says so in words.
--
-- Pipelines are an organization-wide setting, so only owners and
-- administrators write them. A job's own stages follow can_manage_job, like
-- the rest of the job (0024).

-- ---------------------------------------------------------------------------
-- The shape of a pipeline
-- ---------------------------------------------------------------------------

alter table pipeline_template_stage
  add constraint pipeline_template_stage_terminal_is_hired check (is_terminal = (kind = 'hired')),
  add constraint pipeline_template_stage_name_shape check (char_length(btrim(name)) between 1 and 60);
alter table job_stage
  add constraint job_stage_terminal_is_hired check (is_terminal = (kind = 'hired')),
  add constraint job_stage_name_shape check (char_length(btrim(name)) between 1 and 60);

-- Problems with one pipeline's stages, as a sentence, or null when it is sound.
-- Takes the stages as (kind, position) pairs so one checker serves both tables.
create function pipeline_shape_problem(p_kinds stage_kind[], p_positions integer[])
returns text
language plpgsql immutable
as $$
declare
  v_hired integer := 0;
  v_last stage_kind;
  v_max integer;
begin
  if coalesce(array_length(p_kinds, 1), 0) = 0 then
    return 'A pipeline needs stages.';
  end if;
  select count(*) filter (where k = 'hired') into v_hired from unnest(p_kinds) k;
  if v_hired <> 1 then
    return 'A pipeline ends in exactly one Hired stage.';
  end if;
  select max(p) into v_max from unnest(p_positions) p;
  select k into v_last from unnest(p_kinds, p_positions) as s(k, p) where p = v_max limit 1;
  if v_last <> 'hired' then
    return 'The Hired stage comes last.';
  end if;
  if array_length(p_kinds, 1) < 2 then
    return 'A pipeline needs at least one stage before Hired.';
  end if;
  return null;
end;
$$;

-- Checked at commit, after a whole reorder or replacement has been written.
create function check_job_pipeline_shape() returns trigger
language plpgsql
as $$
declare
  v_job uuid := coalesce(new.job_id, old.job_id);
  v_kinds stage_kind[];
  v_positions integer[];
  v_problem text;
begin
  -- The job itself is going: its stages go with it.
  if not exists (select 1 from job where id = v_job) then
    return null;
  end if;
  select array_agg(kind order by position), array_agg(position order by position)
    into v_kinds, v_positions
    from job_stage where job_id = v_job;
  v_problem := pipeline_shape_problem(v_kinds, v_positions);
  if v_problem is not null then
    raise exception '%', v_problem using errcode = 'check_violation',
      constraint = 'job_pipeline_shape';
  end if;
  return null;
end;
$$;

create constraint trigger job_pipeline_shape
  after insert or update or delete on job_stage
  deferrable initially deferred
  for each row execute function check_job_pipeline_shape();

create function check_template_pipeline_shape() returns trigger
language plpgsql
as $$
declare
  v_template uuid := coalesce(new.template_id, old.template_id);
  v_kinds stage_kind[];
  v_positions integer[];
  v_problem text;
begin
  if not exists (select 1 from pipeline_template where id = v_template) then
    return null;
  end if;
  select array_agg(kind order by position), array_agg(position order by position)
    into v_kinds, v_positions
    from pipeline_template_stage where template_id = v_template;
  v_problem := pipeline_shape_problem(v_kinds, v_positions);
  if v_problem is not null then
    raise exception '%', v_problem using errcode = 'check_violation',
      constraint = 'template_pipeline_shape';
  end if;
  return null;
end;
$$;

create constraint trigger template_pipeline_shape
  after insert or update or delete on pipeline_template_stage
  deferrable initially deferred
  for each row execute function check_template_pipeline_shape();

-- ---------------------------------------------------------------------------
-- A used stage keeps its kind
-- ---------------------------------------------------------------------------

create function job_stage_kind_is_history() returns trigger
language plpgsql security definer
set search_path = public, pg_temp
as $$
begin
  -- Security definer so the check sees every application's history, not only
  -- the rows the editor may read: the rule is about the data, not the reader.
  if new.kind is distinct from old.kind
     and exists (select 1 from application_stage_entry where job_stage_id = old.id) then
    raise exception 'People have been in the % stage, so its kind stays %.', old.name, old.kind
      using errcode = 'check_violation', constraint = 'job_stage_kind_is_history';
  end if;
  return new;
end;
$$;
revoke all on function job_stage_kind_is_history() from public;

create trigger job_stage_kind_is_history before update of kind on job_stage
  for each row execute function job_stage_kind_is_history();

-- Whether anyone has ever been in a stage, for the editor to say so up front.
-- Counts across every application, like the trigger above, and reveals only a
-- number for a stage of a job the caller can already see.
create function job_stage_usage(p_job uuid)
returns table (job_stage_id uuid, current_count integer, ever_count integer)
language plpgsql stable security definer
set search_path = public, pg_temp
as $$
begin
  if not can_view_job(p_job) then
    return;
  end if;
  return query
    select s.id,
           (select count(*) from application a
             where a.current_stage_id = s.id and a.status in ('active', 'on_hold'))::int,
           (select count(distinct e.application_id) from application_stage_entry e
             where e.job_stage_id = s.id)::int
      from job_stage s
     where s.job_id = p_job;
end;
$$;
revoke all on function job_stage_usage(uuid) from public;
grant execute on function job_stage_usage(uuid) to ats_app;

-- ---------------------------------------------------------------------------
-- Who writes pipelines
-- ---------------------------------------------------------------------------

create policy pipeline_admin_insert on pipeline_template as restrictive for insert
  with check (is_org_admin());
create policy pipeline_admin_update on pipeline_template as restrictive for update
  using (is_org_admin()) with check (is_org_admin());
create policy pipeline_admin_delete on pipeline_template as restrictive for delete
  using (is_org_admin());

create policy pipeline_stage_admin_insert on pipeline_template_stage as restrictive for insert
  with check (is_org_admin());
create policy pipeline_stage_admin_update on pipeline_template_stage as restrictive for update
  using (is_org_admin()) with check (is_org_admin());
create policy pipeline_stage_admin_delete on pipeline_template_stage as restrictive for delete
  using (is_org_admin());

-- The default pipeline is what a job gets when it names none, so it cannot be
-- switched off or deleted; another one is made the default first.
create function pipeline_default_stays() returns trigger
language plpgsql
as $$
begin
  if tg_op = 'DELETE' then
    if old.is_default then
      raise exception 'Make another pipeline the default before deleting this one.'
        using errcode = 'check_violation', constraint = 'pipeline_default_stays';
    end if;
    return old;
  end if;
  if new.is_default and not new.is_active then
    raise exception 'The default pipeline cannot be switched off.'
      using errcode = 'check_violation', constraint = 'pipeline_default_stays';
  end if;
  return new;
end;
$$;

create trigger pipeline_default_stays before update or delete on pipeline_template
  for each row execute function pipeline_default_stays();

-- ---------------------------------------------------------------------------
-- Audit
-- ---------------------------------------------------------------------------

create trigger product_audit after insert or update or delete on pipeline_template
  for each row execute function audit_product_change();
create trigger product_audit after insert or update or delete on pipeline_template_stage
  for each row execute function audit_product_change();
-- Not on insert: every new job copies its pipeline, which is not news.
create trigger product_audit after update or delete on job_stage
  for each row execute function audit_product_change();
