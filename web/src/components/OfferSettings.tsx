/**
 * Settings for offers (migration 0095): who approves them, in order, and the
 * checklist each new starter gets.
 */

import { useEffect, useState } from "react";
import { api, errorMessage, type OrgMember } from "../api/client";
import { offersApi, type ApprovalRule, type ChecklistItem } from "../api/offers";

interface Department { id: string; name: string }

export function OfferApprovalSettings() {
  const [rules, setRules] = useState<ApprovalRule[] | null>(null);
  const [members, setMembers] = useState<OrgMember[]>([]);
  const [departments, setDepartments] = useState<Department[]>([]);
  const [message, setMessage] = useState<{ text: string; error: boolean } | null>(null);
  useEffect(() => {
    offersApi.rules().then((rows) => setRules(rows.map(({ label, approver_kind, approver_id, min_base_salary, currency, department_id }) =>
      ({ label, approver_kind, approver_id, min_base_salary, currency, department_id }))))
      .catch((caught) => setMessage({ text: errorMessage(caught, "Could not load the approvers."), error: true }));
    api.members().then(setMembers).catch(() => setMembers([]));
    api.jobOptions().then((o) => setDepartments(o.departments.map((d) => ({ id: String(d.id), name: String(d.name) })))).catch(() => setDepartments([]));
  }, []);
  if (!rules) return message ? <p className="error">{message.text}</p> : <p>Loading…</p>;

  const change = (index: number, patch: Partial<ApprovalRule>) => {
    setRules((rows) => rows!.map((row, i) => (i === index ? { ...row, ...patch } : row)));
    setMessage(null);
  };
  const move = (index: number, by: number) => setRules((rows) => {
    const next = [...rows!];
    const [row] = next.splice(index, 1);
    next.splice(index + by, 0, row!);
    return next;
  });
  return (
    <section className="card notes-card settings-section" id="offer-approvals">
      <h2>Who approves offers</h2>
      <p className="muted">
        Approvers decide in this order, each told by email when it is their turn and reminded a day later. A step can apply only
        above a base salary or only to one department. Whoever drafted an offer never approves it. With no steps, any owner or
        administrator other than the author approves.
      </p>
      <ol className="rule-list">
        {rules.map((rule, index) => (
          <li key={index} className="rule-row">
            <div className="pair">
              <div>
                <label htmlFor={`rule-${index}-who`}>Step {index + 1}: who</label>
                <select id={`rule-${index}-who`} value={rule.approver_kind === "hiring_manager" ? "hiring_manager" : rule.approver_id ?? ""}
                  onChange={(e) => change(index, e.target.value === "hiring_manager"
                    ? { approver_kind: "hiring_manager", approver_id: null }
                    : { approver_kind: "member", approver_id: e.target.value || null })}>
                  <option value="hiring_manager">The job's hiring manager</option>
                  <option value="" disabled>A named person:</option>
                  {members.map((m) => <option key={m.user_id} value={m.user_id}>{m.full_name ?? m.email}</option>)}
                </select>
              </div>
              <div>
                <label htmlFor={`rule-${index}-label`}>Called (optional)</label>
                <input id={`rule-${index}-label`} maxLength={80} value={rule.label ?? ""} placeholder="Finance"
                  onChange={(e) => change(index, { label: e.target.value || null })} />
              </div>
            </div>
            <div className="pair">
              <div className="pair">
                <div>
                  <label htmlFor={`rule-${index}-min`}>Only from base pay of</label>
                  <input id={`rule-${index}-min`} type="number" min={0} value={rule.min_base_salary ?? ""}
                    onChange={(e) => change(index, { min_base_salary: e.target.value || null, currency: e.target.value ? rule.currency ?? "GBP" : null })} />
                </div>
                <div>
                  <label htmlFor={`rule-${index}-currency`}>Currency</label>
                  <input id={`rule-${index}-currency`} maxLength={3} value={rule.currency ?? ""} disabled={!rule.min_base_salary}
                    onChange={(e) => change(index, { currency: e.target.value.toUpperCase() || null })} />
                </div>
              </div>
              <div>
                <label htmlFor={`rule-${index}-dept`}>Only for</label>
                <select id={`rule-${index}-dept`} value={rule.department_id ?? ""} onChange={(e) => change(index, { department_id: e.target.value || null })}>
                  <option value="">Every department</option>
                  {departments.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
                </select>
              </div>
            </div>
            <div className="job-actions">
              <button type="button" className="link" disabled={index === 0} onClick={() => move(index, -1)}>Move up</button>
              <button type="button" className="link" disabled={index === rules.length - 1} onClick={() => move(index, 1)}>Move down</button>
              <button type="button" className="link" onClick={() => setRules((rows) => rows!.filter((_, i) => i !== index))}>Remove step</button>
            </div>
          </li>
        ))}
      </ol>
      <button type="button" className="secondary" onClick={() => setRules((rows) => [...rows!, { approver_kind: "hiring_manager", approver_id: null, label: null, min_base_salary: null, currency: null, department_id: null }])}>
        Add a step
      </button>
      <div className="job-actions">
        <button type="button" onClick={() => {
          offersApi.saveRules(rules).then(() => setMessage({ text: "Saved. Offers submitted from now follow these steps.", error: false }))
            .catch((caught) => setMessage({ text: errorMessage(caught, "Could not save."), error: true }));
        }}>Save approvers</button>
        {message && <span className={message.error ? "error" : "muted"} role="status">{message.text}</span>}
      </div>
    </section>
  );
}

export function OnboardingChecklistSettings() {
  const [items, setItems] = useState<ChecklistItem[] | null>(null);
  const [message, setMessage] = useState<{ text: string; error: boolean } | null>(null);
  useEffect(() => {
    offersApi.checklist().then((rows) => setItems(rows.map(({ title, for_candidate, due_days_before_start }) => ({ title, for_candidate, due_days_before_start }))))
      .catch((caught) => setMessage({ text: errorMessage(caught, "Could not load the checklist."), error: true }));
  }, []);
  if (!items) return message ? <p className="error">{message.text}</p> : <p>Loading…</p>;
  const change = (index: number, patch: Partial<ChecklistItem>) => { setItems((rows) => rows!.map((r, i) => (i === index ? { ...r, ...patch } : r))); setMessage(null); };
  return (
    <section className="card notes-card settings-section" id="onboarding-checklist">
      <h2>Start checklist</h2>
      <p className="muted">
        When an offer is accepted, the new starter gets this list. The team's items go to the job's recruiter; the new hire's
        appear in their candidate portal. Each is due some days before the start date, and the team is reminded a week and a day before.
      </p>
      <table className="checklist-table">
        <thead><tr><th>Item</th><th>Whose</th><th>Days before start</th><th><span className="sr-only">Remove</span></th></tr></thead>
        <tbody>{items.map((item, index) => (
          <tr key={index}>
            <td><input aria-label={`Item ${index + 1}`} maxLength={200} value={item.title} onChange={(e) => change(index, { title: e.target.value })} /></td>
            <td><select aria-label={`Whose is item ${index + 1}`} value={item.for_candidate ? "candidate" : "team"}
              onChange={(e) => change(index, { for_candidate: e.target.value === "candidate" })}>
              <option value="team">The team's</option><option value="candidate">The new hire's</option></select></td>
            <td><input aria-label={`Days before start for item ${index + 1}`} type="number" min={0} max={90} value={item.due_days_before_start ?? 3}
              onChange={(e) => change(index, { due_days_before_start: Number(e.target.value) })} /></td>
            <td><button type="button" className="link" onClick={() => setItems((rows) => rows!.filter((_, i) => i !== index))}>Remove</button></td>
          </tr>
        ))}</tbody>
      </table>
      <button type="button" className="secondary" onClick={() => setItems((rows) => [...rows!, { title: "", for_candidate: false, due_days_before_start: 3 }])}>Add an item</button>
      <div className="job-actions">
        <button type="button" disabled={!items.length || items.some((i) => !i.title.trim())} onClick={() => {
          offersApi.saveChecklist(items).then(() => setMessage({ text: "Saved. New starters from now get this list.", error: false }))
            .catch((caught) => setMessage({ text: errorMessage(caught, "Could not save."), error: true }));
        }}>Save checklist</button>
        {message && <span className={message.error ? "error" : "muted"} role="status">{message.text}</span>}
      </div>
    </section>
  );
}
