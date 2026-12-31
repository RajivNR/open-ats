-- A provider can assert identities only for its verified domains. Linking an
-- existing global account requires an existing membership in that tenant.
alter function sso_provision_user(uuid,text,citext,text) rename to sso_provision_verified_user;
revoke all on function sso_provision_verified_user(uuid,text,citext,text) from public, ats_app;
create function sso_provision_user(p_provider uuid, p_subject text, p_email citext, p_name text)
returns uuid language plpgsql security definer set search_path = public, pg_temp as $$
declare v_org uuid; v_user uuid;
begin
 select org_id into v_org from identity_provider where id=p_provider and is_active;
 if v_org is null or not exists (
   select 1 from sso_domain where identity_provider_id=p_provider and org_id=v_org
     and domain=split_part(p_email::text,'@',2) and verified_at is not null
 ) then raise exception 'Identity email is outside the verified provider domains'; end if;
 select id into v_user from app_user where email=p_email;
 if v_user is not null and not exists (
   select 1 from membership where user_id=v_user and org_id=v_org and is_active
 ) then raise exception 'Existing account must be invited to this organization before linking'; end if;
 return sso_provision_verified_user(p_provider,p_subject,p_email,p_name);
end $$;
revoke all on function sso_provision_user(uuid,text,citext,text) from public;
grant execute on function sso_provision_user(uuid,text,citext,text) to ats_app;
