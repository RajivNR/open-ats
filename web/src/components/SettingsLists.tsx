/**
 * The Settings sections that are lists of things: the team, reference data and
 * email templates. Each shows its list first, as a table a person can scan, and
 * opens a form only for the one row being changed.
 */

import { Fragment, useState, type FormEvent } from "react";
import { errorMessage, request } from "../api/client";
import { post } from "../api/workflows";
import { useAuth } from "../auth";
import { arrange, indent, withDescendants } from "../departments";
import { ResetMemberTwoFactor } from "./TwoFactorSettings";
import { MemberAccessRole } from "./AccessRoles";
import { StatusBadge } from "./ui";
import { WorkflowForm } from "./WorkflowForm";
import { STAGE_LABELS } from "./EmailKit";
import { formatDate } from "../dates";

export type Entry = { id: string; name: string; is_active: boolean; parent_id?: string | null; kind?: string; subject?: string; body_md?: string; stage_kind?: string | null };
export type Member = { user_id: string; full_name: string; email: string; role: string; is_active: boolean; two_factor_enabled: boolean;
  access_role_id?: string | null; access_role_name?: string | null };
export type Invitation = { id: string; email: string; role: string; expires_at: string; accepted_at: string | null;
  revoked_at: string | null; email_status?: string | null };
export type TeamData = { members: Member[]; invitations: Invitation[] };

const words = (value: string) => value.replace(/_/g, " ");
// What someone invited in each role will be able to do, in the words a person deciding would use.
const ROLE_HELP: Record<string, string> = {
  admin: "Everything: settings, the team, privacy and every job.",
  recruiter: "Creates jobs and works the candidates on jobs they run or are on the team of.",
  hiring_manager: "Reviews and moves candidates on the jobs they are on the team of.",
  interviewer: "Sees the jobs they interview for and hands in scorecards.",
  limited: "For everyone outside hiring: sees open roles and refers people, and signs in for anything asked of them, such as approving a job.",
};
const capitalised = (value: string) => words(value).replace(/^./, first => first.toUpperCase());
export const roles = ["admin", "recruiter", "hiring_manager", "interviewer", "limited"].map(value => ({ value, label: value === "limited" ? "Employee" : capitalised(value) }));
const day = (value: string) => formatDate(value);

function invitationStatus(invite: Invitation): string {
  if (invite.accepted_at) return `Accepted ${day(invite.accepted_at)}`;
  if (invite.revoked_at) return `Revoked ${day(invite.revoked_at)}`;
  const expired = new Date(invite.expires_at) < new Date();
  const email = invite.email_status === "sent" ? " · emailed" : invite.email_status === "queued" ? " · email waiting to send"
    : invite.email_status ? ` · email ${invite.email_status}` : "";
  return `${expired ? "Expired" : "Expires"} ${day(invite.expires_at)}${email}`;
}

