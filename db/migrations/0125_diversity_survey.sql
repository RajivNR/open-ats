-- The equal opportunity survey and the diversity report.
--
-- eeo_response (0007) has held answers since the start, readable only by
-- members given can_view_eeo, but nothing asked the questions. Now an
-- administrator can switch on a voluntary survey, chosen per dimension with
-- the organization's own answer lists (what is asked in India differs from
-- the UK or the US). It is offered after an application is sent, never as
-- part of it: nothing about it reaches the people deciding, and declining is
-- an answer like any other.
--
-- The link to answer is a one-time token handed back with the application,
-- so nobody can answer for someone else's application.
--
-- The diversity report counts, per group, how many applied, were
-- interviewed, were offered and were hired. Any group under five people is
-- shown only as "fewer than 5", so nobody can be picked out.

create table eeo_setting (
  org_id     uuid primary key references organization(id) on delete cascade,
  enabled    boolean not null default false,
  -- [{"key": "gender", "label": "...", "options": ["..."]}], keys from the
  -- four eeo_response columns.
  questions  jsonb not null default '[]'::jsonb check (jsonb_typeof(questions) = 'array'),
  intro      text check (intro is null or length(intro) <= 1000),
  updated_by uuid references app_user(id) on delete set null,
  updated_at timestamptz not null default now()
);
create trigger eeo_setting_updated_at before update on eeo_setting
  for each row execute function set_updated_at();
alter table eeo_setting enable row level security;
alter table eeo_setting force row level security;
create policy tenant_isolation on eeo_setting
  using (org_id = current_org_id()) with check (org_id = current_org_id());
create policy eeo_setting_admin on eeo_setting as restrictive for all
  using (is_org_admin()) with check (is_org_admin());
grant select, insert, update on eeo_setting to ats_app;

create table eeo_invite (
  application_id uuid primary key references application(id) on delete cascade,
  org_id         uuid not null references organization(id) on delete cascade,
  token_hash     char(64) not null unique,
  expires_at     timestamptz not null,
  used_at        timestamptz
);
alter table eeo_invite enable row level security;
alter table eeo_invite force row level security;
create policy tenant_isolation on eeo_invite
  using (org_id = current_org_id()) with check (org_id = current_org_id());

-- The survey a careers page shows, when it is switched on.
create function careers_eeo_survey(p_org uuid)
returns table (questions jsonb, intro text)
language sql stable security definer set search_path = public, pg_temp as $$
  select s.questions, s.intro from eeo_setting s
   where s.org_id = p_org and s.enabled and jsonb_array_length(s.questions) > 0;
$$;

-- Handed back with a new application: the one-time way to answer the survey.
-- Returns whether a survey was offered.
create function careers_eeo_invite(p_org uuid, p_application uuid, p_token_hash text)
returns boolean language plpgsql security definer set search_path = public, pg_temp as $$
begin
  if not exists (select 1 from eeo_setting s
                  where s.org_id = p_org and s.enabled and jsonb_array_length(s.questions) > 0) then
    return false;
  end if;
  insert into eeo_invite (application_id, org_id, token_hash, expires_at)
  values (p_application, p_org, p_token_hash, now() + interval '1 day')
  on conflict (application_id) do nothing;
  return found;
end $$;

create function careers_eeo_submit(p_token_hash text, p_declined boolean, p_answers jsonb)
returns void language plpgsql security definer set search_path = public, pg_temp as $$
declare
  v       eeo_invite;
  q       jsonb;
  v_value text;
  v_out   jsonb := '{}'::jsonb;
begin
  select * into v from eeo_invite where token_hash = p_token_hash for update;
  if v.application_id is null or v.used_at is not null or v.expires_at <= now() then
    raise exception 'This survey link has been used or has run out' using errcode = 'restrict_violation';
  end if;
  if not coalesce(p_declined, false) then
    for q in select value from eeo_setting s, jsonb_array_elements(s.questions)
              where s.org_id = v.org_id loop
      v_value := nullif(btrim(p_answers ->> (q ->> 'key')), '');
      if v_value is not null then
        if not (q -> 'options') ? v_value and v_value <> 'Prefer not to say' then
          raise exception 'Choose one of the answers offered' using errcode = 'check_violation';
        end if;
        v_out := v_out || jsonb_build_object(q ->> 'key', v_value);
      end if;
    end loop;
  end if;
  insert into eeo_response (org_id, application_id, declined, gender, ethnicity,
                            veteran_status, disability_status)
  values (v.org_id, v.application_id, coalesce(p_declined, false), v_out ->> 'gender',
          v_out ->> 'ethnicity', v_out ->> 'veteran_status', v_out ->> 'disability_status')
  on conflict (application_id) do nothing;
  update eeo_invite set used_at = now() where application_id = v.application_id;
end $$;

do $$ declare f text; begin
  foreach f in array array[
    'careers_eeo_survey(uuid)', 'careers_eeo_invite(uuid, uuid, text)',
    'careers_eeo_submit(text, boolean, jsonb)'] loop
    execute format('revoke all on function %s from public', f);
    execute format('grant execute on function %s to ats_app', f);
  end loop;
end $$;
