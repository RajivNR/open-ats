-- 0019_candidate_search.sql
-- Make the parts of a candidate that people actually search for searchable.
--
-- Migration 0003 gave candidate a generated tsvector over name, headline,
-- current title and current company. That covers "find me Ada" and not much
-- else. A recruiter searching an ATS is usually looking for a skill, a former
-- employer, or a job title someone held three roles ago, and none of those live
-- on the candidate row.
--
-- Two approaches were possible. Denormalise everything into one maintained
-- document per candidate, which is faster to read and needs triggers on four
-- tables to stay correct; or index each source and let the query reach across
-- them. This takes the second, because a search index that can silently drift
-- out of date is worse than one that costs an extra index scan, and the volumes
-- an in-house talent team reaches do not need the first.
--
-- Revisit if a single organization passes a few hundred thousand candidates.

-- Employers and job titles from work history. Trigram rather than full text:
-- people search for "Goog" and for "sr. engineer", and neither is a word a
-- text-search dictionary handles well.
create index candidate_experience_company_trgm
  on candidate_work_experience using gin (company gin_trgm_ops);
create index candidate_experience_title_trgm
  on candidate_work_experience using gin (title gin_trgm_ops)
  where title is not null;

-- Skills are the most common search of all, and the shortest strings, so
-- prefix matching on them matters more than anywhere else.
create index skill_name_trgm on skill using gin (name gin_trgm_ops);

-- Institution names, for the education filter.
create index candidate_education_institution_trgm
  on candidate_education using gin (institution gin_trgm_ops);

-- Phone lookup. Digits only, so a search for "2025550147" finds a number
-- stored as "+1 202 555 0147". Immutable because regexp_replace with constant
-- arguments is, which is what lets it be indexed.
create index candidate_phone_digits
  on candidate_phone ((regexp_replace(phone, '[^0-9]', '', 'g')));

comment on index candidate_phone_digits is
  'Lets a phone search ignore punctuation, which is never entered consistently.';
