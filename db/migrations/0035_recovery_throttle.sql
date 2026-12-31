create table recovery_throttle (
 key char(64) primary key,
 window_start timestamptz not null default now(),
 attempts integer not null default 1
);
alter table recovery_throttle enable row level security;
create policy recovery_throttle_app on recovery_throttle using(true) with check(true);
grant select,insert,update on recovery_throttle to ats_app;
