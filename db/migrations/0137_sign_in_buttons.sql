-- 0137_sign_in_buttons.sql
-- The sign-in page can offer "Continue with Google" or "Continue with
-- Microsoft" before anyone types an address. Naming a company's identity
-- provider to a stranger is only acceptable where there is nothing to tell
-- apart: an install with a single organization. Where several organizations
-- share an install this returns nothing, and people are routed by their email
-- address as before.
--
-- Only providers that are switched on and have a verified domain are listed,
-- the same ones an address can already be routed to. No secret leaves here.

create function sso_sign_in_options()
returns table (
  provider_id uuid,
  name        text,
  protocol    sso_protocol,
  issuer      text,
  sso_url     text
)
language sql stable security definer set search_path = public, pg_temp as $$
  select p.id, p.name, p.protocol, p.issuer, p.sso_url
    from identity_provider p
   where p.is_active
     and (select count(*) from organization) = 1
     and exists (
       select 1 from sso_domain d
        where d.identity_provider_id = p.id and d.verified_at is not null
     )
   order by p.name, p.id
   limit 4;
$$;

revoke all on function sso_sign_in_options() from public;
grant execute on function sso_sign_in_options() to ats_app;
