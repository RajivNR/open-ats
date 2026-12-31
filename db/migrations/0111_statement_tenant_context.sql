-- Tenant identity is stable during a statement. Evaluate the setting once per
-- statement rather than parsing its UUID for every scanned profile/history row.
-- Only replace the exact standard policy; specialized policies are untouched.
do $$
declare t text;
begin
  for t in select tablename from pg_policies
            where schemaname = 'public' and policyname = 'tenant_isolation'
              and qual = '(org_id = current_org_id())'
              and with_check = '(org_id = current_org_id())'
  loop
    execute format('alter policy tenant_isolation on public.%I
      using (org_id = (select current_org_id()))
      with check (org_id = (select current_org_id()))', t);
  end loop;
end $$;

alter policy candidate_read on candidate using (
  id in (select readable_candidate_ids()) or
  (created_by = (select current_user_id()) and exists (
    select 1 from membership where org_id = (select current_org_id())
     and user_id = (select current_user_id()) and is_active
     and role in ('owner','admin','recruiter')))
);
