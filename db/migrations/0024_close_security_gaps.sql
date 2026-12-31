-- Related records must carry the same permissions as their job or candidate.
-- Use a non-recursive lookup for public eligibility: job and posting RLS both use it.
create function is_public_job(p_job uuid) returns boolean
language sql stable security definer set search_path=public,pg_temp as $$
 select exists (
   select 1 from job j join job_posting p on p.job_id=j.id
   join posting_channel ch on ch.id=p.channel_id
   where j.id=p_job and j.org_id=current_org_id() and j.status='open'
     and not j.is_confidential and p.status='published'
     and ch.kind='careers_site' and ch.is_active
 );
$$;
revoke all on function is_public_job(uuid) from public;
grant execute on function is_public_job(uuid) to ats_app;

alter policy job_access on job using (
 can_view_job(id) or (current_user_id() is null and is_public_job(id)) or
 (created_by=current_user_id() and exists (
   select 1 from membership where org_id=current_org_id() and user_id=current_user_id()
     and is_active and role in ('owner','admin','recruiter','hiring_manager')
 ))
);
create policy job_create on job as restrictive for insert with check (
 created_by=current_user_id() and exists (
   select 1 from membership where org_id=current_org_id() and user_id=current_user_id()
     and is_active and role in ('owner','admin','recruiter')
 )
);
create policy candidate_create on candidate as restrictive for insert with check (
 created_by=current_user_id() and exists (
   select 1 from membership where org_id=current_org_id() and user_id=current_user_id()
     and is_active and role in ('owner','admin','recruiter')
 )
);
alter policy candidate_read on candidate using (
 can_access_candidate(id) or (created_by=current_user_id() and exists (
   select 1 from membership where org_id=current_org_id() and user_id=current_user_id()
     and is_active and role in ('owner','admin','recruiter')
 ))
);

