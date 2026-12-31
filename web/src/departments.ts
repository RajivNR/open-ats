/**
 * Departments are a tree, and three screens have to draw one.
 *
 * `department.parent_id` is set under Settings → Reference data, and an access
 * role scoped to a department covers the jobs of every department under it
 * (`access_role_jobs`, migration 0132). That means the structure is not
 * decoration: someone ticking "Engineering" on a role, or filing a job under
 * "Platform", is making a decision whose consequences depend on what sits
 * inside what. A flat list of names hides exactly the part that matters, and
 * two sub-departments called the same thing under different parents would be
 * indistinguishable.
 */

/** Anything with a name that may sit inside another of its kind. */
export type Nested = { id: string; name: string; parent_id?: string | null };

/**
 * The list in tree order -- each entry followed by what sits inside it -- with
 * how deep each one is, for indenting.
 *
 * Entries whose parent is missing from the list are drawn at the top level
 * rather than dropped: a department nobody can see is worse than one drawn in
 * the wrong place, and switching a parent off must not hide its children.
 */
export function arrange<T extends Nested>(entries: T[]): { entry: T; depth: number }[] {
  const children = new Map<string | null, T[]>();
  const known = new Set(entries.map((entry) => entry.id));
  for (const entry of entries) {
    const parent = entry.parent_id && known.has(entry.parent_id) ? entry.parent_id : null;
    children.set(parent, [...(children.get(parent) ?? []), entry]);
  }
  const out: { entry: T; depth: number }[] = [];
  // The database will not keep a loop (migration 0146), but drawing is not the
  // place to find out it was wrong: a loop here would recurse until the tab died.
  const drawn = new Set<string>();
  const walk = (parent: string | null, depth: number) => {
    for (const entry of (children.get(parent) ?? []).sort((a, b) => a.name.localeCompare(b.name))) {
      if (drawn.has(entry.id)) continue;
      drawn.add(entry.id);
      out.push({ entry, depth });
      walk(entry.id, depth + 1);
    }
  };
  walk(null, 0);
  // Anything a loop kept out of the walk is still shown, at the top level.
  for (const entry of entries) if (!drawn.has(entry.id)) out.push({ entry, depth: 0 });
  return out;
}

/** An entry and everything under it: what it cannot be moved inside. */
export function withDescendants(entries: Nested[], id: string): Set<string> {
  const found = new Set([id]);
  let growing = true;
  while (growing) {
    growing = false;
    for (const entry of entries) {
      if (entry.parent_id && found.has(entry.parent_id) && !found.has(entry.id)) {
        found.add(entry.id);
        growing = true;
      }
    }
  }
  return found;
}

/** The indent for a nested name in a `<select>`, which cannot be styled. */
export const indent = (depth: number) => "— ".repeat(depth);
