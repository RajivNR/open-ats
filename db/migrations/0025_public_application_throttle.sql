-- Throttle public applications independently from CV uploads. An attacker
-- must not be able to bypass the upload limiter by submitting the form with a
-- new email address for every request.
create table public_application_limit (
  key text primary key,
  window_start timestamptz not null,
  attempts integer not null
);

create function admit_public_application(p_key text) returns boolean
language plpgsql security definer set search_path=public,pg_temp as $$
declare n integer;
begin
 insert into public_application_limit(key,window_start,attempts)
 values(md5(p_key),date_trunc('minute',now()),1)
 on conflict(key) do update set
   attempts=case when public_application_limit.window_start=excluded.window_start
     then public_application_limit.attempts+1 else 1 end,
   window_start=excluded.window_start
 returning attempts into n;
 return n <= 10;
end $$;

revoke all on function admit_public_application(text) from public;
grant execute on function admit_public_application(text) to ats_app;
