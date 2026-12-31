-- 0135_careers_sitemap.sql
-- The public careers pages, for /sitemap.xml: each organization's careers
-- list and its jobs that are open, not confidential and published to the
-- careers site (the same rule as careers_job_is_public). Nothing else: no
-- organization without a public job, nothing private.

create function careers_sitemap(p_slug text default null)
returns table (slug text, job_id uuid, updated_at timestamptz, domain text)
language plpgsql stable security definer set search_path = public, pg_temp as $$
begin
  return query
    select o.slug::text, j.id, greatest(j.updated_at, p.updated_at),
           case when cs.domain_verified_at is not null then cs.custom_domain::text end
      from job j
      join organization o on o.id = j.org_id
      join job_posting p on p.job_id = j.id
      join posting_channel ch on ch.id = p.channel_id
      left join careers_site cs on cs.org_id = o.id
     where j.status = 'open' and not j.is_confidential
       and p.status = 'published' and ch.kind = 'careers_site' and ch.is_active
       and (p_slug is null or o.slug = p_slug)
     order by o.slug, j.id
     limit 50000;
end $$;
revoke all on function careers_sitemap(text) from public;
grant execute on function careers_sitemap(text) to ats_app;
