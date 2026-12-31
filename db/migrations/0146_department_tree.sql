-- 0146_department_tree.sql
-- Departments can have a parent, and the parent has to make a tree.
--
-- department.parent_id has been in the schema since 0001 and nothing has ever
-- set it. That was not harmless. access_role_jobs() (0132) walks the column
-- recursively, so an access role scoped to Engineering is meant to cover the
-- jobs of every department under Engineering, and the Roles screen says so in
-- as many words: "sub-departments included". With every parent null the tree
-- is one level deep for every organization, the recursion returns what it was
-- given, and that sentence has never been able to be true.
--
-- The API is about to set the column, so the shapes it must refuse are written
-- here rather than there. Two of them:
--
-- * A department that is its own ancestor. The recursive CTE in
--   access_role_jobs() uses UNION rather than UNION ALL, so a cycle does not
--   hang it -- it stops once no new ids appear -- but it does make a loop of
--   departments where every one contains every other, which no screen could
--   draw honestly and no administrator could have meant.
-- * A parent in another organization. Row-level security already keeps a
--   caller inside its own org, so this is defence in depth rather than a known
--   hole: it closes the path where a future writer runs with the policies off,
--   which is exactly where a cross-org reference would be worth the most.
--
-- Depth is deliberately not capped. A tree five deep is unusual but not wrong,
-- and a limit chosen here would be a number nobody could explain later.

create function validate_department_parent() returns trigger
language plpgsql set search_path = public, pg_temp as $$
declare
  v_ancestor uuid;
  v_org      uuid;
begin
  if new.parent_id is null then
    return new;
  end if;
  if new.parent_id = new.id then
    raise exception 'A department cannot be inside itself'
      using errcode = 'restrict_violation';
  end if;
  select org_id into v_org from department where id = new.parent_id;
  if v_org is null then
    raise exception 'No such department to sit inside'
      using errcode = 'foreign_key_violation';
  end if;
  if v_org <> new.org_id then
    raise exception 'Department parent is outside this organization'
      using errcode = 'restrict_violation';
  end if;
  -- Walk up from the proposed parent. Meeting this row means the new edge
  -- would close a loop.
  --
  -- UNION rather than UNION ALL so the walk ends even if it is walking a loop.
  -- It should never be: this trigger is installed before anything has ever set
  -- parent_id, and every change since has come through it. But the one way a
  -- loop could exist is a trigger disabled for a bulk load and switched back
  -- on, and that is exactly when the next update must not hang instead of
  -- reporting the problem.
  with recursive ancestors as (
    select d.id, d.parent_id from department d where d.id = new.parent_id
    union
    select d.id, d.parent_id from department d join ancestors a on d.id = a.parent_id
  )
  select id into v_ancestor from ancestors where id = new.id;
  if v_ancestor is not null then
    raise exception 'A department cannot be inside one of its own sub-departments'
      using errcode = 'restrict_violation';
  end if;
  return new;
end $$;

revoke all on function validate_department_parent() from public;

create trigger department_parent_is_a_tree
  before insert or update of parent_id, org_id on department
  for each row execute function validate_department_parent();
