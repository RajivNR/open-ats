/**
 * Requisition approvals: the organization's rule, a job's approval panel, and
 * the jobs waiting on the signed-in person.
 *
 * The database enforces the rules (migration 0052). These screens show whose
 * turn it is and offer only what the person may do.
 */

import { roleWord } from "../roles";
import { offersApi } from "../api/offers";
import { useEffect, useState, type FormEvent } from "react";
import { Link } from "react-router";
import { api, errorMessage, request, type OrgMember } from "../api/client";
import { useAuth } from "../auth";
import type { components } from "../api/schema";
import { formatDate } from "../dates";
import { localeFor } from "../pay";

export type ApprovalPolicy = components["schemas"]["Policy"];
export type JobApproval = components["schemas"]["JobApproval"];
type Approver = components["schemas"]["Approver"];
type AwaitingMe = components["schemas"]["AwaitingMe"];

export const approvalsApi = {
  policy: () => request<ApprovalPolicy>("/settings/requisition-approvals"),
  setPolicy: (requireApproval: boolean, approverIds: string[]) =>
    request<ApprovalPolicy>("/settings/requisition-approvals", {
      method: "PUT", body: JSON.stringify({ require_approval: requireApproval, approver_ids: approverIds }),
    }),
  job: (jobId: string) => request<JobApproval>(`/jobs/${jobId}/approval`),
  submit: (jobId: string, approverIds: string[], note: string) =>
    request<JobApproval>(`/jobs/${jobId}/approval/submit`, {
      method: "POST", body: JSON.stringify({ approver_ids: approverIds, note: note.trim() || null }),
    }),
  decide: (jobId: string, approve: boolean, note: string) =>
    request<JobApproval>(`/jobs/${jobId}/approval/decision`, {
      method: "POST", body: JSON.stringify({ approve, note: note.trim() || null }),
    }),
  withdraw: (jobId: string, note: string) =>
    request<JobApproval>(`/jobs/${jobId}/approval/withdraw`, {
      method: "POST", body: JSON.stringify({ note: note.trim() || null }),
    }),
  mine: () => request<AwaitingMe[]>("/approvals/requisitions"),
};

const STEP_LABELS: Record<string, string> = {
  pending: "Waiting", approved: "Approved", rejected: "Sent back", skipped: "Not needed",
};
const OUTCOME_LABELS: Record<string, string> = {
  pending: "In review", approved: "Approved", rejected: "Sent back", withdrawn: "Withdrawn",
};

function name(person: Pick<Approver, "full_name" | "email">): string {
  return person.full_name || person.email;
}

/** An ordered list of people, with add, remove and move. */
function ApproverChain({ members, chosen, onChange, exclude, label }: {
  members: OrgMember[]; chosen: string[]; onChange: (ids: string[]) => void; exclude?: string; label: string;
}) {
  const [adding, setAdding] = useState("");
  const byId = new Map(members.map(m => [m.user_id, m]));
  const available = members.filter(m => !chosen.includes(m.user_id) && m.user_id !== exclude);

  function move(index: number, by: -1 | 1) {
    const next = [...chosen];
    [next[index], next[index + by]] = [next[index + by]!, next[index]!];
    onChange(next);
  }

  return (
    <div className="approver-chain">
      <ol aria-label={label}>
        {chosen.map((id, index) => {
          const member = byId.get(id);
          const shown = member ? name(member) : "A former member";
          return (
            <li key={id}>
              <span>{shown}{member ? <small className="muted"> · {roleWord(member.role)}</small> : null}</span>
              <span className="question-actions">
                <button type="button" className="link" disabled={index === 0} aria-label={`Move ${shown} earlier`} onClick={() => move(index, -1)}>↑</button>
                <button type="button" className="link" disabled={index === chosen.length - 1} aria-label={`Move ${shown} later`} onClick={() => move(index, 1)}>↓</button>
                <button type="button" className="link" aria-label={`Remove ${shown}`} onClick={() => onChange(chosen.filter(c => c !== id))}>Remove</button>
              </span>
            </li>
          );
        })}
      </ol>
      {chosen.length === 0 && <p className="muted">No approvers yet.</p>}
      {chosen.length < 10 && available.length > 0 && (
        <div className="approver-add">
          <label className="sr-only" htmlFor={`${label}-add`}>Add an approver</label>
          <select id={`${label}-add`} value={adding} onChange={e => setAdding(e.target.value)}>
            <option value="">Choose someone…</option>
            {available.map(m => <option key={m.user_id} value={m.user_id}>{name(m)} ({roleWord(m.role)})</option>)}
          </select>
          <button type="button" className="secondary" disabled={!adding} onClick={() => { onChange([...chosen, adding]); setAdding(""); }}>Add approver</button>
        </div>
      )}
    </div>
  );
}

