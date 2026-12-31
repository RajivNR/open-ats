/** Settings → Blind review (migration 0127): which roles review without seeing who candidates are. */

import { useEffect, useState } from "react";
import { errorMessage, request } from "../api/client";

type Role = "interviewer" | "hiring_manager" | "recruiter";
const ROLES: { value: Role; label: string }[] = [
  { value: "interviewer", label: "Interviewers" },
  { value: "hiring_manager", label: "Hiring managers" },
  { value: "recruiter", label: "Recruiters" },
];

export const blindSettingsApi = {
  load: () => request<{ roles: Role[] }>("/settings/blind-review"),
  save: (roles: Role[]) => request<{ roles: Role[] }>("/settings/blind-review", { method: "PUT", body: JSON.stringify({ roles }) }),
};

export function BlindReviewSettings() {
  const [roles, setRoles] = useState<Role[] | null>(null);
  const [status, setStatus] = useState("");
  const [error, setError] = useState("");

  useEffect(() => { blindSettingsApi.load().then((found) => setRoles(found.roles)).catch((caught) => setError(errorMessage(caught, "Could not load blind review."))); }, []);
  if (!roles) return error ? <p className="error" role="alert">{error}</p> : <p className="muted">Loading…</p>;

  async function toggle(role: Role) {
    const next = roles!.includes(role) ? roles!.filter((r) => r !== role) : [...roles!, role];
    setError(""); setStatus("");
    try { setRoles((await blindSettingsApi.save(next)).roles); setStatus("Saved."); }
    catch (caught) { setError(errorMessage(caught, "Could not save blind review.")); }
  }

  return <section className="card notes-card" aria-labelledby="blind-title">
    <h2 id="blind-title">Blind review</h2>
    <p className="muted">People in these roles see "Candidate 4F2A" in place of a name, with no photo, contact details, links or current employer, on the board, profiles, interviews, notes, debriefs and their Overview. Each can reveal a candidate when they need to; that is kept and written to the audit log. Owners and administrators always see everything. It hides identity on screen, as a review discipline; it does not change what the data API returns.</p>
    <fieldset><legend>Review blind</legend>
      {ROLES.map((role) => <label key={role.value} className="check">
        <input type="checkbox" checked={roles.includes(role.value)} onChange={() => void toggle(role.value)} />{role.label}
      </label>)}
    </fieldset>
    {status && <p role="status">{status}</p>}{error && <p className="error" role="alert">{error}</p>}
  </section>;
}