export function TeamSettings({ team, setTeam, reload }: {
  team: TeamData | null;
  setTeam: (update: (current: TeamData | null) => TeamData | null) => void;
  reload: () => void;
}) {
  const { identity } = useAuth();
  const [inviting, setInviting] = useState(false);
  const [link, setLink] = useState("");
  // Whom the last invitation was emailed to, or null when it could only be copied.
  const [emailedTo, setEmailedTo] = useState<string | null>(null);
  const [emailProblem, setEmailProblem] = useState<string | null>(null);
  const [invited, setInvited] = useState(0);
  const [editing, setEditing] = useState<string | null>(null);
  const [showPast, setShowPast] = useState(false);
  const [error, setError] = useState("");
  if (!identity) return null;
  const roleOptions = identity.role === "owner" ? [{ value: "owner", label: "Owner" }, ...roles] : roles;
  const pending = team?.invitations.filter(invite => !invite.accepted_at && !invite.revoked_at) ?? [];
  const past = team?.invitations.filter(invite => invite.accepted_at || invite.revoked_at) ?? [];

  async function revoke(invite: Invitation) {
    setError("");
    try {
      await request(`/team/invitations/${invite.id}`, { method: "DELETE" });
      setTeam(current => current ? { ...current, invitations: current.invitations.map(item =>
        item.id === invite.id ? { ...item, revoked_at: new Date().toISOString() } : item) } : current);
    } catch (caught) {
      setError(errorMessage(caught, "Could not revoke the invitation."));
    }
  }

  return <section id="team" className="card notes-card settings-section">
    <div className="settings-list-head">
      <div><h2>Team</h2><p className="section-intro">Who can sign in, and what each person can do.</p></div>
      <button type="button" className={inviting ? "secondary" : ""} aria-expanded={inviting}
        onClick={() => setInviting(open => !open)}>{inviting ? "Close" : "Invite someone"}</button>
    </div>
    {inviting && <div className="settings-inline-panel" role="group" aria-label="Invite a team member">
      <h3>Invite a team member</h3>
      {/* A fresh form after each invitation, so the next person starts from empty fields. */}
      <WorkflowForm key={invited} fields={[{ name: "email", label: "Work email", type: "email", required: true }, { name: "role", label: "Role", required: true, options: roles }]}
        submitLabel="Create invitation" onSubmit={async values => {
          const result = await post<{ id: string; expires_at: string; url: string; email_status: string | null; email_problem?: string | null }>("/team/invitations", values);
          setLink(new URL(result.url, window.location.origin).href);
          setEmailedTo(result.email_status ? values.email! : null);
          setEmailProblem(result.email_problem ?? null);
          setInvited(count => count + 1);
          setTeam(current => current ? { ...current, invitations: [{ id: result.id, email: values.email!, role: values.role!, expires_at: result.expires_at,
            accepted_at: null, revoked_at: null, email_status: result.email_status }, ...current.invitations] } : current);
        }} />
      <dl className="role-guide" aria-label="What each role can do">
        {roles.map(role => <div key={role.value}><dt>{role.label}</dt><dd>{ROLE_HELP[role.value] ?? ""}</dd></div>)}
      </dl>
      {link && <p role="status" className="hint">{!emailedTo
        ? "Not emailed: this site cannot send links until its address is set under Integrations → Email. Share the link yourself."
        : emailProblem ? `The invitation to ${emailedTo} is waiting to be emailed. ${emailProblem} Share the link yourself meanwhile.`
        : `Invitation on its way to ${emailedTo} by email. You can also share the link yourself.`}</p>}
      {link && <label>Share this invitation link<input readOnly value={link} onFocus={event => event.currentTarget.select()} />
        <span className="muted">Expires after seven days; can be used once.</span></label>}
    </div>}
    {error && <p role="alert" className="error">{error}</p>}

    <div className="table-scroll"><table className="settings-table" aria-label="Team members">
      <thead><tr><th>Person</th><th>Role</th><th>Two-factor</th><th>Access</th><th><span className="sr-only">Actions</span></th></tr></thead>
      <tbody>{team?.members.map(member => <Fragment key={member.user_id}>
        <tr>
          <td><strong>{member.full_name}</strong><small>{member.email}</small></td>
          <td>{capitalised(member.role)}{member.access_role_name && <small>{member.access_role_name}</small>}</td>
          <td>{member.two_factor_enabled ? "On" : "Off"}</td>
          <td><StatusBadge value={member.is_active ? "active" : "inactive"} /></td>
          <td className="row-actions"><button type="button" className="link" aria-expanded={editing === member.user_id}
            aria-label={`Change access for ${member.full_name}`}
            onClick={() => setEditing(open => open === member.user_id ? null : member.user_id)}>{editing === member.user_id ? "Close" : "Change"}</button></td>
        </tr>
        {editing === member.user_id && <tr className="settings-edit-row"><td colSpan={5}>
          <WorkflowForm key={`${member.user_id}-${member.role}-${member.is_active}`} fields={[
            { name: "role", label: "Role", required: true, value: member.role, options: roleOptions },
            { name: "is_active", label: "Access", required: true, value: String(member.is_active), options: [{ value: "true", label: "Active" }, { value: "false", label: "Deactivated" }] },
          ]} submitLabel="Update access" onSubmit={async values => {
            await request(`/team/members/${member.user_id}`, { method: "PUT", body: JSON.stringify({ role: values.role, is_active: values.is_active === "true" }) });
            reload();
          }} />
          <MemberAccessRole userId={member.user_id} name={member.full_name} current={member.access_role_id ?? null} accountRole={member.role} onChanged={reload} />
          {member.two_factor_enabled && member.user_id !== identity.user_id && (identity.role === "owner" || member.role !== "owner") &&
            <ResetMemberTwoFactor userId={member.user_id} name={member.full_name} onReset={reload} />}
        </td></tr>}
      </Fragment>)}</tbody>
    </table></div>

    {pending.length > 0 && <>
      <h3 className="settings-subhead">Invitations waiting</h3>
      <div className="table-scroll"><table className="settings-table" aria-label="Invitations waiting">
        <thead><tr><th>Email</th><th>Role</th><th>Status</th><th><span className="sr-only">Actions</span></th></tr></thead>
        <tbody>{pending.map(invite => <tr key={invite.id}>
          <td><strong>{invite.email}</strong></td><td>{capitalised(invite.role)}</td><td>{invitationStatus(invite)}</td>
          <td className="row-actions"><button type="button" className="link danger-link" onClick={() => void revoke(invite)}>Revoke invitation</button></td>
        </tr>)}</tbody>
      </table></div>
    </>}
    {past.length > 0 && <div className="settings-past">
      <button type="button" className="link" aria-expanded={showPast} onClick={() => setShowPast(open => !open)}>
        {showPast ? "Hide" : "Show"} {past.length} past invitation{past.length === 1 ? "" : "s"}</button>
      {showPast && <ul className="settings-list">{past.map(invite => <li key={invite.id}>
        <span><strong>{invite.email}</strong> <span className="muted">{capitalised(invite.role)}</span></span>
        <span className="muted">{invitationStatus(invite)}</span></li>)}</ul>}
    </div>}
  </section>;
}

