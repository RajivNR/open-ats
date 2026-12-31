-- 0058_careers_branding.sql
-- How an organization presents itself on its careers site: a short intro, a
-- brand colour and a logo.
--
-- All three are public by nature. They are only ever served where the
-- organization's name already is: a careers site with at least one open,
-- published role (careers_organization keeps that rule).
--
-- The logo is a link to an image the organization hosts, and only over https,
-- so a careers page never mixes insecure content. The colour is a plain hex
-- value; the site checks it has enough contrast before using it for text.

alter table organization
  add column careers_intro text check (char_length(careers_intro) <= 1000),
  add column brand_color text check (brand_color ~ '^#[0-9a-fA-F]{6}$'),
  add column logo_url text check (logo_url ~ '^https://[^\s]+$' and char_length(logo_url) <= 500);

-- The return type grows, which create or replace cannot do.
drop function careers_organization(citext);

create function careers_organization(p_slug citext)
returns table(
  org_id uuid, name text, slug citext,
  careers_intro text, brand_color text, logo_url text
)
language sql stable security definer set search_path = public, pg_temp as $$
  select o.id, o.name, o.slug, o.careers_intro, o.brand_color, o.logo_url
    from organization o
   where o.slug = p_slug
     and exists (
       select 1 from job j
         join job_posting p on p.job_id = j.id
         join posting_channel ch on ch.id = p.channel_id
        where j.org_id = o.id and j.status = 'open' and not j.is_confidential
          and p.status = 'published' and ch.kind = 'careers_site' and ch.is_active
     );
$$;

revoke all on function careers_organization(citext) from public;
grant execute on function careers_organization(citext) to ats_app;
