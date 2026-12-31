-- The public login path can resolve only active SAML providers.
create function saml_provider_settings(p_provider uuid)
 returns table(entity_id text,sso_url text,x509_cert text)
 language sql stable security definer set search_path=public,pg_temp as $$
 select p.entity_id,p.sso_url,p.x509_cert from identity_provider p
 where p.id=p_provider and p.protocol='saml' and p.is_active;
$$;
revoke all on function saml_provider_settings(uuid) from public;
grant execute on function saml_provider_settings(uuid) to ats_app;
