-- 0073_careers_site_design.sql
-- The careers site beyond a logo, a colour and an intro (0058): a headline and
-- banner image, content sections an administrator writes and orders, a look
-- (font, theme, button shape, how roles are listed), and the links and search
-- details a public page needs, including a domain of the organization's own.
--
-- Everything here is shown publicly, like 0058. It is only ever served where
-- the organization's name already is: a careers site that careers_organization
-- finds, or an image asked for by its identifier.
--
-- Images are uploaded rather than hot-linked, so a candidate's browser never
-- asks a third party for them. They are kept like documents: the bytes in
-- storage under a content key, a row here saying what they are.

create table careers_asset (
  id              uuid primary key default uuid_generate_v7(),
  org_id          uuid not null references organization(id) on delete cascade,
  storage_key     text not null check (length(storage_key) between 1 and 500),
  -- Raster images only. An SVG is a document that can carry script, and these
  -- are served from the application's own origin.
  content_type    text not null check (content_type in ('image/png', 'image/jpeg', 'image/webp')),
  byte_size       integer not null check (byte_size between 1 and 5242880),
  width           integer not null check (width between 1 and 12000),
  height          integer not null check (height between 1 and 12000),
  checksum_sha256 text not null check (checksum_sha256 ~ '^[0-9a-f]{64}$'),
  uploaded_by     uuid references app_user(id) on delete set null,
  created_at      timestamptz not null default now(),
  unique (org_id, id)
);

alter table careers_asset enable row level security;
alter table careers_asset force row level security;
create policy tenant_isolation on careers_asset
  using (org_id = current_org_id()) with check (org_id = current_org_id());
create policy careers_asset_admin_insert on careers_asset as restrictive
  for insert with check (is_org_admin());
create policy careers_asset_admin_delete on careers_asset as restrictive
  for delete using (is_org_admin());
grant select, insert, delete on careers_asset to ats_app;

create table careers_site (
  id                 uuid primary key default uuid_generate_v7(),
  org_id             uuid not null unique references organization(id) on delete cascade,
  headline           text check (char_length(headline) <= 120),
  -- An uploaded logo wins over organization.logo_url, the link from 0058.
  logo_image_id      uuid,
  hero_image_id      uuid,
  share_image_id     uuid,
  -- Decoration only: rules, quote marks, the band behind the headline. The
  -- brand colour from 0058 stays the one used on buttons and links.
  accent_color       text check (accent_color ~ '^#[0-9a-f]{6}$'),
  -- Fonts already on the visitor's device, so no font service learns who is
  -- looking at the jobs. The web app maps each name to a font stack.
  font               text not null default 'system'
                     check (font in ('system', 'serif', 'humanist', 'geometric', 'rounded')),
  theme              text not null default 'light' check (theme in ('light', 'dark', 'auto')),
  button_shape       text not null default 'rounded' check (button_shape in ('rounded', 'pill', 'square')),
  job_layout         text not null default 'cards' check (job_layout in ('cards', 'list', 'grid')),
  website_url        text check (website_url ~ '^https://[^\s]+$' and char_length(website_url) <= 500),
  -- {"linkedin": "https://...", ...}: the keys the web app knows how to label.
  social_links       jsonb not null default '{}' check (jsonb_typeof(social_links) = 'object'),
  footer_text        text check (char_length(footer_text) <= 500),
  meta_title         text check (char_length(meta_title) <= 70),
  meta_description   text check (char_length(meta_description) <= 200),
  -- A host name like jobs.example.com. It serves the site only once proven by
  -- a DNS TXT record, as SSO domains are (0060); until then any organization
  -- may name it, so nobody can hold a domain hostage by claiming it first.
  custom_domain      citext check (custom_domain ~ '^([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$'
                                   and char_length(custom_domain) <= 253),
  domain_token       text check (domain_token ~ '^[A-Za-z0-9_-]{16,64}$'),
  domain_verified_at timestamptz,
  updated_by         uuid references app_user(id) on delete set null,
  created_at         timestamptz not null default now(),
  updated_at         timestamptz not null default now(),
  -- The organization's own images only. Removing one clears just the column.
  foreign key (org_id, logo_image_id) references careers_asset(org_id, id) on delete set null (logo_image_id),
  foreign key (org_id, hero_image_id) references careers_asset(org_id, id) on delete set null (hero_image_id),
  foreign key (org_id, share_image_id) references careers_asset(org_id, id) on delete set null (share_image_id),
  constraint careers_site_domain_token check (custom_domain is null or domain_token is not null),
  constraint careers_site_domain_verified check (domain_verified_at is null or custom_domain is not null)
);

