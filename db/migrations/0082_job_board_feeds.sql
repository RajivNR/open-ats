-- 0082_job_board_feeds.sql
-- Job board feeds, and knowing where each applicant came from.
--
-- Two halves that only make sense together. The feeds put the careers site's
-- jobs in front of Indeed and LinkedIn; attribution records which board, post
-- or campaign brought each application, so the sources report can answer
-- "where do our hires come from?" rather than "the careers site", which is
-- where every applicant ends up regardless of how they found it.
--
-- Attribution is a fact about how an application arrived, captured once when
-- it is created and never rewritten. It holds no personal data: campaign tags
-- and the host of the page that linked here, never a full referring address.

-- ---------------------------------------------------------------------------
-- Feeds
-- ---------------------------------------------------------------------------

-- One row per organization per board, written by owners and administrators.
-- A feed answers only while switched on, so turning it off takes every job
-- off that board at its next read.
create table job_board_feed (
  org_id              uuid not null references organization(id) on delete cascade,
  board               text not null check (board in ('indeed', 'linkedin')),
  is_enabled          boolean not null default false,
  -- Both boards require a contact address on every job: Indeed's <email>,
  -- LinkedIn's posterEmail, which its trust and safety team verifies.
  contact_email       citext check (contact_email is null or char_length(contact_email) <= 320),
  -- The numeric id of the organization's LinkedIn Page, mandatory for an ATS.
  linkedin_company_id text check (linkedin_company_id is null
                                  or linkedin_company_id ~ '^[0-9]{1,20}$'),
  updated_by          uuid references app_user(id) on delete set null,
  updated_at          timestamptz not null default now(),
  primary key (org_id, board),
  constraint job_board_feed_contact check (not is_enabled or contact_email is not null),
  constraint job_board_feed_company check (
    board <> 'linkedin' or not is_enabled or linkedin_company_id is not null),
  constraint job_board_feed_company_linkedin_only check (
    board = 'linkedin' or linkedin_company_id is null)
);

alter table job_board_feed enable row level security;
create policy tenant_isolation on job_board_feed using (org_id = current_org_id());
create policy job_board_feed_admin on job_board_feed as restrictive
  using (is_org_admin()) with check (is_org_admin());
grant select, insert, update on job_board_feed to ats_app;

create trigger job_board_feed_updated_at before update on job_board_feed
  for each row execute function set_updated_at();
create trigger product_audit after insert or update on job_board_feed
  for each row execute function audit_product_change();

-- What a public feed needs to know about its own settings. The feed is read
-- by a board's crawler with no session, so this is the one way in.
create or replace function careers_job_board_feed(p_org uuid, p_board text)
returns table (contact_email citext, linkedin_company_id text)
language plpgsql stable security definer set search_path = public, pg_temp as $$
begin
  return query
    select f.contact_email, f.linkedin_company_id
      from job_board_feed f
     where f.org_id = p_org and f.board = p_board and f.is_enabled;
end $$;

revoke all on function careers_job_board_feed(uuid, text) from public;
grant execute on function careers_job_board_feed(uuid, text) to ats_app;

-- ---------------------------------------------------------------------------
-- Sources for the boards
-- ---------------------------------------------------------------------------

-- The source for a known board, created the first time someone arrives from
-- it. The names come from this fixed list, never from the visitor, so a made-up
-- campaign tag cannot add rows to the organization's list of sources.
create or replace function job_board_source(p_org uuid, p_key text)
returns uuid
language plpgsql security definer set search_path = public, pg_temp as $$
declare
  v_name text := case p_key
    when 'indeed' then 'Indeed'
    when 'linkedin' then 'LinkedIn'
    when 'glassdoor' then 'Glassdoor'
    when 'google_jobs' then 'Google for Jobs'
  end;
  v_id uuid;
