/**
 * Settings → Roles (migration 0132). A custom role bundles access openATS already
 * has: an account role, equal opportunity data, and optionally a hiring-team
 * place on every job in some departments or locations.
 */

import { useEffect, useRef, useState, type FormEvent } from "react";
import { errorMessage, request } from "../api/client";
import type { components } from "../api/schema";
import { arrange, withDescendants } from "../departments";

export type AccessRole = components["schemas"]["AccessRole"];
type Fields = components["schemas"]["AccessRoleFields"];
type Option = { id: string; name: string; is_active: boolean; parent_id?: string | null };

const json = (method: string, body: unknown): RequestInit => ({ method, body: JSON.stringify(body) });

export const accessRoles = {
  list: () => request<AccessRole[]>("/settings/roles"),
  create: (body: Fields) => request<AccessRole>("/settings/roles", json("POST", body)),
  edit: (id: string, body: Fields) => request<AccessRole>(`/settings/roles/${id}`, json("PUT", body)),
  remove: (id: string) => request<void>(`/settings/roles/${id}`, { method: "DELETE" }),
  assign: (userId: string, roleId: string | null) =>
    request<{ access_role_id: string | null }>(`/team/members/${userId}/role`, json("PUT", { access_role_id: roleId })),
};

export const baseRoleLabels: Record<Fields["base_role"], string> = {
  recruiter: "Recruiter",
  hiring_manager: "Hiring manager",
  interviewer: "Interviewer",
  limited: "Employee",
};

export const scopeRoleLabels: Record<NonNullable<Fields["scope_team_role"]>, string> = {
  recruiter: "Recruiter: works the pipeline",
  coordinator: "Coordinator: schedules and reads",
  hiring_manager: "Hiring manager: works the pipeline",
  observer: "Observer: reads candidates, changes nothing",
};

/** One line a person can check a role against. */
export function describeAccessRole(role: AccessRole): string {
  const base = `${baseRoleLabels[role.base_role]} account`;
  const eeo = role.can_view_eeo ? ", sees equal opportunity totals" : "";
  if (!role.scope_team_role) return `${base}${eeo}. Only the jobs they are added to.`;
  const where = [
    role.departments.length ? role.departments.map(d => d.name).join(", ") : "",
    role.locations.length ? role.locations.map(l => l.name).join(", ") : "",
  ].filter(Boolean).join(" in ");
  const scope = where ? `every job in ${where}` : "every job";
  const as = (scopeRoleLabels[role.scope_team_role].split(":")[0] ?? "").toLowerCase();
  return `${base}${eeo}. ${as[0]!.toUpperCase()}${as.slice(1)} on ${scope} (${role.jobs} now).`;
}

const empty: Fields = { name: "", base_role: "recruiter", can_view_eeo: false, scope_team_role: null, department_ids: [], location_ids: [] };

export function AccessRoleSettings({ departments, locations }: { departments: Option[]; locations: Option[] }) {
  const [roles, setRoles] = useState<AccessRole[] | null>(null);
  const [error, setError] = useState("");
  const [status, setStatus] = useState("");
  const [editing, setEditing] = useState<AccessRole | "new" | null>(null);
  const [version, setVersion] = useState(0);
  useEffect(() => {
    let live = true;
    accessRoles.list().then(r => { if (live) { setRoles(r); setError(""); } })
      .catch(e => { if (live) setError(errorMessage(e, "Could not load roles.")); });
    return () => { live = false; };
  }, [version]);
  const reload = () => setVersion(v => v + 1);

  async function remove(role: AccessRole) {
    setStatus("");
    try { await accessRoles.remove(role.id); setStatus(`${role.name} deleted. Its ${role.members} member${role.members === 1 ? "" : "s"} kept their account role and lost its job access.`); reload(); }
    catch (e) { setStatus(errorMessage(e, "Could not delete the role.")); }
  }

  return <section className="card notes-card">
    <h2>Roles</h2>
    <p>Build roles from the access openATS already has: an account role, equal opportunity data, and a place on the hiring team of every job in chosen departments (sub-departments included) or locations. New jobs there are covered as soon as they exist. Give a role to someone under Team.</p>
    {error && <p role="alert" className="error">{error} <button type="button" onClick={reload}>Retry</button></p>}
    <div className="entry-actions"><button type="button" onClick={() => setEditing("new")}>Create a role</button></div>
    {status && <p role="status">{status}</p>}
    {editing && <RoleEditor key={editing === "new" ? "new" : editing.id} role={editing === "new" ? undefined : editing}
      departments={departments} locations={locations} onCancel={() => setEditing(null)}
      onSaved={name => { setEditing(null); setStatus(`${name} saved. Everyone holding it has its access now.`); reload(); }} />}
    {roles && !roles.length && <p>No custom roles yet. Everyone has one of the built-in roles.</p>}
    {roles && !!roles.length && <ul className="access-role-list">{roles.map(role => <li key={role.id}>
      <div><strong>{role.name}</strong> <span className="muted">· {role.members} member{role.members === 1 ? "" : "s"}</span></div>
      {role.description && <p>{role.description}</p>}
      <p className="muted">{describeAccessRole(role)}</p>
      <div className="entry-actions">
        <button type="button" className="secondary" onClick={() => setEditing(role)}>Edit {role.name}</button>
        <button type="button" className="secondary danger" onClick={() => void remove(role)}>Delete {role.name}</button>
      </div>
    </li>)}</ul>}
  </section>;
}