const referenceKinds = [
  { kind: "department", title: "Departments", noun: "department", hint: "Chosen on each job, and used to group reports. One can sit inside another: an access role scoped to a department covers the jobs of everything under it." },
  { kind: "location", title: "Locations", noun: "location", hint: "Offices and places of work to choose from on a job." },
  { kind: "candidate_source", title: "Candidate sources", noun: "source", hint: "Where people come from. Used on candidates and in the sources report." },
] as const;
const sourceKinds = ["inbound", "referral", "sourced", "agency", "event", "job_board", "internal", "import"];

export function ReferenceData({ lists, reload }: { lists: Record<(typeof referenceKinds)[number]["kind"], Entry[]>; reload: () => void }) {
  return <div id="references" className="settings-section settings-stack">
    <p className="section-intro">Keep the lists used in job and candidate forms tidy. An entry that is no longer used can be switched off; it stays on past records.</p>
    {referenceKinds.map(info => <ReferenceList key={info.kind} {...info} entries={lists[info.kind]} reload={reload} />)}
  </div>;
}

function ReferenceList({ kind, title, noun, hint, entries, reload }: {
  kind: string; title: string; noun: string; hint: string; entries: Entry[]; reload: () => void;
}) {
  const [name, setName] = useState("");
  const [sourceKind, setSourceKind] = useState("");
  const [parent, setParent] = useState("");
  const [editing, setEditing] = useState<string | null>(null);
  const [rename, setRename] = useState("");
  const [moveTo, setMoveTo] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  // Only departments nest; the other lists are flat and stay in the order they
  // were made, which is how people who built them expect to find them.
  const nests = kind === "department";
  const rows = nests ? arrange(entries) : entries.map((entry) => ({ entry, depth: 0 }));
  const named = new Map(entries.map((entry) => [entry.id, entry.name]));
  // Where the entry being edited may not go. One row is edited at a time, so
  // this is worked out once rather than for every option in the list.
  const blocked = nests && editing ? withDescendants(entries, editing) : null;

  async function run(action: () => Promise<unknown>, failure: string) {
    setBusy(true); setError("");
    try { await action(); reload(); return true; }
    catch (caught) { setError(errorMessage(caught, failure)); return false; }
    finally { setBusy(false); }
  }
  // `parent_id` goes only when it is what changed: the server leaves it alone
  // when it is absent, so switching a sub-department off keeps it where it is.
  const save = (entry: Entry, changes: Partial<Entry>) => run(() => request(`/settings/reference/${kind}/${entry.id}`, {
    method: "PUT", body: JSON.stringify({
      name: changes.name ?? entry.name, is_active: changes.is_active ?? entry.is_active,
      ...("parent_id" in changes ? { parent_id: changes.parent_id || null } : {}),
    }),
  }), `Could not save the ${noun}.`);

  async function add(event: FormEvent) {
    event.preventDefault();
    if (!name.trim()) return;
    const body = kind === "candidate_source" ? { name: name.trim(), kind: sourceKind }
      : nests ? { name: name.trim(), parent_id: parent || null }
      : { name: name.trim() };
    if (await run(() => post(`/settings/reference/${kind}`, body), `Could not add the ${noun}.`)) { setName(""); setSourceKind(""); setParent(""); }
  }

  return <section className="card notes-card" aria-label={title}>
    <h3>{title} <span className="count-pill">{entries.length}</span></h3>
    <p className="section-intro">{hint}</p>
    <form className="settings-inline-add" onSubmit={add}>
      <input aria-label={`New ${noun}`} placeholder={`Add a ${noun}…`} value={name} maxLength={200} onChange={event => setName(event.target.value)} />
      {kind === "candidate_source" && <select aria-label="Source kind" value={sourceKind} required onChange={event => setSourceKind(event.target.value)}>
        <option value="">Kind…</option>{sourceKinds.map(value => <option key={value} value={value}>{capitalised(value)}</option>)}</select>}
      {nests && !!entries.length && <select aria-label="Inside which department" value={parent} onChange={event => setParent(event.target.value)}>
        <option value="">Top level</option>
        {rows.map(({ entry, depth }) => <option key={entry.id} value={entry.id}>{indent(depth)}{entry.name}</option>)}
      </select>}
      <button type="submit" className="secondary" disabled={busy || !name.trim()}>Add</button>
    </form>
    {error && <p role="alert" className="error">{error}</p>}
    {entries.length ? <ul className="settings-list">{rows.map(({ entry, depth }) => <li key={entry.id}
      className={`${entry.is_active ? "" : "inactive"}${depth ? " settings-child" : ""}`}
      style={depth ? { marginLeft: `${depth * 20}px` } : undefined}>
      {editing === entry.id ? <form className="settings-inline-add" onSubmit={async event => {
        event.preventDefault();
        if (!rename.trim()) return;
        const changes: Partial<Entry> = nests
          ? { name: rename.trim(), parent_id: moveTo || null }
          : { name: rename.trim() };
        if (await save(entry, changes)) setEditing(null);
      }}>
        <input aria-label={`Rename ${entry.name}`} value={rename} autoFocus maxLength={200} onChange={event => setRename(event.target.value)}
          onKeyDown={event => { if (event.key === "Escape") setEditing(null); }} />
        {nests && <select aria-label={`Which department ${entry.name} sits inside`} value={moveTo} onChange={event => setMoveTo(event.target.value)}>
          <option value="">Top level</option>
          {/* Not itself, and not anything already inside it: that would be a
              loop, and the server refuses it anyway. */}
          {rows.filter(other => !blocked?.has(other.entry.id))
            .map(({ entry: other, depth: at }) => <option key={other.id} value={other.id}>{indent(at)}{other.name}</option>)}
        </select>}
        <button type="submit" disabled={busy || !rename.trim()}>Save</button>
        <button type="button" className="link" onClick={() => setEditing(null)}>Cancel</button>
      </form> : <>
        <span><strong>{entry.name}</strong>
          {nests && entry.parent_id && named.has(entry.parent_id) && <span className="muted"> · inside {named.get(entry.parent_id)}</span>}
          {!entry.is_active && <span className="muted"> · switched off</span>}</span>
        <span className="row-actions">
          <button type="button" className="link" onClick={() => { setEditing(entry.id); setRename(entry.name); setMoveTo(entry.parent_id ?? ""); }}>
            {nests ? "Rename or move" : "Rename"}</button>
          <button type="button" className="link" disabled={busy} onClick={() => void save(entry, { is_active: !entry.is_active })}>
            {entry.is_active ? "Switch off" : "Switch on"}</button>
        </span>
      </>}
    </li>)}</ul> : <p className="muted">None yet.</p>}
  </section>;
}

