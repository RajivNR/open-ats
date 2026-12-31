-- Talking to candidates, continued: emails that wait for a better hour,
-- templates that belong to a person or a purpose, one inbox of replies waiting
-- on the team, and one email to many people.

-- ---------------------------------------------------------------------------
-- Send later, and quiet hours
-- ---------------------------------------------------------------------------

-- A message can wait for a time. Until then it is "scheduled" in the thread
-- and can be cancelled; a cancelled one is kept, marked, and never sent.
alter table message
  add column send_after   timestamptz,
  add column cancelled_at timestamptz,
  add column cancelled_by uuid references app_user(id) on delete set null;
create index on message (send_after) where status = 'queued' and send_after is not null;

-- Per organization: hold email a person writes to a candidate outside these
-- hours, in the candidate's own timezone, until the next morning.
create table message_setting (
  org_id         uuid primary key references organization(id) on delete cascade,
  quiet_hours    boolean not null default false,
  -- Hours of the day, 0 to 23: nothing goes from quiet_start until quiet_end.
  quiet_start    integer not null default 19 check (quiet_start between 0 and 23),
  quiet_end      integer not null default 8 check (quiet_end between 0 and 23),
  skip_weekends  boolean not null default true,
  updated_by     uuid references app_user(id) on delete set null,
  updated_at     timestamptz not null default now(),
  check (quiet_start <> quiet_end)
);
alter table message_setting enable row level security;
alter table message_setting force row level security;
create policy tenant_isolation on message_setting
  using (org_id = current_org_id()) with check (org_id = current_org_id());
create policy message_setting_admin_insert on message_setting as restrictive
  for insert with check (is_org_admin());
create policy message_setting_admin_update on message_setting as restrictive
  for update using (is_org_admin()) with check (is_org_admin());
grant select, insert, update on message_setting to ats_app;

-- The outbox leaves waiting and cancelled messages alone.
create or replace function sendable_messages(p_server_account boolean, p_limit integer)
returns table (org_id uuid, user_id uuid, message_id uuid)
language sql stable security definer
set search_path = public, pg_temp
as $$
  select m.org_id, m.sent_by, m.id
    from message m
    join membership mem on mem.org_id = m.org_id and mem.user_id = m.sent_by and mem.is_active
   where m.direction = 'outbound' and m.status = 'queued' and m.delivery_started_at is null
     and m.cancelled_at is null
     and (m.send_after is null or m.send_after <= now())
     and (p_server_account
          or exists (select 1 from email_setting s where s.org_id = m.org_id and s.enabled))
   order by coalesce(m.send_after, m.created_at)
   limit greatest(1, least(p_limit, 1000));
$$;

-- ---------------------------------------------------------------------------
-- Templates: shared or personal, for a stage, and snippets
-- ---------------------------------------------------------------------------

alter table email_template
  add column owner_id   uuid references app_user(id) on delete cascade,
  -- The kind of stage a template is for, offered first there.
  add column stage_kind stage_kind;
-- Personal templates are their author's alone; shared ones are the
-- administrators' to change, as before.
drop policy admin_insert on email_template;
drop policy admin_update on email_template;
drop policy admin_delete on email_template;
create policy email_template_read on email_template as restrictive for select
  using (owner_id is null or owner_id = current_user_id());
create policy email_template_insert on email_template as restrictive for insert
  with check ((owner_id is null and is_org_admin()) or owner_id = current_user_id());
create policy email_template_update on email_template as restrictive for update
  using ((owner_id is null and is_org_admin()) or owner_id = current_user_id())
  with check ((owner_id is null and is_org_admin()) or owner_id = current_user_id());
create policy email_template_delete on email_template as restrictive for delete
  using ((owner_id is null and is_org_admin()) or owner_id = current_user_id());
-- A name is unique among the shared templates, and among each person's own.
alter table email_template drop constraint email_template_org_id_name_locale_key;
create unique index email_template_shared_name on email_template (org_id, name, locale)
  where owner_id is null;
create unique index email_template_personal_name on email_template (org_id, owner_id, name, locale)
  where owner_id is not null;

-- The default emails each organization starts with are shared templates; their
-- names are unique among the shared ones now (above).
create or replace function install_email_defaults(p_org uuid)
 RETURNS void
 LANGUAGE plpgsql
AS $function$
declare
  v_received uuid;
  v_ended    uuid;
