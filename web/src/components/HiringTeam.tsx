/**
 * A job's hiring team (0084): the people, besides owners and administrators, who
 * see this job and the people who applied to it. Interviewers join it by being
 * booked onto a panel; anyone else is added here.
 */
import { useCallback, useEffect, useState, type FormEvent } from "react";
import { api, errorMessage, request, type OrgMember } from "../api/client";
import type { components } from "../api/schema";
import { ConfirmRemove } from "./ui";

type Team = components["schemas"]["HiringTeam"];
type TeamRole = components["schemas"]["TeamAddition"]["role"];

const ROLE_LABEL: Record<string, string> = {
  hiring_manager: "Hiring manager",
  recruiter: "Recruiter",
  coordinator: "Coordinator",
  interviewer: "Interviewer",
  observer: "Observer",
  sourcer: "Sourcer",
  approver: "Approver",
};
const ROLE_HINT: Record<TeamRole, string> = {
  hiring_manager: "Sees candidates. With a hiring manager or recruiter account, also moves them and changes this team.",
  recruiter: "Sees candidates. With a hiring manager or recruiter account, also moves them and changes this team.",
  coordinator: "Sees candidates. Scheduling currently requires separate job-management access.",
  interviewer: "Sees only assigned applicants. Scorecards require an eligible panel assignment.",
  observer: "Sees candidates; changes nothing.",
  sourcer: "Puts people forward for this role from their Sourcing page. Moves no one and edits no one's record.",
};
const ADDABLE = Object.keys(ROLE_HINT) as TeamRole[];

export const teamApi = {
  get: (jobId: string) => request<Team>(`/jobs/${jobId}/team`),
  add: (jobId: string, userId: string, role: TeamRole) =>
    request<Team>(`/jobs/${jobId}/team`, { method: "POST", body: JSON.stringify({ user_id: userId, role }) }),
  remove: (jobId: string, userId: string, role: string) =>
    request<Team>(`/jobs/${jobId}/team/${userId}?role=${encodeURIComponent(role)}`, { method: "DELETE" }),
};

export function HiringTeam({ jobId }: { jobId: string }) {
  const [team, setTeam] = useState<Team | null>(null);
  const [members, setMembers] = useState<OrgMember[]>([]);
  const [person, setPerson] = useState("");
  const [role, setRole] = useState<TeamRole>("hiring_manager");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    try { setTeam(await teamApi.get(jobId)); } catch (caught) { setError(errorMessage(caught, "Could not load the hiring team.")); }
  }, [jobId]);
  useEffect(() => { void load(); }, [load]);
  useEffect(() => { api.members().then(setMembers).catch(() => setMembers([])); }, []);

  async function change(work: () => Promise<Team>, failed: string) {
    setBusy(true); setError("");
    try { setTeam(await work()); } catch (caught) { setError(errorMessage(caught, failed)); } finally { setBusy(false); }
  }

  function add(event: FormEvent) {
    event.preventDefault();
    if (!person) return;
    void change(() => teamApi.add(jobId, person, role), "Could not add them.").then(() => setPerson(""));
  }

  // Owners and administrators see every job already; adding them changes nothing.
  const onTeam = new Set(team?.members.filter(member => member.roles.includes(role)).map((member) => member.user_id));
  const candidates = members.filter((member) => !["owner", "admin"].includes(member.role) && !onTeam.has(member.user_id));

  return (
    <section className="card posting hiring-team" aria-label="Hiring team">
      <h2>Hiring team</h2>
      <p className="muted">
        Who works on this job. Owners and administrators see every job. Interviewers see their assigned applicants;
        approvers see the approval workflow. Other hiring-team roles grant job-wide candidate access.
      </p>
      {error && <p role="alert" className="error">{error}</p>}
      {team && <ul className="team-list">
        {team.members.map((member) => (
          <li key={member.user_id}>
            <span className="grow">
              <strong>{member.full_name || member.email}</strong>
              <small className="muted">{member.email}{!member.is_active && " · no longer has access"}</small>
            </span>
            <span className="team-roles">
              {member.is_creator && <span className="team-role">Created the job</span>}
              {member.roles.map((held) => (
                <span key={held} className="team-role">
                  {ROLE_LABEL[held] ?? held}
                  {held === "interviewer" && <small>Assigned applicants only</small>}
                  {held === "approver" && <small>Approval only</small>}
                  {member.scope_roles?.includes(held) && <small>Through their role</small>}
                  {team.can_edit && held !== "approver" && !member.scope_roles?.includes(held) && (
                    <ConfirmRemove what={`${member.full_name || member.email} as ${(ROLE_LABEL[held] ?? held).toLowerCase()}`} busy={busy}
                      onConfirm={() => void change(() => teamApi.remove(jobId, member.user_id, held), "Could not remove them.")} />
                  )}
                </span>
              ))}
            </span>
          </li>
        ))}
      </ul>}
      {team?.can_edit && (
        <form className="team-add" onSubmit={add} aria-label="Add to the hiring team">
          <label>Person
            <select value={person} onChange={(event) => setPerson(event.target.value)}>
              <option value="">{candidates.length ? "Choose someone…" : "Everyone is already on it"}</option>
              {candidates.map((member) => (
                <option key={member.user_id} value={member.user_id}>{member.full_name || member.email}</option>
              ))}
            </select>
          </label>
          <label>As
            <select value={role} onChange={(event) => setRole(event.target.value as TeamRole)}>
              {ADDABLE.map((value) => <option key={value} value={value}>{ROLE_LABEL[value]}</option>)}
            </select>
          </label>
          <button type="submit" disabled={busy || !person}>Add to team</button>
          <p className="hint">{ROLE_HINT[role]}</p>
        </form>
      )}
    </section>
  );
}