begin
  if v_name is null then
    return null;
  end if;
  -- A member may ask only for their own organization's; the careers site,
  -- which has no member, reaches this only through careers_attribute.
  if current_user_id() is not null and p_org is distinct from current_org_id() then
    raise exception 'Not this organization' using errcode = 'insufficient_privilege';
  end if;
  select cs.id into v_id from candidate_source cs where cs.org_id = p_org and cs.name = v_name;
  if v_id is null then
    insert into candidate_source (org_id, kind, name)
    values (p_org, 'job_board', v_name)
    on conflict (org_id, name) do nothing
    returning id into v_id;
    if v_id is null then
      select cs.id into v_id from candidate_source cs where cs.org_id = p_org and cs.name = v_name;
    end if;
  end if;
  return v_id;
end $$;

revoke all on function job_board_source(uuid, text) from public;
grant execute on function job_board_source(uuid, text) to ats_app;

-- ---------------------------------------------------------------------------
-- Tracking links
-- ---------------------------------------------------------------------------

-- Who may make links to the careers site as a whole rather than to one job:
-- the people who recruit across the organization.
create or replace function can_manage_careers_links()
returns boolean
language plpgsql stable security definer set search_path = public, pg_temp as $$
begin
  return exists (
    select 1 from membership
     where org_id = current_org_id() and user_id = current_user_id()
       and is_active and role in ('owner', 'admin', 'recruiter'));
end $$;

revoke all on function can_manage_careers_links() from public;
grant execute on function can_manage_careers_links() to ats_app;

-- A named link to a job, or to the careers site when job_id is null, for one
-- place it will be shared: "LinkedIn post, October", "Newsletter", "Campus
-- fair". Everyone who applies after following it is counted against it.
-- Links are retired rather than deleted, because they are already out in the
-- world: a retired link still lands on the job and still says where someone
-- came from; it only leaves the list.
create table tracking_link (
  id          uuid primary key default uuid_generate_v7(),
  org_id      uuid not null references organization(id) on delete cascade,
  job_id      uuid references job(id) on delete cascade,
  code        text not null unique check (code ~ '^[a-z0-9]{8,16}$'),
  label       text not null check (char_length(btrim(label)) between 1 and 100),
  source_id   uuid not null references candidate_source(id) on delete restrict,
  campaign    text check (campaign is null or char_length(btrim(campaign)) between 1 and 100),
  -- Visits counted once per browser session, so a refresh is not a visit.
  visits      integer not null default 0 check (visits >= 0),
  created_by  uuid references app_user(id) on delete set null,
  created_at  timestamptz not null default now(),
  retired_at  timestamptz
);

create index on tracking_link (org_id, job_id);

alter table tracking_link enable row level security;
create policy tenant_isolation on tracking_link using (org_id = current_org_id());
create policy tracking_link_read on tracking_link as restrictive for select
  using (job_id is null or can_view_job(job_id));
create policy tracking_link_insert on tracking_link as restrictive for insert
  with check (
    case when job_id is null then can_manage_careers_links() else can_manage_job(job_id) end
    and exists (select 1 from candidate_source cs
                 where cs.id = source_id and cs.org_id = tracking_link.org_id));
create policy tracking_link_update on tracking_link as restrictive for update
  using (case when job_id is null then can_manage_careers_links() else can_manage_job(job_id) end);
grant select, insert on tracking_link to ats_app;
grant update (label, campaign, retired_at) on tracking_link to ats_app;

-- A visit has no person behind it, so the audit trigger passes over it.
create trigger product_audit after insert or update on tracking_link
  for each row execute function audit_product_change();

-- A visitor followed a link. Public, so it can only ever add one to a counter
-- of a link that exists in this organization.
create or replace function careers_track_visit(p_org uuid, p_code text)
returns void
language plpgsql security definer set search_path = public, pg_temp as $$
begin
  update tracking_link l
     set visits = l.visits + 1
   where l.org_id = p_org and l.code = lower(p_code);
end $$;

revoke all on function careers_track_visit(uuid, text) from public;
grant execute on function careers_track_visit(uuid, text) to ats_app;