const purposes = ["acknowledgement", "rejection", "interview_invite", "offer", "nudge", "ai_disclosure", "other"];

function TemplateForm({ entry, onSave }: { entry?: Entry; onSave: (values: unknown) => Promise<void> }) {
  return <WorkflowForm fields={[
    { name: "name", label: "Template name", required: true, value: entry?.name },
    { name: "subject", label: "Subject", required: true, value: entry?.subject },
    { name: "body_md", label: "Message", required: true, type: "textarea", value: entry?.body_md },
    { name: "kind", label: "Purpose", required: true, value: entry?.kind ?? "other", options: purposes.map(value => ({ value, label: capitalised(value) })) },
    // Offered first in the composer when a candidate is at this kind of stage (0097).
    { name: "stage_kind", label: "For a stage", value: entry?.stage_kind ?? "", options: [{ value: "", label: "Any stage" }, ...Object.entries(STAGE_LABELS).map(([value, label]) => ({ value, label }))] },
    { name: "is_active", label: "Availability", required: true, value: String(entry?.is_active ?? true), options: [{ value: "true", label: "Active" }, { value: "false", label: "Inactive" }] },
  ]} submitLabel="Save template" onSubmit={values => onSave({ ...values, stage_kind: values.stage_kind || null, is_active: values.is_active === "true" })} />;
}

