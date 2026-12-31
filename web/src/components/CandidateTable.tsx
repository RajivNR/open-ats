import { Link } from "react-router";
import type { ReactNode } from "react";
import type { SearchHit } from "../api/client";
import { formatDateTime } from "../dates";
import { MoreMenu } from "./ui";
import { TagChips } from "./CandidateTags";
import { useWorkspacePreference } from "../workspacePreferences";
import type { CandidateOrder } from "../candidateBrowse";
export type { CandidateOrder } from "../candidateBrowse";

const COLUMNS = { role: "Current role", city: "Location", email: "Email", skills: "Skills", tags: "Tags", applications: "Active applications", activity: "Last activity", review: "Profile review" };
type Column = keyof typeof COLUMNS;
const validColumns = (value: unknown): value is Column[] => Array.isArray(value) && value.every(key => typeof key === "string" && key in COLUMNS);

export function CandidateViewControls({ view, onView, order, onOrder }: {
  view: "list" | "table"; onView: (view: "list" | "table") => void;
  order: CandidateOrder; onOrder: (order: CandidateOrder) => void;
}) {
  return <div className="candidate-view-controls">
    <div className="segmented" role="group" aria-label="Candidate layout">
      <button type="button" className={view === "list" ? "active" : undefined} aria-pressed={view === "list"} onClick={() => onView("list")}>List</button>
      <button type="button" className={view === "table" ? "active" : undefined} aria-pressed={view === "table"} onClick={() => onView("table")}>Table</button>
    </div>
    <label className="sort-field">Sort this page<select value={order} onChange={event => onOrder(event.target.value as CandidateOrder)}>
      <option value="relevance">Search order</option><option value="name">Name A–Z</option><option value="activity">Recent activity</option>
    </select></label>
  </div>;
}

export function CandidateTable({ hits, canSelect, selected, onSelect, busy, order, selection }: {
  hits: SearchHit[]; canSelect: boolean; selected: Map<string, string>;
  onSelect: (hits: SearchHit[], on: boolean) => void; busy: boolean; order: CandidateOrder; selection?: ReactNode;
}) {
  const [columns, setColumns] = useWorkspacePreference<Column[]>("candidate-columns", ["role", "city", "applications", "activity"], validColumns);
  function cell(hit: SearchHit, key: Column) {
    switch (key) {
      case "role": return [hit.current_title, hit.current_company].filter(Boolean).join(" at ") || hit.headline || "—";
      case "city": return hit.city || "—";
      case "email": return hit.email ? <a href={`mailto:${hit.email}`}>{hit.email}</a> : "—";
      case "skills": return hit.skills.join(", ") || "—";
      case "tags": return hit.tags?.length ? <TagChips tags={hit.tags} /> : "—";
      case "applications": return hit.active_applications;
      case "activity": return hit.last_activity_at ? formatDateTime(hit.last_activity_at) : "No activity yet";
      case "review": return hit.unreviewed ? `${hit.unreviewed} to review` : "Reviewed";
    }
  }
  return <div className="candidate-table-wrap">
    <div className="candidate-table-tools">{selection}<MoreMenu label="Columns">
      {(Object.keys(COLUMNS) as Column[]).map(key => <label key={key} className="check inline">
        <input type="checkbox" checked={columns.includes(key)} onChange={event => setColumns(event.target.checked ? [...columns, key] : columns.filter(c => c !== key))} />{COLUMNS[key]}
      </label>)}
      <button type="button" className="link" onClick={() => setColumns(["role", "city", "applications", "activity"])}>Reset columns</button>
    </MoreMenu></div>
    <div className="table-scroll" role="region" aria-label="Candidate table" tabIndex={0}>
      <table aria-label="Candidate results" aria-busy={busy} data-candidate-list="search">
        <thead><tr>{canSelect && <th scope="col"><span className="sr-only">Select candidates</span></th>}
          <th scope="col" aria-sort={order === "name" ? "ascending" : undefined}>Candidate</th>
          {columns.map(key => <th key={key} scope="col" aria-sort={key === "activity" && order === "activity" ? "descending" : undefined}>{COLUMNS[key]}</th>)}
        </tr></thead>
        <tbody>{hits.map(hit => <tr key={hit.candidate_id}>
          {canSelect && <td><input type="checkbox" aria-label={`Tick ${hit.name ?? "this candidate"}`} checked={selected.has(hit.candidate_id)} onChange={event => onSelect([hit], event.target.checked)} /></td>}
          <th scope="row"><Link to={`/candidates/${hit.candidate_id}`}>{hit.name ?? "Unnamed candidate"}</Link></th>
          {columns.map(key => <td key={key}>{cell(hit, key)}</td>)}
        </tr>)}</tbody>
      </table>
    </div>
  </div>;
}