-- ---------------------------------------------------------------------------
-- Attribution
-- ---------------------------------------------------------------------------

create table application_attribution (
  application_id   uuid primary key references application(id) on delete cascade,
  org_id           uuid not null references organization(id) on delete cascade,
  -- Copied from the application so the read policy is one planned call per
  -- row rather than a lookup.
  job_id           uuid not null references job(id) on delete cascade,
  tracking_link_id uuid references tracking_link(id) on delete set null,
  utm_source       text check (char_length(utm_source) <= 100),
  utm_medium       text check (char_length(utm_medium) <= 100),
  utm_campaign     text check (char_length(utm_campaign) <= 100),
  utm_content      text check (char_length(utm_content) <= 100),
  utm_term         text check (char_length(utm_term) <= 100),
  -- The host only, such as "www.linkedin.com".
  referrer_host    text check (char_length(referrer_host) <= 253),
  created_at       timestamptz not null default now()
);

create index on application_attribution (org_id, tracking_link_id);

alter table application_attribution enable row level security;
create policy tenant_isolation on application_attribution using (org_id = current_org_id());
create policy application_attribution_read on application_attribution as restrictive for select
  using (can_view_job(job_id));
grant select on application_attribution to ats_app;

-- Record how an application arrived, in the transaction that created it.
--
-- Precedence: a tracking link the team made, then a board recognised by the
-- caller from the campaign tags or the referring host, then whatever
-- careers_apply already set. Only an application created in this very
-- transaction is touched: applying again to a role someone is already in must
-- not rewrite where they first came from. The candidate's own source follows
-- only when the candidate was also created here.
create or replace function careers_attribute(
  p_org           uuid,
  p_application   uuid,
  p_code          text,
  p_board         text,
  p_utm_source    text,
  p_utm_medium    text,
  p_utm_campaign  text,
  p_utm_content   text,
  p_utm_term      text,
  p_referrer_host text
) returns text
language plpgsql security definer set search_path = public, pg_temp as $$
declare
  v_app    application%rowtype;
  v_link   uuid;
  v_source uuid;
begin
  select * into v_app from application a where a.id = p_application and a.org_id = p_org;
  if not found then
    raise exception 'No such application' using errcode = 'no_data_found';
  end if;
  if v_app.created_at <> now() then
    return (select cs.name from candidate_source cs where cs.id = v_app.source_id);
  end if;

  if p_code is not null then
    select l.id, l.source_id into v_link, v_source
      from tracking_link l
     where l.org_id = p_org and l.code = lower(p_code);
  end if;
  if v_source is null and p_board is not null then
    v_source := job_board_source(p_org, p_board);
  end if;

  if v_link is not null or p_utm_source is not null or p_utm_medium is not null
     or p_utm_campaign is not null or p_utm_content is not null or p_utm_term is not null
     or p_referrer_host is not null then
    insert into application_attribution (application_id, org_id, job_id, tracking_link_id,
                                         utm_source, utm_medium, utm_campaign, utm_content,
                                         utm_term, referrer_host)
    values (p_application, p_org, v_app.job_id, v_link,
            left(p_utm_source, 100), left(p_utm_medium, 100), left(p_utm_campaign, 100),
            left(p_utm_content, 100), left(p_utm_term, 100), left(lower(p_referrer_host), 253))
    on conflict (application_id) do nothing;
  end if;

  if v_source is not null then
    update application a set source_id = v_source where a.id = p_application;
    update candidate c set source_id = v_source
     where c.id = v_app.candidate_id and c.created_at = now();
  end if;

  return (select cs.name from candidate_source cs where cs.id = coalesce(v_source, v_app.source_id));
end $$;

revoke all on function careers_attribute(uuid, uuid, text, text, text, text, text, text, text, text)
  from public;
grant execute on function careers_attribute(uuid, uuid, text, text, text, text, text, text, text, text)
  to ats_app;
