-- Return no profile data when a matching address belongs to a hidden candidate.
create function candidate_email_in_use(p_email text, p_except uuid) returns boolean
language sql stable security definer set search_path=public,pg_temp as $$
 select exists(select 1 from candidate_email e where e.org_id=current_org_id()
   and e.email=p_email and (p_except is null or e.candidate_id<>p_except))
 and exists(select 1 from membership where org_id=current_org_id()
   and user_id=current_user_id() and is_active);
$$;
revoke all on function candidate_email_in_use(text,uuid) from public;
grant execute on function candidate_email_in_use(text,uuid) to ats_app;