begin
  insert into email_template (org_id, name, kind, subject, body_md)
  values (p_org, 'Application received', 'acknowledgement',
    'We received your application for {{job_title}}',
    'Hello {{candidate_first_name}},' || E'\n\n' ||
    'Thank you for applying for the {{job_title}} role at {{organization_name}}. We have your '
      'application, and a person on our team will review it.' || E'\n\n' ||
    'We will be in touch about the next steps. Your candidate portal on our careers site shows '
      'where things stand in the meantime.' || E'\n\n' ||
    '{{organization_name}}')
  on conflict (org_id, name, locale) where owner_id is null do nothing;
  select id into v_received from email_template
   where org_id = p_org and name = 'Application received' and locale = 'en';

  insert into email_template (org_id, name, kind, subject, body_md)
  values (p_org, 'Not progressing', 'rejection',
    'Your application for {{job_title}}',
    'Hello {{candidate_first_name}},' || E'\n\n' ||
    'Thank you for your interest in the {{job_title}} role at {{organization_name}}, and for the '
      'time you gave to your application.' || E'\n\n' ||
    'We have decided not to take your application further for this role. We know this is not '
      'the news you hoped for, and we would be glad to hear from you about future roles.' || E'\n\n' ||
    'With best wishes,' || E'\n' ||
    '{{organization_name}}')
  on conflict (org_id, name, locale) where owner_id is null do nothing;
  select id into v_ended from email_template
   where org_id = p_org and name = 'Not progressing' and locale = 'en';

  insert into automation_rule (org_id, name, trigger, action, template_id, delay_minutes, is_active)
  values
    (p_org, 'Thank applicants', 'application_received', 'email_candidate', v_received, 0, false),
    (p_org, 'Tell candidates who are not progressing', 'application_rejected', 'email_candidate',
     v_ended, 1440, false)
  on conflict (org_id, name) do nothing;
end;
$function$;

-- A few sentences kept to drop into any email: directions to the office, what
-- to bring, a sign-off. Shared ones are the administrators'.
create table email_snippet (
  id          uuid primary key default uuid_generate_v7(),
  org_id      uuid not null references organization(id) on delete cascade,
  owner_id    uuid references app_user(id) on delete cascade,
  name        text not null check (length(btrim(name)) between 1 and 80),
  body        text not null check (length(btrim(body)) between 1 and 4000),
  created_at  timestamptz not null default now(),
  updated_at  timestamptz not null default now()
);
create index on email_snippet (org_id);
alter table email_snippet enable row level security;
alter table email_snippet force row level security;
create policy tenant_isolation on email_snippet
  using (org_id = current_org_id()) with check (org_id = current_org_id());
create policy email_snippet_read on email_snippet as restrictive for select
  using (owner_id is null or owner_id = current_user_id());
create policy email_snippet_write on email_snippet as restrictive for insert
  with check ((owner_id is null and is_org_admin()) or owner_id = current_user_id());
create policy email_snippet_update on email_snippet as restrictive for update
  using ((owner_id is null and is_org_admin()) or owner_id = current_user_id())
  with check ((owner_id is null and is_org_admin()) or owner_id = current_user_id());
create policy email_snippet_delete on email_snippet as restrictive for delete
  using ((owner_id is null and is_org_admin()) or owner_id = current_user_id());
grant select, insert, update, delete on email_snippet to ats_app;

-- Automation sends without a person, so only from shared templates.
create function automation_template_is_shared() returns trigger
language plpgsql security definer set search_path = public, pg_temp as $$
begin
  if new.template_id is not null and exists (
       select 1 from email_template t where t.id = new.template_id and t.owner_id is not null) then
    raise exception 'Automation can only send a shared template.' using errcode = 'check_violation';
  end if;
  return new;
end $$;
create trigger automation_rule_shared_template before insert or update of template_id
  on automation_rule for each row execute function automation_template_is_shared();

-- ---------------------------------------------------------------------------
-- The team inbox
-- ---------------------------------------------------------------------------

-- A thread waits on the team when its latest message came from the
-- candidate and nobody has replied or marked it handled since. Each thread
-- has someone it waits on: whoever it was given to, else the recruiter on
-- the candidate's newest open application.
alter table conversation
  add column assignee_id uuid references app_user(id) on delete set null,
  add column handled_at  timestamptz,
  add column handled_by  uuid references app_user(id) on delete set null;

-- Who a thread waits on when nobody was named.
create function conversation_owner(p_candidate uuid) returns uuid
language plpgsql stable security definer set search_path = public, pg_temp as $$
declare
  v_owner uuid;
