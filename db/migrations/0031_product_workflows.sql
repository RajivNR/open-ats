-- Compensation is visible only to people managing the requisition.
create function is_org_admin() returns boolean language sql stable security definer
set search_path=public,pg_temp as $$
 select exists(select 1 from membership where org_id=current_org_id()
   and user_id=current_user_id() and is_active and role in ('owner','admin'));
$$;
revoke all on function is_org_admin() from public;
grant execute on function is_org_admin() to ats_app;

create policy offer_scope on offer as restrictive using (
 exists(select 1 from application a where a.id=offer.application_id and can_manage_job(a.job_id))
) with check (
 exists(select 1 from application a where a.id=offer.application_id and can_manage_job(a.job_id))
);
revoke delete on offer from ats_app;
alter table offer add constraint offer_nonnegative check (
 (base_salary is null or base_salary >= 0) and (bonus is null or bonus >= 0));
alter table offer add constraint offer_currency_shape check (currency is null or currency ~ '^[A-Z]{3}$');

-- Audit records carry identifiers and changed field names, never copied PII.
create function audit_product_change() returns trigger language plpgsql security definer
set search_path=public,pg_temp as $$
declare v jsonb; v_old jsonb; fields jsonb;
begin
 if current_user_id() is null then return coalesce(new,old); end if;
 v := to_jsonb(coalesce(new,old));
 v_old := case when tg_op='UPDATE' then to_jsonb(old) else '{}'::jsonb end;
 select jsonb_agg(key) into fields from jsonb_each(v)
 where value is distinct from v_old->key and key not in ('search_document','updated_at');
 insert into audit_log(org_id,actor_kind,actor_user_id,action,entity_type,entity_id,after)
 values((v->>'org_id')::uuid,'user',current_user_id(),lower(tg_op),tg_table_name,
   (v->>'id')::uuid,jsonb_build_object('fields',fields));
 return coalesce(new,old);
end $$;
revoke all on function audit_product_change() from public;
do $$ declare t text; begin
 foreach t in array array['candidate','application','offer','interview','scorecard',
   'message','note','job','membership','dsr_request','retention_policy','consent_record'] loop
   execute format('create trigger product_audit after insert or update on %I
     for each row execute function audit_product_change()',t);
 end loop;
end $$;
create policy audit_admin_read on audit_log as restrictive for select using(is_org_admin());
revoke insert,update,delete on audit_log, audit_log_default from ats_app;

-- These resources can be read by members but configured only by administrators.
do $$ declare t text; begin
 foreach t in array array['department','location','candidate_source','reason_code',
   'email_template','scorecard_template','scorecard_attribute','retention_policy'] loop
   execute format('create policy admin_insert on %I as restrictive for insert with check(is_org_admin())',t);
   execute format('create policy admin_update on %I as restrictive for update using(is_org_admin()) with check(is_org_admin())',t);
   execute format('create policy admin_delete on %I as restrictive for delete using(is_org_admin())',t);
 end loop;
end $$;
create policy dsr_admin on dsr_request as restrictive using(is_org_admin()) with check(is_org_admin());
create policy organization_admin_update on organization as restrictive for update
 using(is_org_admin()) with check(is_org_admin());
