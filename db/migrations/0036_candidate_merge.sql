-- Consolidation keeps original application ownership and decision history.
-- A canonical profile includes its aliases; old candidate links still resolve.
create unique index candidate_merge_one_destination on candidate_merge(loser_id);
create policy merge_admin_write on candidate_merge as restrictive for insert with check(is_org_admin());
create policy merge_admin_update on candidate_merge as restrictive for update using(is_org_admin()) with check(is_org_admin());

create function canonical_candidate(p_candidate uuid) returns uuid language sql stable
security definer set search_path=public,pg_temp as $$
 select coalesce((select winner_id from candidate_merge where loser_id=p_candidate
   and org_id=current_org_id()),p_candidate);
$$;
create function candidate_family(p_candidate uuid) returns uuid[] language sql stable
security definer set search_path=public,pg_temp as $$
 select array[canonical_candidate(p_candidate)] || array(select loser_id from candidate_merge
   where winner_id=canonical_candidate(p_candidate) and org_id=current_org_id());
$$;
revoke all on function canonical_candidate(uuid),candidate_family(uuid) from public;
grant execute on function canonical_candidate(uuid),candidate_family(uuid) to ats_app;

create or replace function can_access_candidate(p_candidate uuid,p_write boolean default false)
returns boolean language sql stable security definer set search_path=public,pg_temp as $$
 select exists(select 1 from candidate c join membership m on m.org_id=c.org_id
 where c.id=any(candidate_family(p_candidate)) and c.org_id=current_org_id()
 and m.user_id=current_user_id() and m.is_active and (
 m.role in ('owner','admin') or (m.role='recruiter' and c.created_by=m.user_id) or exists(
 select 1 from application a where a.candidate_id=c.id
 and case when p_write then can_manage_job(a.job_id) else can_view_job(a.job_id) end)));
$$;

create function merge_candidates(p_winner uuid,p_loser uuid) returns uuid
language plpgsql security definer set search_path=public,pg_temp as $$
declare w candidate; l candidate;
begin
 if not is_org_admin() then raise exception 'Administrator access required' using errcode='insufficient_privilege'; end if;
 perform 1 from candidate where id in (p_winner,p_loser) order by id for update;
 select * into w from candidate where id=p_winner and org_id=current_org_id() and redacted_at is null;
 if not found then raise exception 'No accessible destination' using errcode='restrict_violation'; end if;
 select * into l from candidate where id=p_loser and org_id=current_org_id() and redacted_at is null;
 if not found or p_winner=p_loser then raise exception 'Choose two distinct candidates' using errcode='restrict_violation'; end if;
 if exists(select 1 from candidate_merge where loser_id in(p_winner,p_loser) or winner_id=p_loser) then
   raise exception 'Choose a canonical destination and an unmerged source' using errcode='restrict_violation';
 end if;
 if exists(select 1 from application a join application b on b.job_id=a.job_id
   where a.candidate_id=any(candidate_family(p_winner)) and b.candidate_id=p_loser
     and a.status in ('active','on_hold') and b.status in ('active','on_hold')) then
   raise exception 'Resolve duplicate live applications before merging' using errcode='restrict_violation';
 end if;
 insert into candidate_merge(org_id,winner_id,loser_id,merged_by,loser_snapshot)
 values(current_org_id(),p_winner,p_loser,current_user_id(),to_jsonb(l)-'search_document');
 insert into audit_log(org_id,actor_kind,actor_user_id,action,entity_type,entity_id,after)
 values(current_org_id(),'user',current_user_id(),'merge','candidate',p_winner,jsonb_build_object('alias_id',p_loser));
 return p_winner;
end $$;
revoke all on function merge_candidates(uuid,uuid) from public;
grant execute on function merge_candidates(uuid,uuid) to ats_app;

-- Consent is still append-only and retains its original subject. Latest event
-- across the consolidated identity wins, including any later withdrawal.
create or replace function has_consent(p_candidate uuid,p_purpose consent_purpose)
returns boolean language sql stable as $$
 select coalesce((select granted from consent_record where candidate_id=any(candidate_family(p_candidate))
 and purpose=p_purpose order by occurred_at desc,id desc limit 1),false);
$$;
