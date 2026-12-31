-- 0148_department_scope_includes_children.sql
-- Choosing a department means choosing what sits inside it.
--
-- Migration 0146 let a department sit inside another, and 0132's
-- access_role_jobs() already walked the column: an access role scoped to
-- Engineering covers Platform's jobs. Two other places ask the same question
-- and answered it with plain equality, which was defensible while the tree was
-- always one level deep and is wrong now:
--
-- * A job alert scoped to Engineering matched only jobs filed directly under
--   Engineering. Someone who asks to hear about Engineering roles and is sent
--   nothing when "Platform Engineer" opens has been told a falsehood by
--   omission, and has no way to find out: the alert says "Engineering" and
--   Platform is in Engineering.
-- * The careers site's department filter, which this migration serves by
--   giving each job the names it sits under rather than only its own.
--
-- Two walks rather than one, because the two questions are not the same
-- question. An alert holds a department and wants everything below it. A job
-- holds a department and wants the names above it, so the filter can offer
-- "Engineering" and have it mean Engineering and everything under it.
--
-- Both are SECURITY INVOKER on purpose, so they answer in the caller's world:
-- called by the application they see one organization's departments through
-- row-level security, and called from inside a SECURITY DEFINER function --
-- which is how the worker reads every organization's alerts at once -- they
-- see what that function sees. A definer function here would hand the
-- application a way to ask about another organization's tree.

-- Everything inside a department, including the department itself.
--
-- UNION rather than UNION ALL so the walk ends even if it is walking a loop.
-- The database will not keep one (0146), but a report that stops is a better
-- failure than a query that never returns.
create function department_and_below(p_department uuid) returns setof uuid
language sql stable set search_path = public, pg_temp as $$
  with recursive below as (
    select d.id, d.parent_id from department d where d.id = p_department
    union
    select d.id, d.parent_id from department d join below b on d.parent_id = b.id
  )
  select id from below
$$;
revoke all on function department_and_below(uuid) from public;
grant execute on function department_and_below(uuid) to ats_app;
comment on function department_and_below(uuid) is
  'A department and every department inside it, at any depth (0148).';

-- The names a department sits under, outermost first, ending with its own:
-- {Engineering, Platform} for Platform inside Engineering.
--
-- Null for no department, so a caller can tell "filed under nothing" from
-- "filed at the top level", which an empty array could not.
--
-- The walk carries the ids it has seen rather than relying on UNION to stop
-- it: each hop out adds a depth, so no two rows are ever equal and UNION
-- would not dedupe a loop away.
create function department_path(p_department uuid) returns text[]
language sql stable set search_path = public, pg_temp as $$
  with recursive up as (
    select d.id, d.parent_id, d.name, 1 as depth, array[d.id] as seen
      from department d where d.id = p_department
    union all
    select d.id, d.parent_id, d.name, u.depth + 1, u.seen || d.id
      from department d join up u on d.id = u.parent_id
     where not d.id = any(u.seen)
  )
  select array_agg(name order by depth desc) from up
$$;
revoke all on function department_path(uuid) from public;
grant execute on function department_path(uuid) to ats_app;
comment on function department_path(uuid) is
  'A department and the ones it sits inside, outermost name first (0148).';

-- ---------------------------------------------------------------------------
-- Job alerts: a department covers what is inside it
-- ---------------------------------------------------------------------------

-- Unchanged from 0096 but for the department test on the second-to-last line.
--
-- Widening a scope changes what existing subscribers are sent, so it is worth
-- saying what cannot happen and what can. It cannot resend: job_alert_sent
-- still holds every job already emailed for an alert, so no job goes twice.
-- What can happen is that an administrator who re-parents a department later
-- brings jobs published since into scope for alerts that had already skipped
-- them, and those arrive in one email -- correctly described as new matches
-- for that alert, capped at one email per alert per twenty hours, each with
-- its own link to change or stop the alert.
create or replace function job_alert_matches(p_limit integer)
returns table (alert_id uuid, org_id uuid, email text, name text, org_slug text, org_name text,
               job_id uuid, job_title text, places text, is_remote boolean)
language sql stable security definer set search_path = public, pg_temp as $$
  select a.id, a.org_id, a.email::text, a.name, o.slug, o.name, j.id, j.title,
         (select string_agg(distinct coalesce(l.city, l.name), ', ')
            from job_location jl join location l on l.id = jl.location_id
           where jl.job_id = j.id),
         j.is_remote
    from job_alert a
    join organization o on o.id = a.org_id
    join job j on j.org_id = a.org_id and j.status = 'open' and not j.is_confidential
    join lateral (select p.body_md, p.published_at from job_posting p
                    join posting_channel ch on ch.id = p.channel_id
                   where p.job_id = j.id and p.status = 'published'
                     and ch.kind = 'careers_site' and ch.is_active
                   order by p.published_at desc limit 1) p on true
   where a.confirmed_at is not null
     and coalesce((select s.enabled from job_alert_setting s where s.org_id = a.org_id), true)
     -- Only jobs published since the person last chose what to hear about,
     -- and at most one email a day.
     and p.published_at > a.confirmed_at
     and (a.last_sent_at is null or a.last_sent_at < now() - interval '20 hours')
     and not exists (select 1 from job_alert_sent x where x.alert_id = a.id and x.job_id = j.id)
     and (a.place is null or j.is_remote or exists (
           select 1 from job_location jl join location l on l.id = jl.location_id
            where jl.job_id = j.id
              and (lower(l.city) = lower(a.place) or lower(l.country_code) = lower(a.place)
                   or lower(l.name) = lower(a.place))))
     and (a.keywords is null or exists (
           select 1 from regexp_split_to_table(lower(a.keywords), '[,\s]+') w
            where length(w) >= 2
              and (position(w in lower(j.title)) > 0 or position(w in lower(p.body_md)) > 0)))
     -- A department covers everything inside it: an alert on Engineering is
     -- an alert on Platform, which is what the sign-up form now says (0148).
     and (a.department_id is null
          or j.department_id in (select department_and_below(a.department_id)))
   order by a.id, p.published_at
   limit p_limit
$$;
revoke all on function job_alert_matches(integer) from public;
grant execute on function job_alert_matches(integer) to ats_app;