/** Settings: whether jobs need approval, and the default chain. */
export function ApprovalPolicySettings() {
  const [members, setMembers] = useState<OrgMember[]>([]);
  const [requireApproval, setRequireApproval] = useState(false);
  const [chosen, setChosen] = useState<string[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  useEffect(() => {
    let live = true;
    Promise.all([approvalsApi.policy(), api.members()])
      .then(([policy, people]) => {
        if (!live) return;
        setRequireApproval(policy.require_approval);
        setChosen(policy.approvers.map(p => p.user_id));
        setMembers(people);
        setLoaded(true);
      })
      .catch(caught => { if (live) setError(errorMessage(caught, "Could not load approval settings.")); });
    return () => { live = false; };
  }, []);

  async function save(event: FormEvent) {
    event.preventDefault();
    setBusy(true); setError(""); setNotice("");
    try {
      const policy = await approvalsApi.setPolicy(requireApproval, chosen);
      setChosen(policy.approvers.map(p => p.user_id));
      setNotice(policy.require_approval ? "Saved. New jobs now need approval before they open." : "Saved. Jobs can open without approval.");
    } catch (caught) {
      setError(errorMessage(caught, "Could not save approval settings."));
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="card notes-card" aria-label="Requisition approvals" onSubmit={save}>
      <h2>Requisition approvals</h2>
      <p className="section-intro">Decide whether a job needs sign-off before it opens, and who signs off by default. Whoever submits a job can change its approvers.</p>
      {!loaded && !error && <p className="muted">Loading…</p>}
      {loaded && <>
        <label className="checkbox-row">
          <input type="checkbox" checked={requireApproval} onChange={e => setRequireApproval(e.target.checked)} />
          Jobs need approval before they open
        </label>
        <h3>Default approvers, in order</h3>
        <ApproverChain members={members} chosen={chosen} onChange={setChosen} label="Default approvers" />
        <p className="form-hint">Approvers decide one after another. Jobs that are already open are not affected.</p>
      </>}
      {notice && <p role="status" className="calendar-notice">{notice}</p>}
      {error && <p className="error" role="alert">{error}</p>}
      {loaded && <button type="submit" disabled={busy}>{busy ? "Saving…" : "Save approval settings"}</button>}
    </form>
  );
}

function money(snapshot: Record<string, unknown>): string | null {
  const { salary_min: min, salary_max: max, salary_currency: currency, salary_interval: interval } = snapshot as {
    salary_min: number | null; salary_max: number | null; salary_currency: string | null; salary_interval: string | null;
  };
  if (min == null && max == null) return null;
  const range = [min, max].filter(v => v != null).map(v => Number(v).toLocaleString()).join("–");
  return `${currency ?? ""} ${range}${interval ? ` per ${interval}` : ""}`.trim();
}

/** A job's approval: submit, decide or withdraw, and every round so far. */
export function JobApprovalPanel({ jobId, approval, jobStatus, onChanged }: {
  jobId: string; approval: JobApproval; jobStatus?: string; onChanged: (approval: JobApproval) => void;
}) {
  const [members, setMembers] = useState<OrgMember[]>([]);
  const [submitting, setSubmitting] = useState(false);
  const [chosen, setChosen] = useState<string[]>([]);
  const [note, setNote] = useState("");
  const [decisionNote, setDecisionNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const { identity } = useAuth();
  const me = identity?.user_id;

  const current = approval.rounds.find(r => r.outcome === "pending");

  async function run(work: () => Promise<JobApproval>) {
    setBusy(true); setError("");
    try {
      onChanged(await work());
      setSubmitting(false); setNote(""); setDecisionNote("");
    } catch (caught) {
      setError(errorMessage(caught, "That did not work."));
    } finally {
      setBusy(false);
    }
  }

  async function startSubmitting() {
    setError("");
    try {
      const people = await api.members();
      setMembers(people);
      setChosen(approval.default_approvers.map(p => p.user_id).filter(id => id !== me));
      setSubmitting(true);
    } catch (caught) {
      setError(errorMessage(caught, "Could not load the team."));
    }
  }

  if (!approval.require_approval && approval.rounds.length === 0 && !approval.can_submit) return null;

  return (
    <section className="card posting requisition-approval" aria-label="Approval">
      <h2>Approval</h2>
      {current ? (
        <p className="muted">
          In review since {formatDate(current.submitted_at)}
          {current.submitted_by_name ? `, submitted by ${current.submitted_by_name}` : ""}.
        </p>
      ) : approval.approved ? (
        // The last approval opens the job by itself (0052); say so once it has.
        <p className="muted">{!jobStatus || jobStatus === "draft" ? "Approved. The job may open." : "Approved, so the job opened."}</p>
      ) : approval.require_approval ? (
        <p className="muted">This job needs approval before it opens.</p>
      ) : (
        <p className="muted">Approval is optional here. You can still ask for sign-off before opening.</p>
      )}
      {error && <p className="error" role="alert">{error}</p>}

      {current && approval.can_decide && (
        <form className="approval-decision" aria-label="Your decision" onSubmit={e => e.preventDefault()}>
          <p><strong>It's your turn to decide.</strong></p>
          <label htmlFor="approval-note">Note (required to send it back)</label>
          <textarea id="approval-note" rows={2} maxLength={2000} value={decisionNote} onChange={e => setDecisionNote(e.target.value)} />
          <div className="job-actions">
            <button type="button" disabled={busy} onClick={() => void run(() => approvalsApi.decide(jobId, true, decisionNote))}>Approve</button>
            <button type="button" className="secondary" disabled={busy || !decisionNote.trim()} onClick={() => void run(() => approvalsApi.decide(jobId, false, decisionNote))}>Send back</button>
          </div>
        </form>
      )}

      {approval.can_submit && !submitting && (
        <button type="button" className={approval.require_approval ? undefined : "secondary"} onClick={() => void startSubmitting()}>Submit for approval</button>
      )}
      {submitting && (
        <form aria-label="Submit for approval" onSubmit={e => { e.preventDefault(); void run(() => approvalsApi.submit(jobId, chosen, note)); }}>
          <h3>Approvers, in order</h3>
          <ApproverChain members={members} chosen={chosen} onChange={setChosen} exclude={me} label="Approvers for this job" />
          <p className="form-hint">You cannot approve a job you submit. Pay, openings and title are locked while it is in review.</p>
          <label htmlFor="approval-submit-note">Note for approvers (optional)</label>
          <textarea id="approval-submit-note" rows={2} maxLength={2000} value={note} onChange={e => setNote(e.target.value)} placeholder="Backfill for a leaver, budgeted in Q3" />
          <div className="job-actions">
            <button type="submit" disabled={busy || chosen.length === 0}>{busy ? "Sending…" : "Send for approval"}</button>
            <button type="button" className="link" onClick={() => setSubmitting(false)}>Cancel</button>
          </div>
        </form>
      )}
      {current && approval.can_withdraw && (
        <button type="button" className="link" disabled={busy} onClick={() => void run(() => approvalsApi.withdraw(jobId, ""))}>Withdraw the request</button>
      )}

      {approval.rounds.map(round => (
        <details key={round.round} className="approval-round" open={round.outcome === "pending"}>
          <summary>Round {round.round} · {OUTCOME_LABELS[round.outcome]}</summary>
          <p className="muted">
            {String(round.snapshot.title ?? "")} · {String(round.snapshot.openings ?? "")} opening{round.snapshot.openings === 1 ? "" : "s"}
            {money(round.snapshot) ? ` · ${money(round.snapshot)}` : ""}
          </p>
          {round.note && <p className="description">“{round.note}”</p>}
          <ol className="approval-steps">
            {round.steps.map(step => (
              <li key={step.position} className={step.is_current ? "current" : undefined}>
                <strong>{name(step.approver)}</strong>
                <span className={`approval-state ${step.status}`}>{step.is_current ? "Deciding now" : STEP_LABELS[step.status]}</span>
                {step.decided_at && step.status !== "skipped" && <small className="muted"> · {formatDate(step.decided_at)}</small>}
                {step.note && <p className="description">“{step.note}”</p>}
              </li>
            ))}
          </ol>
        </details>
      ))}
    </section>
  );
}

/** Dashboard: jobs waiting for the signed-in person's decision. */
export function AwaitingMyApproval() {
  const [rows, setRows] = useState<AwaitingMe[]>([]);

  useEffect(() => {
    let live = true;
    approvalsApi.mine().then(result => { if (live) setRows(result); }).catch(() => { if (live) setRows([]); });
    return () => { live = false; };
  }, []);

  if (!rows.length) return null;
  return (
    <section className="panel awaiting-approval" aria-label="Jobs awaiting your approval">
      <header className="panel-head">
        <div><h2>Awaiting your approval <span className="count-pill">{rows.length}</span></h2><p>Jobs that cannot open until you decide.</p></div>
      </header>
      <ul className="awaiting-list">
        {rows.map(row => (
          <li key={row.job_id}>
            <Link to={`/jobs/${row.job_id}/settings`}><strong>{row.title}</strong> <span className="ref-code">{row.reference}</span></Link>
            <span className="muted">
              {row.submitted_by_name ? `From ${row.submitted_by_name} · ` : ""}approver {row.position + 1} of {row.steps} · waiting since {formatDate(row.submitted_at)}
            </span>
          </li>
        ))}
      </ul>
    </section>
  );
}

type OfferAwaitingMe = components["schemas"]["OfferAwaitingMe"];

/** Dashboard: offers waiting for an owner's or administrator's approval, never their own. */
export function OffersAwaitingMyApproval() {
  const [rows, setRows] = useState<OfferAwaitingMe[]>([]);
  const [version, setVersion] = useState(0);

  useEffect(() => {
    let live = true;
    request<OfferAwaitingMe[]>("/approvals/offers").then(result => { if (live) setRows(result); }).catch(() => { if (live) setRows([]); });
    return () => { live = false; };
  }, [version]);

  if (!rows.length) return null;
  return (
    <section className="panel awaiting-approval" aria-label="Offers awaiting your approval">
      <header className="panel-head">
        <div><h2>Offers awaiting your approval <span className="count-pill">{rows.length}</span></h2><p>Offers that cannot go to the candidate until someone approves them.</p></div>
      </header>
      <ul className="awaiting-list">
        {rows.map(row => (
          <li key={row.offer_id}>
            <Link to={`/candidates/${row.candidate_id}?tab=applications`}><strong>{row.candidate_name}</strong> <span className="ref-code">{row.job_title}</span></Link>
            <span className="muted">
              {row.base_salary !== null && row.currency ? `${row.currency} ${row.base_salary.toLocaleString(localeFor(row.currency))}${row.pay_interval ? ` per ${row.pay_interval}` : ""} · ` : ""}
              {row.drafted_by_name ? `From ${row.drafted_by_name} · ` : ""}waiting since {formatDate(row.waiting_since)}
              {row.chained && row.step_position ? ` · step ${row.step_position} of ${row.steps}${row.step_label ? `, ${row.step_label}` : ""}` : ""}
            </span>
            {row.chained && <StepDecision offerId={row.offer_id} onDecided={() => setVersion(n => n + 1)} />}
          </li>
        ))}
      </ul>
    </section>
  );
}

/** The approver whose turn it is in an offer's chain decides here (0095),
 *  on their Overview or on the offer itself. */
export function StepDecision({ offerId, onDecided }: { offerId: string; onDecided: () => void }) {
  const [sending, setSending] = useState(false);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const decide = (approve: boolean) => {
    setBusy(true);
    setError(null);
    offersApi.decide(offerId, approve, note.trim() || null)
      .then(onDecided)
      .catch((caught) => setError(caught instanceof Error ? caught.message : "That did not work."))
      .finally(() => setBusy(false));
  };
  return (
    <div className="step-decision">
      {!sending ? <>
        <button type="button" disabled={busy} onClick={() => decide(true)}>Approve</button>
        <button type="button" className="secondary" disabled={busy} onClick={() => setSending(true)}>Send back</button>
      </> : <form onSubmit={(event) => { event.preventDefault(); decide(false); }}>
        <label htmlFor={`back-${offerId}`}>Why is it going back?</label>
        <input id={`back-${offerId}`} required maxLength={2000} value={note} onChange={(event) => setNote(event.target.value)} />
        <button type="submit" className="secondary" disabled={busy || !note.trim()}>Send back</button>
        <button type="button" className="link" onClick={() => setSending(false)}>Cancel</button>
      </form>}
      {error && <p className="error" role="alert">{error}</p>}
    </div>
  );
}
