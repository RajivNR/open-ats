-- Synthetic profiles, with normal constraints, triggers and audit logging enabled.
-- Called in batches inside a transaction by load_test.py, only on its new database.
create temporary table load_batch on commit drop as
select n, md5('ats-load-candidate-' || n)::uuid as candidate_id,
       md5('ats-load-application-' || n)::uuid as application_id,
       1 + mod(n - 1, %(jobs)s) as job_number
  from generate_series(%(start)s, %(end)s) n;

insert into candidate(id,org_id,first_name,last_name,headline,current_title,current_company,city,country_code)
select candidate_id,%(org)s,'Load', 'Candidate ' || n,
       case when mod(n,2)=0 then 'Python data pipelines' else 'Go product services' end,
       'Software Engineer','Invented Company ' || mod(n,20),'London','GB'
  from load_batch;

insert into candidate_email(org_id,candidate_id,email,is_primary)
select %(org)s,candidate_id,'candidate-' || n || '@load.example.test',true from load_batch;
insert into candidate_phone(org_id,candidate_id,phone,is_primary)
select %(org)s,candidate_id,'+44 7700 ' || lpad(n::text,8,'0'),true from load_batch;
insert into candidate_work_experience(org_id,candidate_id,company,title,start_date,is_current,source)
select %(org)s,candidate_id,'Invented Company ' || mod(n,20),'Software Engineer',
       current_date - interval '2 years',true,'recruiter' from load_batch;
insert into candidate_education(org_id,candidate_id,institution,degree,source)
select %(org)s,candidate_id,'Invented University ' || mod(n,10),'BSc','recruiter' from load_batch;
insert into candidate_skill(org_id,candidate_id,skill_id,source)
select %(org)s,b.candidate_id,s.id,'recruiter' from load_batch b
  join skill s on s.org_id=%(org)s
   and s.name in ('PostgreSQL',case when mod(b.n,2)=0 then 'Python' else 'Go' end);

insert into application(id,org_id,candidate_id,job_id,applied_at)
select b.application_id,%(org)s,b.candidate_id,j.id,now()-make_interval(days=>1+mod(b.n,89))
  from load_batch b join load_jobs j on j.n=b.job_number;
insert into decision(org_id,application_id,decision_type,to_stage_id,actor_kind,actor_user_id,occurred_at)
select %(org)s,b.application_id,'apply',j.applied,'user',%(owner)s,
       now()-make_interval(days=>1+mod(b.n,89))
  from load_batch b join load_jobs j on j.n=b.job_number;
insert into decision(org_id,application_id,decision_type,to_stage_id,actor_kind,actor_user_id,occurred_at)
select %(org)s,b.application_id,'advance',case when mod(b.n,10)=2 then j.hired else j.review end,
       'user',%(owner)s,now()-make_interval(days=>1+mod(b.n,89))+interval '1 hour'
  from load_batch b join load_jobs j on j.n=b.job_number where mod(b.n,10)>=2;
insert into decision(org_id,application_id,decision_type,reason_code_id,actor_kind,actor_user_id,occurred_at)
select %(org)s,b.application_id,'reject',%(reason)s,'user',%(owner)s,
       now()-make_interval(days=>1+mod(b.n,89))+interval '1 hour'
  from load_batch b where mod(b.n,10)<2;
