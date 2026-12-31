-- The apply form now shows the applicant their parsed work history, education
-- and skills before they submit, and lets them edit or remove entries. What
-- they confirm is what gets stored, marked as candidate-reviewed rather than
-- an unreviewed machine guess -- the same distinction the recruiter-side
-- correction endpoints already draw. Absent corrections (p_corrected null)
-- keep the prior behaviour of storing the raw, unreviewed parse.
--
-- Both functions gain a third, defaulted argument rather than an overload, so
-- exactly one definition of each exists and an existing two-argument caller
-- still resolves.
drop function if exists careers_adopt_profile(text,uuid);
drop function if exists careers_adopt_profile_base(text,uuid);

create function careers_adopt_profile_base(
  p_token text, p_application uuid, p_corrected jsonb default null
) returns void
language plpgsql security definer set search_path=public,pg_temp as $$
declare d careers_draft; c uuid; o uuid; parse_id uuid; value jsonb; pos integer; sid uuid;
declare work jsonb; edu jsonb; skills jsonb; reviewed boolean;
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

 reviewed := p_corrected is not null;
 work := coalesce(p_corrected->'work_experience', d.parsed->'work_experience', '[]'::jsonb);
 edu := coalesce(p_corrected->'education', d.parsed->'education', '[]'::jsonb);
 skills := coalesce(p_corrected->'skills', d.parsed->'skills', '[]'::jsonb);

 pos:=0;
 for value in select jsonb_array_elements(work) loop
   if nullif(value->>'company','') is not null and not exists(
     select 1 from candidate_work_experience where candidate_id=c
       and company=value->>'company' and title is not distinct from value->>'title'
   ) then
     insert into candidate_work_experience(org_id,candidate_id,company,title,location,
       start_date,end_date,is_current,description,position,source,source_parse_id,confirmed_at)
     values(o,c,value->>'company',value->>'title',value->>'location',
       resume_date(value->>'start_date'),case when coalesce((value->>'is_current')::boolean,false)
         then null else resume_date(value->>'end_date') end,
       coalesce((value->>'is_current')::boolean,false),value->>'description',pos,
       (case when reviewed then 'candidate' else 'parsed' end)::value_source,parse_id,
       case when reviewed then now() else null end);
   end if;
   pos:=pos+1;
 end loop;
 pos:=0;
 for value in select jsonb_array_elements(edu) loop
   if nullif(value->>'institution','') is not null and not exists(
     select 1 from candidate_education where candidate_id=c and institution=value->>'institution'
       and degree is not distinct from value->>'degree'
   ) then
     insert into candidate_education(org_id,candidate_id,institution,degree,field_of_study,
       start_date,end_date,grade,position,source,source_parse_id,confirmed_at)
     values(o,c,value->>'institution',value->>'degree',value->>'field_of_study',
       resume_date(value->>'start_date'),resume_date(value->>'end_date'),value->>'grade',pos,
       (case when reviewed then 'candidate' else 'parsed' end)::value_source,parse_id,
       case when reviewed then now() else null end);
   end if;
   pos:=pos+1;
 end loop;
 for value in select jsonb_array_elements(skills) loop
   if nullif(trim(value#>>'{}'),'') is not null then
     insert into skill(org_id,name) values(o,trim(value#>>'{}'))
       on conflict(org_id,name) do update set name=excluded.name returning id into sid;
     insert into candidate_skill(org_id,candidate_id,skill_id,source,source_parse_id,confirmed_at)
       values(o,c,sid,(case when reviewed then 'candidate' else 'parsed' end)::value_source,parse_id,
         case when reviewed then now() else null end)
       on conflict(candidate_id,skill_id) do nothing;
   end if;
 end loop;
end $$;
revoke all on function careers_adopt_profile_base(text,uuid,jsonb) from public,ats_app;

-- The grade backfill this wrapper used to run after the fact is no longer
-- needed: the base function above writes grade on insert directly.
create function careers_adopt_profile(
  p_token text, p_application uuid, p_corrected jsonb default null
) returns void
language plpgsql security definer set search_path=public,pg_temp as $$
declare d careers_draft; c uuid; o uuid; value jsonb;
begin
 select a.candidate_id,a.org_id into c,o from application a where a.id=p_application;
 if o is distinct from current_org_id() then
   raise exception 'Upload is outside this organization' using errcode='restrict_violation';
 end if;
 perform 1 from candidate where id=c for update;
 perform careers_adopt_profile_base(p_token,p_application,p_corrected);
 select * into d from careers_draft where token=p_token;
 update candidate set preferred_name=coalesce(preferred_name,d.parsed->>'preferred_name') where id=c;
 for value in select jsonb_array_elements(coalesce(d.parsed->'links','[]')) loop
   if nullif(trim(value->>'url'),'') is not null then
     insert into candidate_link(org_id,candidate_id,kind,url)
       values(o,c,case when value->>'kind' in ('linkedin','github','portfolio','website')
         then (value->>'kind')::link_kind else 'other'::link_kind end,value->>'url')
       on conflict(candidate_id,url) do nothing;
   end if;
 end loop;
end $$;
revoke all on function careers_adopt_profile(text,uuid,jsonb) from public;
grant execute on function careers_adopt_profile(text,uuid,jsonb) to ats_app;
