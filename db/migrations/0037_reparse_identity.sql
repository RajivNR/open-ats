-- Keep extraction identity separate from display order and raw provider output.
alter table resume_parse add column normalized_profile jsonb;
update resume_parse set normalized_profile=raw
 where jsonb_typeof(raw->'work_experience')='array' or jsonb_typeof(raw->'education')='array';
alter table candidate_work_experience add column source_position integer;
alter table candidate_education add column source_position integer;
update candidate_work_experience set source_position=position where source_parse_id is not null;
update candidate_education set source_position=position where source_parse_id is not null;
alter table candidate_skill add column source_skill_name text;
update candidate_skill cs set source_skill_name=s.name
 from skill s,resume_parse p where cs.skill_id=s.id and cs.source_parse_id=p.id
 and (p.normalized_profile->'skills') ? s.name::text;
