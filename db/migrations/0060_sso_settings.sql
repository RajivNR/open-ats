-- 0060_sso_settings.sql
-- Let owners and administrators manage single sign-on from Settings.
--
-- Until now the application role could not touch identity_provider or
-- sso_domain at all: sign-in reads them only through SECURITY DEFINER
-- functions (0014), and providers were set up directly in the database. The
-- settings screen needs to read and change them, so the role gets the
-- privileges, and a restrictive policy keeps them to owners and administrators
-- on top of the existing tenant isolation. Sign-in is unaffected; it still
-- goes through the definer functions.
--
-- Changes are audited like other records: which fields changed, never their
-- values, so a new client secret is recorded as "client_secret changed".

grant select, insert, update, delete on identity_provider, sso_domain to ats_app;

create policy sso_admin_only on identity_provider as restrictive
  for all using (is_org_admin()) with check (is_org_admin());
create policy sso_admin_only on sso_domain as restrictive
  for all using (is_org_admin()) with check (is_org_admin());

create trigger product_audit after insert or update or delete on identity_provider
  for each row execute function audit_product_change();
create trigger product_audit after insert or update or delete on sso_domain
  for each row execute function audit_product_change();
