/**
 * Settings → Audit log: who changed what, and when.
 *
 * Read-only, administrators only, newest first. Filters narrow it by kind of
 * record, action, person and date; "Load older" continues from the last entry
 * shown, so the list stays right while new entries arrive.
 */

import { Fragment, useEffect, useRef, useState } from "react";
import { Link } from "react-router";
import { errorMessage, request } from "../api/client";
import type { components } from "../api/schema";

export type AuditEntry = components["schemas"]["AuditEntry"];
type AuditPage = components["schemas"]["AuditPage"];
type AuditFacets = components["schemas"]["AuditFacets"];
type Filters = { entity_type: string; action: string; actor_id: string; since: string; until: string };

const NO_FILTERS: Filters = { entity_type: "", action: "", actor_id: "", since: "", until: "" };

export const auditApi = {
  page: (filters: Filters, before?: { time: string; id: string }) => {
    const params = new URLSearchParams();
    for (const [key, value] of Object.entries(filters)) if (value) params.set(key, value);
    if (before) { params.set("before_time", before.time); params.set("before_id", before.id); }
    const query = params.toString();
    return request<AuditPage>(`/audit-log${query ? `?${query}` : ""}`);
  },
  facets: () => request<AuditFacets>("/audit-log/facets"),
};

/** "insert" → "Created", "consent_withdrawn" → "Consent withdrawn". */
export function actionLabel(action: string): string {
  const known: Record<string, string> = { insert: "Created", update: "Updated", delete: "Deleted" };
  return known[action] ?? action.replace(/[_.]/g, " ").replace(/^\w/, (letter) => letter.toUpperCase());
}

function who(entry: AuditEntry): string {
  if (entry.actor_name) return entry.actor_name;
  return { system: "System", automation: "Automation", candidate: "The candidate", ai: "AI system" }[entry.actor_kind] ?? entry.actor_kind;
}

/** What changed, in words: the fields named, or the recorded values as text. */
function Details({ entry }: { entry: AuditEntry }) {
  const fields = (entry.after?.fields ?? entry.before?.fields) as unknown;
  if (Array.isArray(fields)) {
    return <p>Changed: {fields.map((field) => String(field).replace(/_/g, " ")).join(", ")}</p>;
  }
  const show = (label: string, value: unknown) => value
    ? <Fragment key={label}><dt>{label}</dt><dd><pre>{JSON.stringify(value, null, 2)}</pre></dd></Fragment>
    : null;
  return (
    <dl className="audit-values">
      {show("Before", entry.before)}
      {show("After", entry.after)}
      {entry.ip_address && <><dt>From</dt><dd>{entry.ip_address}</dd></>}
      {!entry.before && !entry.after && !entry.ip_address && <dd className="muted">No further detail was recorded.</dd>}
    </dl>
  );
}

export function AuditLog() {
  const [filters, setFilters] = useState<Filters>(NO_FILTERS);
  const [facets, setFacets] = useState<AuditFacets | null>(null);
  const [entries, setEntries] = useState<AuditEntry[] | null>(null);
  const [next, setNext] = useState<{ time: string; id: string } | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const generation = useRef(0);

  useEffect(() => {
    auditApi.facets().then(setFacets).catch(() => setFacets({ entity_types: [], actions: [], actors: [] }));
  }, []);

  useEffect(() => {
    const current = ++generation.current;
    setLoading(true); setError("");
    auditApi.page(filters).then((page) => {
      if (current !== generation.current) return;
      setEntries(page.entries);
      setNext(page.next_id && page.next_time ? { time: page.next_time, id: page.next_id } : null);
    }).catch((caught) => { if (current === generation.current) setError(errorMessage(caught, "Could not load the audit log.")); })
      .finally(() => { if (current === generation.current) setLoading(false); });
  }, [filters]);

  async function loadOlder() {
    if (!next) return;
    setLoading(true); setError("");
    try {
      const page = await auditApi.page(filters, next);
      setEntries((current) => [...(current ?? []), ...page.entries]);
      setNext(page.next_id && page.next_time ? { time: page.next_time, id: page.next_id } : null);
    } catch (caught) {
      setError(errorMessage(caught, "Could not load older entries."));
    } finally {
      setLoading(false);
    }
  }

  const set = (key: keyof Filters) => (event: { target: { value: string } }) =>
    setFilters((current) => ({ ...current, [key]: event.target.value }));
  const filtered = Object.values(filters).some(Boolean);

  return (
    <section className="card notes-card settings-section audit-log" aria-label="Audit log">
      <h2>Audit log</h2>
      <p className="section-intro">Who changed what, and when. Entries can’t be edited or removed. They record which fields changed, not their values.</p>

      <div className="audit-filters" role="search" aria-label="Filter the audit log">
        <label>Record<select value={filters.entity_type} onChange={set("entity_type")}>
          <option value="">All records</option>
          {facets?.entity_types.map((kind) => <option key={kind.value} value={kind.value}>{kind.label}</option>)}
        </select></label>
        <label>Action<select value={filters.action} onChange={set("action")}>
          <option value="">All actions</option>
          {facets?.actions.map((action) => <option key={action} value={action}>{actionLabel(action)}</option>)}
        </select></label>
        <label>Person<select value={filters.actor_id} onChange={set("actor_id")}>
          <option value="">Everyone</option>
          {facets?.actors.map((actor) => <option key={String(actor.id)} value={String(actor.id)}>{String(actor.name)}</option>)}
        </select></label>
        <label>From<input type="date" value={filters.since} onChange={set("since")} /></label>
        <label>To<input type="date" value={filters.until} onChange={set("until")} /></label>
        {filtered && <button type="button" className="link" onClick={() => setFilters(NO_FILTERS)}>Clear filters</button>}
      </div>

      {error && <p className="error" role="alert">{error}</p>}
      {entries === null && !error && <p className="muted">Loading the audit log…</p>}
      {entries && !entries.length && <p className="muted">{filtered ? "No entries match these filters." : "Nothing has been recorded yet."}</p>}
      {entries && !!entries.length && (
        <div className="table-scroll">
          <table className="chart-table audit-table">
            <thead><tr><th>When</th><th>Who</th><th>Action</th><th>What</th><th><span className="sr-only">Details</span></th></tr></thead>
            <tbody>
              {entries.map((entry) => (
                <Fragment key={entry.id}>
                  <tr>
                    <td>{new Date(entry.occurred_at).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" })}</td>
                    <td>{who(entry)}</td>
                    <td>{actionLabel(entry.action)}</td>
                    <td>
                      <span className="muted">{entry.entity_label}</span>{" "}
                      {entry.subject ? (entry.link ? <Link to={entry.link}>{entry.subject}</Link> : entry.subject) : null}
                    </td>
                    <td>
                      <button type="button" className="link" aria-expanded={open === entry.id}
                        onClick={() => setOpen(open === entry.id ? null : entry.id)}>
                        {open === entry.id ? "Hide" : "Details"}
                      </button>
                    </td>
                  </tr>
                  {open === entry.id && <tr className="audit-detail"><td colSpan={5}><Details entry={entry} /></td></tr>}
                </Fragment>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {next && <button type="button" className="secondary" disabled={loading} onClick={() => void loadOlder()}>{loading ? "Loading…" : "Load older entries"}</button>}
    </section>
  );
}