do $$ declare t text; begin
 foreach t in array array['job_stage','job_location','job_posting','job_team_member'] loop
   execute format('create policy related_job_read on %I as restrictive for select using
     (can_view_job(job_id) or (current_user_id() is null and is_public_job(job_id)))', t);
   execute format('create policy related_job_insert on %I as restrictive for insert
     with check (can_manage_job(job_id))', t);
   execute format('create policy related_job_update on %I as restrictive for update
     using (can_manage_job(job_id)) with check (can_manage_job(job_id))', t);
   execute format('create policy related_job_delete on %I as restrictive for delete
     using (can_manage_job(job_id))', t);
 end loop;
 foreach t in array array['candidate_email','candidate_phone','candidate_link',
   'candidate_work_experience','candidate_education','candidate_skill','candidate_tag'] loop
   execute format('create policy profile_read on %I as restrictive for select
     using (can_access_candidate(candidate_id))', t);
   execute format('create policy profile_insert on %I as restrictive for insert
     with check (can_access_candidate(candidate_id,true))', t);
   execute format('create policy profile_update on %I as restrictive for update
     using (can_access_candidate(candidate_id,true))
     with check (can_access_candidate(candidate_id,true))', t);
   execute format('create policy profile_delete on %I as restrictive for delete
     using (can_access_candidate(candidate_id,true))', t);
 end loop;
end $$;

create function can_access_document(p_document uuid, p_write boolean default false)
returns boolean language sql stable security definer set search_path=public,pg_temp as $$
 select exists(select 1 from document d where d.id=p_document and d.org_id=current_org_id()
   and (
     (d.candidate_id is not null and can_access_candidate(d.candidate_id,p_write)) or
     (d.application_id is not null and exists(select 1 from application a
       where a.id=d.application_id and case when p_write then can_manage_job(a.job_id)
       else can_view_job(a.job_id) end)) or
     (d.candidate_id is null and d.application_id is null and current_user_id() is null)
   ));
$$;
revoke all on function can_access_document(uuid,boolean) from public;
grant execute on function can_access_document(uuid,boolean) to ats_app;
create policy document_read on document as restrictive for select
 using (
   (candidate_id is not null and can_access_candidate(candidate_id)) or
   (application_id is not null and exists(select 1 from application a
     where a.id=application_id and can_view_job(a.job_id))) or
   (candidate_id is null and application_id is null and current_user_id() is null)
 );
create policy document_insert on document as restrictive for insert with check (
 (candidate_id is not null and can_access_candidate(candidate_id,true)) or
 (application_id is not null and exists(select 1 from application a
   where a.id=application_id and can_manage_job(a.job_id))) or
 (candidate_id is null and application_id is null and current_user_id() is null)
);
create policy document_update on document as restrictive for update
 using (can_access_document(id,true)) with check (
   (candidate_id is not null and can_access_candidate(candidate_id,true)) or
   (candidate_id is null and application_id is null and current_user_id() is null)
 );
create policy document_delete on document as restrictive for delete
 using (can_access_document(id,true));
create policy parse_read on resume_parse as restrictive for select
 using (can_access_document(document_id));
create policy parse_insert on resume_parse as restrictive for insert
 with check (can_access_document(document_id,true));
create policy parse_update on resume_parse as restrictive for update
 using (can_access_document(document_id,true)) with check (can_access_document(document_id,true));
create policy parse_delete on resume_parse as restrictive for delete
 using (can_access_document(document_id,true));
create policy stage_history_read on application_stage_entry as restrictive for select
 using (exists(select 1 from application a where a.id=application_id and can_view_job(a.job_id)));

-- Cached state and ownership cannot be fabricated when an application is inserted or moved.
create or replace function protect_application_projection() returns trigger language plpgsql as $$
begin
 if tg_op='INSERT' then
   if new.status <> 'active' or new.current_stage_id is not null or new.closed_at is not null then
     raise exception 'Application state must be changed through a decision'
       using errcode='restrict_violation';
   end if;
 elsif (new.org_id,new.candidate_id,new.job_id) is distinct from
       (old.org_id,old.candidate_id,old.job_id) then
   raise exception 'Application ownership cannot be changed' using errcode='restrict_violation';
 elsif pg_trigger_depth()<2 and
   (new.status,new.current_stage_id,new.closed_at) is distinct from
   (old.status,old.current_stage_id,old.closed_at) then
   raise exception 'Application state must be changed through a decision'
     using errcode='restrict_violation';
 end if;
 return new;
end $$;
create trigger application_projection_insert before insert on application
 for each row execute function protect_application_projection();

create function protect_stage_projection() returns trigger language plpgsql as $$
begin
 if pg_trigger_depth()<2 then
   raise exception 'Stage history must be changed through a decision' using errcode='restrict_violation';
 end if;
 return new;
end $$;
create trigger stage_projection_guard before insert or update on application_stage_entry
 for each row execute function protect_stage_projection();

-- Runs after decision_00_validate has locked the application and resolved its source stage.
create function validate_transition() returns trigger language plpgsql as $$
declare a application; s job_stage;
begin
 select * into a from application where id=new.application_id;
 if new.to_stage_id is not null then
   select * into s from job_stage where id=new.to_stage_id;
 end if;
 if new.decision_type='apply' and exists(select 1 from decision where application_id=a.id) then
   raise exception 'This application already has an initial decision' using errcode='restrict_violation';
 end if;
 if new.decision_type='advance' and (a.status<>'active' or new.to_stage_id=a.current_stage_id) then
   raise exception 'Advance needs an active application and a different stage'
     using errcode='restrict_violation';
 end if;
 if new.decision_type='hire' and (new.to_stage_id is null or s.kind<>'hired') then
   raise exception 'Hire needs a hired stage' using errcode='restrict_violation';
 end if;
 if new.decision_type in ('apply','advance','reopen','resume') and s.is_terminal then
   raise exception 'An active application needs a nonterminal stage' using errcode='restrict_violation';
 end if;
 if new.decision_type in ('resume','reopen') and new.to_stage_id is null then
   raise exception 'This decision needs a target stage' using errcode='restrict_violation';
 end if;
 if (new.decision_type='resume' and a.status<>'on_hold') or
    (new.decision_type='hold' and a.status<>'active') then
   raise exception 'Invalid hold or resume transition' using errcode='restrict_violation';
 end if;
 if new.decision_type in ('reject','withdraw','hold','offer_decline') and new.to_stage_id is not null then
   raise exception 'This disposition cannot also change stage' using errcode='restrict_violation';
 end if;
 return new;
end $$;
create trigger decision_01_transition before insert on decision
 for each row execute function validate_transition();

-- A provider subject is the identity; it must not gain access through somebody else's email.
create or replace function sso_provision_user(p_provider uuid,p_subject text,p_email citext,p_name text)
returns uuid language plpgsql security definer set search_path=public,pg_temp as $$
declare v_org uuid; v_user uuid; v_email_user uuid;
begin
 select org_id into v_org from identity_provider where id=p_provider and is_active;
 if v_org is null or nullif(trim(p_subject),'') is null or not exists (
   select 1 from sso_domain where identity_provider_id=p_provider and org_id=v_org
     and domain=split_part(p_email::text,'@',2) and verified_at is not null
 ) then raise exception 'Identity email is outside the verified provider domains'
   using errcode='restrict_violation'; end if;
 perform pg_advisory_xact_lock(hashtextextended('sso:' || p_provider::text || ':' || p_subject,0));
 perform pg_advisory_xact_lock(hashtextextended('sso-email:' || lower(p_email::text),0));
 select user_id into v_user from user_credential
   where provider=p_provider::text and provider_subject=p_subject and kind='oidc';
 select id into v_email_user from app_user where email=p_email;
 if v_user is not null and v_email_user is not null and v_user<>v_email_user then
   raise exception 'Identity email belongs to another account' using errcode='restrict_violation';
 end if;
 v_user:=coalesce(v_user,v_email_user);
 if v_user is not null and (not exists(select 1 from app_user where id=v_user and is_active)
   or not exists(select 1 from membership where user_id=v_user and org_id=v_org and is_active)) then
   raise exception 'Existing account must be invited to this organization before linking'
     using errcode='restrict_violation';
 end if;
 return sso_provision_verified_user(p_provider,p_subject,p_email,p_name);
end $$;

create or replace function careers_organization(p_slug citext)
returns table(org_id uuid,name text,slug citext)
language sql stable security definer set search_path=public,pg_temp as $$
 select o.id,o.name,o.slug from organization o where o.slug=p_slug and exists (
   select 1 from job j join job_posting p on p.job_id=j.id
   join posting_channel ch on ch.id=p.channel_id
   where j.org_id=o.id and j.status='open' and not j.is_confidential
     and p.status='published' and ch.kind='careers_site' and ch.is_active
 );
$$;

-- Complete the public profile using the already validated ParsedResume, keeping
-- submitted contact details authoritative and preserving a single parse/run log.
alter function careers_adopt_profile(text,uuid) rename to careers_adopt_profile_base;
revoke all on function careers_adopt_profile_base(text,uuid) from public,ats_app;
create function careers_adopt_profile(p_token text,p_application uuid) returns void
language plpgsql security definer set search_path=public,pg_temp as $$
declare d careers_draft; c uuid; o uuid; value jsonb; pos integer; parsed_id uuid;
begin
 select a.candidate_id,a.org_id into c,o from application a where a.id=p_application;
 if o is distinct from current_org_id() then
   raise exception 'Upload is outside this organization' using errcode='restrict_violation';
 end if;
 perform 1 from candidate where id=c for update;
 perform careers_adopt_profile_base(p_token,p_application);
 select * into d from careers_draft where token=p_token;
 select id into parsed_id from resume_parse where document_id=d.document_id and is_current;
 update candidate set preferred_name=coalesce(preferred_name,d.parsed->>'preferred_name') where id=c;
 for value in select jsonb_array_elements(coalesce(d.parsed->'links','[]')) loop
   if nullif(trim(value->>'url'),'') is not null then
     insert into candidate_link(org_id,candidate_id,kind,url)
       values(o,c,case when value->>'kind' in ('linkedin','github','portfolio','website')
         then (value->>'kind')::link_kind else 'other'::link_kind end,value->>'url')
       on conflict(candidate_id,url) do nothing;
   end if;
 end loop;
 pos:=0;
 for value in select jsonb_array_elements(coalesce(d.parsed->'education','[]')) loop
   update candidate_education set grade=value->>'grade'
     where candidate_id=c and source_parse_id=parsed_id and position=pos
       and source='parsed' and confirmed_at is null;
   pos:=pos+1;
 end loop;
end $$;
revoke all on function careers_adopt_profile(text,uuid) from public;
grant execute on function careers_adopt_profile(text,uuid) to ats_app;
