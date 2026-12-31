-- 0011_parse_register_link.sql
-- Tie a resume parse to the AI register entry that produced it.
--
-- resume_parse already records which parser ran and at what version. That is
-- the domain record. model_run is the compliance record: an AI system ran, here
-- is what it saw and what it returned. When the parser is a model, both exist
-- and the join between them should be exact rather than inferred from the
-- document they happen to share.
--
-- Nullable because not every parser is a model. The heuristic parser that ships
-- for self-hosters who will not send resumes to a third party writes a
-- resume_parse row and no model_run at all.

alter table resume_parse
  add column model_run_id uuid references model_run(id) on delete set null;

create index on resume_parse (model_run_id) where model_run_id is not null;

comment on column resume_parse.model_run_id is
  'The AI register entry for this parse, when a model produced it. Null for local parsers.';