function RoleEditor({ role, departments, locations, onSaved, onCancel }: {
  role?: AccessRole; departments: Option[]; locations: Option[]; onSaved: (name: string) => void; onCancel: () => void;
}) {
  const [fields, setFields] = useState<Fields>(role ? {
    name: role.name, description: role.description, base_role: role.base_role, can_view_eeo: role.can_view_eeo,
    scope_team_role: role.scope_team_role, department_ids: role.departments.map(d => d.id), location_ids: role.locations.map(l => l.id),
  } : empty);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const guard = useRef(false);
  const set = (patch: Partial<Fields>) => setFields(current => ({ ...current, ...patch }));
  const toggle = (key: "department_ids" | "location_ids", id: string) => {
    const list = fields[key] ?? [];
    set({ [key]: list.includes(id) ? list.filter(x => x !== id) : [...list, id] });
  };

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (guard.current) return;
    guard.current = true; setBusy(true); setError("");
    try {
      const body: Fields = fields.scope_team_role ? fields : { ...fields, department_ids: [], location_ids: [] };
      const saved = role ? await accessRoles.edit(role.id, body) : await accessRoles.create(body);
      onSaved(saved.name);
    } catch (e) { setError(errorMessage(e, "Could not save the role.")); }
    finally { guard.current = false; setBusy(false); }
  }

  /**
   * The departments or locations a role is scoped to.
   *
   * Departments are drawn as the tree they are, because ticking one covers
   * every job in everything under it (access_role_jobs, 0132). Ticking
   * "Engineering" in a flat list looks narrower than it is; indented under it,
   * the sub-departments it carries are in front of the person deciding.
   */
  const choices = (key: "department_ids" | "location_ids", options: Option[], legend: string) => {
    const picked = fields[key] ?? [];
    const shown = options.filter(o => o.is_active || picked.includes(o.id));
    const rows = key === "department_ids" ? arrange(shown) : shown.map(entry => ({ entry, depth: 0 }));
    const covered = new Set(picked.flatMap(id => [...withDescendants(shown, id)]).filter(id => !picked.includes(id)));
    return <fieldset className="access-role-scope"><legend>{legend}</legend>
      {!options.length && <p className="muted">None set up yet, under Reference data.</p>}
      {rows.map(({ entry, depth }) => <label key={entry.id} className="check"
        style={depth ? { marginLeft: `${depth * 18}px` } : undefined}>
        <input type="checkbox" checked={picked.includes(entry.id)} onChange={() => toggle(key, entry.id)} /> {entry.name}
        {covered.has(entry.id) && <span className="muted"> · already included</span>}
      </label>)}
    </fieldset>;
  };

  return <form className="note-form" onSubmit={submit} aria-label={role ? `Edit ${role.name}` : "New role"}>
    <h3>{role ? `Edit ${role.name}` : "New role"}</h3>
    <fieldset disabled={busy}>
      <div className="form-grid">
        <label>Role name *<input required maxLength={100} value={fields.name} onChange={e => set({ name: e.target.value })} /></label>
        <label>Account role *<select value={fields.base_role} onChange={e => set({ base_role: e.target.value as Fields["base_role"] })}>
          {Object.entries(baseRoleLabels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </select></label>
        <label>Description<input maxLength={500} value={fields.description ?? ""} onChange={e => set({ description: e.target.value })} /></label>
        <label>Job access<select value={fields.scope_team_role ?? ""} onChange={e => set({ scope_team_role: (e.target.value || null) as Fields["scope_team_role"] })}>
          <option value="">Only jobs they are added to</option>
          {Object.entries(scopeRoleLabels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </select></label>
      </div>
      <label className="check"><input type="checkbox" checked={fields.can_view_eeo ?? false} onChange={e => set({ can_view_eeo: e.target.checked })} /> Can read equal opportunity totals</label>
      {fields.scope_team_role && <>
        <p className="form-hint">On every job in the departments and locations ticked. A department includes everything inside it. Tick none in a list to mean any. Both lists empty means every job.</p>
        <div className="access-role-scopes">
          {choices("department_ids", departments, "Departments")}
          {choices("location_ids", locations, "Locations")}
        </div>
      </>}
      <div className="entry-actions">
        <button type="submit">{busy ? "Saving…" : "Save role"}</button>
        <button type="button" className="secondary" onClick={onCancel}>Cancel</button>
      </div>
    </fieldset>
    {error && <p role="alert" className="error">{error}</p>}
  </form>;
}

/** The custom role picker on a member's row under Team. */
export function MemberAccessRole({ userId, name, current, accountRole, onChanged }: {
  userId: string; name: string; current: string | null; accountRole: string; onChanged: () => void;
}) {
  const [roles, setRoles] = useState<AccessRole[] | null>(null);
  const [value, setValue] = useState(current ?? "");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    let live = true;
    accessRoles.list().then(r => { if (live) setRoles(r); }).catch(() => { if (live) setRoles([]); });
    return () => { live = false; };
  }, []);
  if (accountRole === "owner" || accountRole === "admin") {
    return <p className="muted">Owners and administrators see everything, so custom roles do not apply to {name}.</p>;
  }
  if (!roles?.length) return null;
  async function save(event: FormEvent) {
    event.preventDefault();
    setBusy(true); setError("");
    try { await accessRoles.assign(userId, value || null); onChanged(); }
    catch (e) { setError(errorMessage(e, "Could not change the role.")); }
    finally { setBusy(false); }
  }
  return <form className="member-access-role" onSubmit={save} aria-label={`Custom role for ${name}`}>
    <label>Custom role<select value={value} onChange={e => setValue(e.target.value)}>
      <option value="">None</option>
      {roles.map(role => <option key={role.id} value={role.id}>{role.name}</option>)}
    </select></label>
    <button type="submit" className="secondary" disabled={busy || value === (current ?? "")}>Apply role</button>
    {error && <p role="alert" className="error">{error}</p>}
  </form>;
}
