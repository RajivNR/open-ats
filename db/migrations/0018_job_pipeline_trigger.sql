-- 0018_job_pipeline_trigger.sql
-- Every job gets its stages, without anyone remembering to copy them.
--
-- A job with no stages is not a partially configured job, it is a broken one:
-- nobody can apply to it, the board has no columns, and the decision log has
-- nowhere to put an application. Until now the seed script copied the stages
-- and nothing else did, which meant the first job created through the interface
-- would have been silently unusable.
--
-- So it happens in the database, on insert, like the rest of the rules this
-- schema enforces. Any path that creates a job gets a working one.

create or replace function copy_pipeline_to_job() returns trigger
language plpgsql as $$
declare
  v_template uuid;
begin
  -- The job may name a template; otherwise the organization's default.
  v_template := new.pipeline_template_id;

  if v_template is null then
    select t.id into v_template
      from pipeline_template t
     where t.org_id = new.org_id and t.is_default and t.is_active
     limit 1;
  end if;

  if v_template is null then
    -- Better to refuse than to create a requisition nobody can apply to.
    raise exception
      'No pipeline template for this organization, so % would have no stages',
      new.reference
      using errcode = 'restrict_violation';
  end if;

  insert into job_stage (org_id, job_id, name, kind, position, is_terminal)
  select new.org_id, new.id, s.name, s.kind, s.position, s.is_terminal
    from pipeline_template_stage s
   where s.template_id = v_template;

  -- Record which template it came from, so the job's origin is legible even
  -- when the caller left it to the default.
  if new.pipeline_template_id is null then
    update job set pipeline_template_id = v_template where id = new.id;
  end if;

  return null;
end $$;

create trigger job_gets_its_pipeline after insert on job
  for each row execute function copy_pipeline_to_job();

comment on function copy_pipeline_to_job() is
  'Instantiates a job''s stages from its template on insert. A job without stages cannot be applied to, so this is a guarantee rather than a convenience.';