export function EmailTemplates({ templates, reload }: { templates: Entry[]; reload: () => void }) {
  // "new", a template's id, or nothing open.
  const [editing, setEditing] = useState<string | null>(null);
  return <section id="templates" className="card notes-card settings-section">
    <div className="settings-list-head">
      <div><h2>Email templates</h2><p className="section-intro">Copied into the composer, so each message can be reviewed and personalised before it is sent. Automation rules send them as they are.</p></div>
      <button type="button" className={editing === "new" ? "secondary" : ""} aria-expanded={editing === "new"}
        onClick={() => setEditing(open => open === "new" ? null : "new")}>{editing === "new" ? "Close" : "New template"}</button>
    </div>
    {editing === "new" && <div className="settings-inline-panel" role="group" aria-label="New template"><h3>New template</h3>
      <TemplateForm onSave={async values => { await post("/settings/email-templates", values); setEditing(null); reload(); }} /></div>}
    {templates.length ? <div className="table-scroll"><table className="settings-table" aria-label="Email templates">
      <thead><tr><th>Template</th><th>Purpose</th><th>Status</th><th><span className="sr-only">Actions</span></th></tr></thead>
      <tbody>{templates.map(entry => <Fragment key={entry.id}>
        <tr>
          <td><strong>{entry.name}</strong><small>{entry.subject}</small></td>
          <td>{capitalised(entry.kind ?? "other")}</td>
          <td><StatusBadge value={entry.is_active ? "active" : "inactive"} /></td>
          <td className="row-actions"><button type="button" className="link" aria-expanded={editing === entry.id} aria-label={`Edit ${entry.name}`}
            onClick={() => setEditing(open => open === entry.id ? null : entry.id)}>{editing === entry.id ? "Close" : "Edit"}</button></td>
        </tr>
        {editing === entry.id && <tr className="settings-edit-row"><td colSpan={4}>
          <TemplateForm entry={entry} onSave={async values => {
            await request(`/settings/email-templates/${entry.id}`, { method: "PUT", body: JSON.stringify(values) }); setEditing(null); reload();
          }} />
        </td></tr>}
      </Fragment>)}</tbody>
    </table></div> : <p className="muted">No templates yet.</p>}
  </section>;
}
