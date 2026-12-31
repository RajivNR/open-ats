-- 0144_sourcer_role.sql
-- A sourcer on a job's hiring team.
--
-- Greenhouse and Ashby both model sourcing as a hiring-team role rather than
-- an account role, and so does openATS: what you are in the company and what
-- you are on this job are already separate. A sourcer fills the top of the
-- funnel on the roles they are given and decides nothing: the recruiter owns
-- everyone from the moment they arrive.
--
-- Only the enum value here. Postgres allows a new value to be added inside a
-- transaction but not used in the same one, and db/migrate.py gives each
-- migration its own transaction, so 0145 is where it is put to work.

alter type job_team_role add value 'sourcer';
