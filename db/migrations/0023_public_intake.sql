create table public_upload_limit (
 key text primary key, window_start timestamptz not null, attempts integer not null
);
create function admit_public_upload(p_key text) returns boolean
language plpgsql security definer set search_path=public,pg_temp as $$
declare n integer; begin
 insert into public_upload_limit(key,window_start,attempts)
 values(md5(p_key),date_trunc('minute',now()),1)
 on conflict(key) do update set
 attempts=case when public_upload_limit.window_start=excluded.window_start
 then public_upload_limit.attempts+1 else 1 end, window_start=excluded.window_start
 returning attempts into n;
 return n <= 10;
end $$;
revoke all on function admit_public_upload(text) from public;
grant execute on function admit_public_upload(text) to ats_app;

-- Enforce publication in the database as well as the public HTTP handler.
alter function careers_apply(uuid,uuid,citext,text,text,text,uuid,text,uuid,boolean,inet)
 rename to careers_apply_internal;
revoke all on function careers_apply_internal(uuid,uuid,citext,text,text,text,uuid,text,uuid,boolean,inet)
 from public,ats_app;
create function careers_apply(p_org uuid,p_job uuid,p_email citext,p_first_name text,
 p_last_name text,p_phone text,p_document uuid,p_source text,p_notice uuid,p_talent_pool boolean,p_ip inet)
returns table(out_candidate_id uuid,out_application_id uuid)
language plpgsql security definer set search_path=public,pg_temp as $$
begin
 if not exists(select 1 from job j join job_posting p on p.job_id=j.id
   join posting_channel ch on ch.id=p.channel_id
   where j.id=p_job and j.org_id=p_org and j.status='open' and not j.is_confidential
   and p.status='published' and ch.kind='careers_site' and ch.is_active) then
   raise exception 'That role is not open for public applications';
 end if;
 if p_email::text !~ '^[^[:space:]@]+@[^[:space:]@]+\.[^[:space:]@]+$'
 or nullif(trim(p_first_name),'') is null or nullif(trim(p_last_name),'') is null then
   raise exception 'A name and valid email are required';
 end if;
 -- Serialize identity matching and duplicate submissions for this address.
 perform pg_advisory_xact_lock(hashtextextended(p_org::text || lower(p_email::text),0));
 return query select * from careers_apply_internal(p_org,p_job,p_email,p_first_name,
   p_last_name,p_phone,p_document,p_source,p_notice,p_talent_pool,p_ip);
end $$;
revoke all on function careers_apply(uuid,uuid,citext,text,text,text,uuid,text,uuid,boolean,inet) from public;
grant execute on function careers_apply(uuid,uuid,citext,text,text,text,uuid,text,uuid,boolean,inet) to ats_app;

alter table careers_draft add column adopted_at timestamptz;
create function resume_date(p_text text) returns date language plpgsql immutable as $$
begin
 if p_text ~ '^\d{4}$' then return (p_text || '-01-01')::date; end if;
 if p_text ~ '^\d{4}-\d{1,2}$' then return (p_text || '-01')::date; end if;
 if p_text ~ '^\d{4}-\d{1,2}-\d{1,2}$' then return p_text::date; end if;
 return null;
exception when others then return null;
end $$;

create function careers_adopt_profile(p_token text,p_application uuid) returns void
language plpgsql security definer set search_path=public,pg_temp as $$
declare d careers_draft; c uuid; o uuid; parse_id uuid; value jsonb; pos integer; sid uuid;
begin
 select a.candidate_id,a.org_id into c,o from application a where a.id=p_application;
 update careers_draft dr set adopted_at=now()
 where dr.token=p_token and dr.org_id=o and dr.consumed_at is not null and dr.adopted_at is null
 and exists(select 1 from document doc where doc.id=dr.document_id and doc.candidate_id=c)
 returning * into d;
 if not found then raise exception 'Upload does not belong to this application'; end if;
 select id into parse_id from resume_parse where document_id=d.document_id and is_current;
 update candidate set headline=coalesce(headline,d.parsed->>'headline'),
 current_title=coalesce(current_title,d.parsed->>'current_title'),
 current_company=coalesce(current_company,d.parsed->>'current_company'),
 city=coalesce(city,d.parsed->>'city'),region=coalesce(region,d.parsed->>'region'),
 country_code=coalesce(country_code,left(upper(d.parsed->>'country_code'),2)) where id=c;
 pos:=0;
 for value in select jsonb_array_elements(coalesce(d.parsed->'work_experience','[]')) loop
   if nullif(value->>'company','') is not null and not exists(
     select 1 from candidate_work_experience where candidate_id=c
       and company=value->>'company' and title is not distinct from value->>'title'
   ) then
     insert into candidate_work_experience(org_id,candidate_id,company,title,location,
       start_date,end_date,is_current,description,position,source,source_parse_id)
     values(o,c,value->>'company',value->>'title',value->>'location',
       resume_date(value->>'start_date'),case when coalesce((value->>'is_current')::boolean,false)
         then null else resume_date(value->>'end_date') end,
       coalesce((value->>'is_current')::boolean,false),value->>'description',pos,'parsed',parse_id);
   end if;
   pos:=pos+1;
 end loop;
 pos:=0;
 for value in select jsonb_array_elements(coalesce(d.parsed->'education','[]')) loop
   if nullif(value->>'institution','') is not null and not exists(
     select 1 from candidate_education where candidate_id=c and institution=value->>'institution'
       and degree is not distinct from value->>'degree'
   ) then
     insert into candidate_education(org_id,candidate_id,institution,degree,field_of_study,
       start_date,end_date,position,source,source_parse_id)
     values(o,c,value->>'institution',value->>'degree',value->>'field_of_study',
       resume_date(value->>'start_date'),resume_date(value->>'end_date'),pos,'parsed',parse_id);
   end if;
   pos:=pos+1;
 end loop;
 for value in select jsonb_array_elements(coalesce(d.parsed->'skills','[]')) loop
   if nullif(trim(value#>>'{}'),'') is not null then
     insert into skill(org_id,name) values(o,trim(value#>>'{}'))
       on conflict(org_id,name) do update set name=excluded.name returning id into sid;
     insert into candidate_skill(org_id,candidate_id,skill_id,source,source_parse_id)
       values(o,c,sid,'parsed',parse_id) on conflict(candidate_id,skill_id) do nothing;
   end if;
 end loop;
end $$;
revoke all on function careers_adopt_profile(text,uuid) from public;
grant execute on function careers_adopt_profile(text,uuid) to ats_app;