create unique index careers_site_verified_domain on careers_site (custom_domain)
  where domain_verified_at is not null;

create trigger careers_site_updated_at before update on careers_site
  for each row execute function set_updated_at();
create trigger product_audit after insert or update on careers_site
  for each row execute function audit_product_change();

alter table careers_site enable row level security;
alter table careers_site force row level security;
create policy tenant_isolation on careers_site
  using (org_id = current_org_id()) with check (org_id = current_org_id());
create policy careers_site_admin_insert on careers_site as restrictive
  for insert with check (is_org_admin());
create policy careers_site_admin_update on careers_site as restrictive
  for update using (is_org_admin()) with check (is_org_admin());
grant select, insert, update on careers_site to ats_app;

-- What the careers page says about the organization, in the order the page
-- shows it. 'jobs' is where the list of open roles goes: it has no content of
-- its own, there is at most one, and without one the roles come first.
create table careers_section (
  id         uuid primary key default uuid_generate_v7(),
  org_id     uuid not null references organization(id) on delete cascade,
  kind       text not null
             check (kind in ('jobs', 'about', 'benefits', 'values', 'team', 'testimonials', 'faq', 'text')),
  title      text not null check (char_length(title) between 1 and 120),
  -- The posting subset of Markdown (web/src/formatting.tsx).
  body_md    text check (char_length(body_md) <= 5000),
  -- Benefits, values, people, quotes or questions, depending on the kind.
  -- Their shape is checked by the application; here only that it is a short list.
  items      jsonb not null default '[]'
             check (jsonb_typeof(items) = 'array' and jsonb_array_length(items) <= 24),
  position   integer not null check (position between 0 and 49),
  is_visible boolean not null default true,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique (org_id, position)
);

create unique index careers_section_one_jobs on careers_section (org_id) where kind = 'jobs';

create trigger careers_section_updated_at before update on careers_section
  for each row execute function set_updated_at();

alter table careers_section enable row level security;
alter table careers_section force row level security;
create policy tenant_isolation on careers_section
  using (org_id = current_org_id()) with check (org_id = current_org_id());
create policy careers_section_admin_insert on careers_section as restrictive
  for insert with check (is_org_admin());
create policy careers_section_admin_update on careers_section as restrictive
  for update using (is_org_admin()) with check (is_org_admin());
create policy careers_section_admin_delete on careers_section as restrictive
  for delete using (is_org_admin());
grant select, insert, update, delete on careers_section to ats_app;

-- Where a careers image lives, for the public request that names it. There is
-- no session and no slug in that request, only the image's identifier.
create function careers_asset_location(p_id uuid)
returns table (org_id uuid, storage_key text, content_type text, checksum_sha256 text)
language sql stable security definer set search_path = public, pg_temp as $$
  select a.org_id, a.storage_key, a.content_type, a.checksum_sha256
    from careers_asset a where a.id = p_id;
$$;

revoke all on function careers_asset_location(uuid) from public;
grant execute on function careers_asset_location(uuid) to ats_app;

-- The careers site a verified domain belongs to, for a request arriving with
-- that host name.
create function careers_slug_for_domain(p_domain citext)
returns citext
language sql stable security definer set search_path = public, pg_temp as $$
  select o.slug from careers_site s join organization o on o.id = s.org_id
   where s.custom_domain = p_domain and s.domain_verified_at is not null;
$$;

revoke all on function careers_slug_for_domain(citext) from public;
grant execute on function careers_slug_for_domain(citext) to ats_app;