begin
  select coalesce(
           (select t.user_id from job_team_member t
             where t.job_id = a.job_id and t.role = 'recruiter'
             order by t.created_at limit 1),
           j.created_by)
    into v_owner
    from application a join job j on j.id = a.job_id
   where a.candidate_id = any(candidate_family(p_candidate))
     and a.status in ('active', 'on_hold')
   order by a.applied_at desc
   limit 1;
  return v_owner;
end $$;
revoke all on function conversation_owner(uuid) from public;
grant execute on function conversation_owner(uuid) to ats_app;

-- A reply left unanswered two working days is emailed to whoever it waits on,
-- once per reply.
create table inbox_reminder (
  message_id  uuid primary key references message(id) on delete cascade,
  org_id      uuid not null references organization(id) on delete cascade,
  sent_at     timestamptz not null default now()
);
alter table inbox_reminder enable row level security;
alter table inbox_reminder force row level security;
create policy inbox_reminder_none on inbox_reminder using (false);

-- Whole weekdays between two instants.
create function working_days_between(p_from timestamptz, p_to timestamptz) returns integer
language sql immutable as $$
  select count(*)::integer
    from generate_series(p_from::date + 1, p_to::date, interval '1 day') d
   where extract(isodow from d) < 6
$$;

create function inbox_reminders(p_base text, p_limit integer) returns integer
language plpgsql security definer set search_path = public, pg_temp as $$
declare
  r record;
  n integer := 0;
begin
  if coalesce(p_base, '') = '' then return 0; end if;
  for r in
    select m.id as message_id, m.org_id, m.created_at, c.candidate_id,
           coalesce(c.assignee_id, conversation_owner(c.candidate_id)) as owner_id,
           nullif(btrim(concat_ws(' ', coalesce(p.preferred_name, p.first_name), p.last_name)), '')
             as candidate_name,
           m.subject
      from conversation c
      join lateral (select * from message x where x.conversation_id = c.id
                       and x.cancelled_at is null
                     order by x.created_at desc limit 1) m on true
      join candidate p on p.id = c.candidate_id
     where m.direction = 'inbound'
       and (c.handled_at is null or c.handled_at < m.created_at)
       and p.redacted_at is null
       and working_days_between(m.created_at, now()) >= 2
       -- Not replies from long before this existed.
       and m.created_at > now() - interval '14 days'
       and not exists (select 1 from inbox_reminder i where i.message_id = m.id)
     limit p_limit
  loop
    insert into inbox_reminder (message_id, org_id) values (r.message_id, r.org_id);
    insert into system_email (org_id, purpose, to_address, subject, body_text, send_before)
    select r.org_id, 'inbox_reminder', u.email,
           left('Waiting for a reply: ' || coalesce(r.candidate_name, 'a candidate'), 300),
           coalesce(r.candidate_name, 'A candidate') || ' wrote on '
             || to_char(r.created_at, 'DD Mon') || coalesce(' ("' || r.subject || '")', '')
             || ' and has not had an answer yet.'
             || E'\n\nReply or mark it handled in the team inbox: ' || p_base || '/inbox'
             || E'\n\nYou get these emails because notifications are on for your account.',
           now() + interval '2 days'
      from app_user u
      join membership mem on mem.user_id = u.id and mem.org_id = r.org_id and mem.is_active
     where u.id = r.owner_id and u.is_active and not u.is_service and u.email_notifications;
    n := n + 1;
  end loop;
  return n;
end $$;
revoke all on function inbox_reminders(text, integer) from public;
grant execute on function inbox_reminders(text, integer) to ats_app;

-- ---------------------------------------------------------------------------
-- One email to many people
-- ---------------------------------------------------------------------------

-- Each message of a bulk send carries its batch, so the team can see what
-- went to whom, and who was left out and why.
create table message_batch (
  id          uuid primary key default uuid_generate_v7(),
  org_id      uuid not null references organization(id) on delete cascade,
  created_by  uuid references app_user(id) on delete set null,
  subject     text not null,
  template_id uuid references email_template(id) on delete set null,
  sent        integer not null default 0,
  skipped     jsonb not null default '[]',
  created_at  timestamptz not null default now()
);
alter table message_batch enable row level security;
alter table message_batch force row level security;
create policy tenant_isolation on message_batch
  using (org_id = current_org_id()) with check (org_id = current_org_id());
create policy message_batch_own on message_batch as restrictive for select
  using (created_by = current_user_id() or is_org_admin());
grant select, insert, update on message_batch to ats_app;
alter table message add column batch_id uuid references message_batch(id) on delete set null;
