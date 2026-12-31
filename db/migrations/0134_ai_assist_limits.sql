-- 0134_ai_assist_limits.sql
-- Who asked for each AI writing draft, so one person cannot run up an
-- organization's AI bill: the API refuses past AI_ASSIST_PER_HOUR drafts per
-- person per hour.

alter table model_run add column requested_by uuid references app_user(id) on delete set null;
create index on model_run (requested_by, started_at) where requested_by is not null;

-- Counted through a definer function: row security may hide a person's own
-- runs from them (they need access to the candidate), but the count is theirs.
create function ai_assist_runs_last_hour() returns integer
language plpgsql stable security definer set search_path = public, pg_temp as $$
begin
  return (select count(*)::integer from model_run
           where org_id = current_org_id() and requested_by = current_user_id()
             and started_at > now() - interval '1 hour');
end $$;
revoke all on function ai_assist_runs_last_hour() from public;
grant execute on function ai_assist_runs_last_hour() to ats_app;
