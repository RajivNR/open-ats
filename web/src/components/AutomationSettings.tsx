import { useEffect, useRef, useState, type FormEvent } from "react";
import { api, errorMessage, type JobSummary, type SearchHit } from "../api/client";
import { assigneeLabels, automation, branchLabels, conditionFieldLabels, describeRule, stageKindName, stageKinds, triggerLabels, type AutomationRule, type Condition, type RuleFields, type RunRow, type TestResult } from "../api/automation";
import { Link } from "react-router";
import { StatusBadge } from "./ui";
import { formatDateTime } from "../dates";

type Template = { id: string; name: string; is_active: boolean };

/** Titles repeat across jobs, so the reference and any status but open tell them apart. */
function jobOption(job: JobSummary): string {
  return [job.title, job.reference, job.status === "open" ? null : job.status.replace(/_/g, " ")].filter(Boolean).join(" · ");
}

const emptyRule: RuleFields = { name: "", trigger: "application_received", action: "email_candidate", delay_minutes: 0, conditions: [] };

/**
 * Follow-up automation. Rules are created switched off, act only on what happens
 * after they are switched on, and never decide anything about a candidate.
 */
export function AutomationSettings({ templates }: { templates: Template[] }) {
  const [rules, setRules] = useState<AutomationRule[] | null>(null);
  const [jobs, setJobs] = useState<JobSummary[]>([]);
  const [error, setError] = useState("");
  const [status, setStatus] = useState("");
  const [version, setVersion] = useState(0);
  const [editing, setEditing] = useState<AutomationRule | "new" | null>(null);
  const [busy, setBusy] = useState(false);
  const reload = () => setVersion(v => v + 1);
  useEffect(() => {
    let live = true;
    Promise.all([automation.rules(), api.jobs()]).then(([r, j]) => { if (live) { setRules(r); setJobs(j); setError(""); } })
      .catch(e => { if (live) setError(errorMessage(e, "Could not load automation.")); });
    return () => { live = false; };
  }, [version]);

  async function act(run: () => Promise<string>) {
    if (busy) return;
    setBusy(true); setStatus("");
    try { setStatus(await run()); reload(); }
    catch (e) { setStatus(errorMessage(e, "Could not update the rule.")); }
    finally { setBusy(false); }
  }

  return <section className="card notes-card"><h2>Automation</h2>
    <p>Send a templated email or create a follow-up when something happens in a pipeline. A rule acts only on events after it is switched on, and every action is checked again when it runs: nothing is sent to a candidate who has moved on, been erased or withdrawn consent. Automation never moves, rejects or hires anyone.</p>
    <p className="muted">Templates can use {"{{candidate_first_name}}"}, {"{{candidate_name}}"}, {"{{job_title}}"} and {"{{organization_name}}"}. Follow-up titles can use {"{{candidate_name}}"} and {"{{job_title}}"}. The worker runs rules about once a minute and sends the emails they queue.</p>
    {error && <p role="alert" className="error">{error} <button onClick={reload}>Retry</button></p>}
    <div className="entry-actions">
      <button disabled={busy} onClick={() => setEditing("new")}>Create a rule</button>
      <button className="secondary" disabled={busy} onClick={() => void act(async () => {
        const r = await automation.runNow();
        return `Ran now: ${r.done} done, ${r.skipped} skipped, ${r.cancelled} cancelled.`;
      })}>Run rules now</button>
    </div>
    {status && <p role="status">{status}</p>}
    {editing && <RuleEditor key={editing === "new" ? "new" : editing.id} rule={editing === "new" ? undefined : editing}
      templates={templates} jobs={jobs} onCancel={() => setEditing(null)} onSaved={() => { setEditing(null); reload(); }} />}
    {rules?.map(rule => <details className="workflow-details" key={`${rule.id}-${version}`}>
      <summary>{rule.name} <StatusBadge value={rule.is_active ? "on" : "off"} /> · {rule.done} done · {rule.skipped} skipped{rule.scheduled ? ` · ${rule.scheduled} waiting` : ""}</summary>
      <p>{describeRule(rule)}</p>
      {rule.is_active && rule.activated_at && <p className="muted">Switched on by {rule.activated_by_name ?? "a former administrator"} on {formatDateTime(rule.activated_at)}. Emails are sent as them.</p>}
      <div className="entry-actions">
        {rule.is_active
          ? <button className="secondary" disabled={busy} onClick={() => void act(async () => { await automation.setActive(rule.id, false); return `${rule.name} is off. Anything it had waiting was cancelled.`; })}>Switch off {rule.name}</button>
          : <>
            <button disabled={busy} onClick={() => void act(async () => { await automation.setActive(rule.id, true); return `${rule.name} is on, from now.`; })}>Switch on {rule.name}</button>
            <button className="secondary" disabled={busy} onClick={() => setEditing(rule)}>Edit {rule.name}</button>
          </>}
      </div>
      {rule.is_active && <p className="muted">Switch the rule off to change it.</p>}
      <TestRun rule={rule} />
      <RunLog ruleId={rule.id} />
    </details>)}
    {rules && !rules.length && <p>No automation rules yet.</p>}
    {rules && !!rules.length && <RunHistory />}
  </section>;
}

function RunLog({ ruleId }: { ruleId: string }) {
  const [runs, setRuns] = useState<RunRow[] | null>(null);
  const [error, setError] = useState("");
  return <details><summary onClick={() => { if (!runs) automation.runs(ruleId).then(setRuns).catch(e => setError(errorMessage(e, "Could not load runs."))); }}>What this rule did</summary>
    {error && <p role="alert" className="error">{error}</p>}
    {runs && !runs.length && <p>Nothing yet.</p>}
    {runs && !!runs.length && <div className="table-scroll"><table>
      <thead><tr><th>Candidate</th><th>Job</th><th>Triggered</th><th>Result</th><th>When</th></tr></thead>
      <tbody>{runs.map(run => <tr key={run.id}>
        <td><Link to={`/candidates/${run.candidate_id}`}>{run.candidate_name ?? "Unnamed candidate"}</Link></td><td>{run.job_title}</td>
        <td>{formatDateTime(run.event_at)}</td>
        <td><StatusBadge value={run.status === "done" ? "completed" : run.status === "scheduled" ? "scheduled" : "cancelled"} /> {run.outcome ?? "Waiting"}{run.branch === "otherwise" && " (otherwise step)"}
          {run.message_id && <> · <Link to={`/candidates/${run.candidate_id}?tab=messages`}>View email</Link></>}</td>
        <td>{formatDateTime(run.finished_at ?? run.due_at)}</td>
      </tr>)}</tbody>
    </table></div>}
  </details>;
}

export function RuleEditor({ rule, templates, jobs, onSaved, onCancel }: {
  rule?: AutomationRule; templates: Template[]; jobs: JobSummary[]; onSaved: () => void; onCancel: () => void;
}) {
  const [fields, setFields] = useState<RuleFields>(rule ? {
    name: rule.name, trigger: rule.trigger, job_id: rule.job_id, stage_kind: rule.stage_kind, idle_days: rule.idle_days,
    overdue_hours: rule.overdue_hours, action: rule.action, delay_minutes: rule.delay_minutes, template_id: rule.template_id,
    assignee: rule.assignee, task_title: rule.task_title, conditions: rule.conditions ?? [],
    else_action: rule.else_action, else_template_id: rule.else_template_id, else_assignee: rule.else_assignee,
    else_task_title: rule.else_task_title,
  } : emptyRule);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const guard = useRef(false);
  const set = (patch: Partial<RuleFields>) => setFields(current => ({ ...current, ...patch }));
  const feedback = fields.trigger === "feedback_overdue";
  const stageTrigger = fields.trigger === "stage_entered" || fields.trigger === "stage_idle";
  // A missed requirement is reviewed by a person; automation never writes to
  // the candidate about it, so the only action is a follow-up.
  const missed = fields.trigger === "requirement_missed";

  function changeTrigger(trigger: RuleFields["trigger"]) {
    set({
      trigger,
      stage_kind: trigger === "stage_entered" || trigger === "stage_idle" ? fields.stage_kind : null,
      idle_days: trigger === "stage_idle" ? (fields.idle_days ?? 5) : null,
      overdue_hours: trigger === "feedback_overdue" ? (fields.overdue_hours ?? 24) : null,
      // Overdue feedback only ever reminds the interviewer who owes it.
      ...(trigger === "feedback_overdue"
        ? { action: "follow_up_task" as const, assignee: "interviewer" as const, template_id: null, task_title: fields.task_title ?? "Submit feedback for {{candidate_name}}" }
        : fields.assignee === "interviewer" ? { assignee: "job_owner" as const } : {}),
      // A missed requirement is looked at by a person, never emailed about.
      ...(trigger === "requirement_missed"
        ? { action: "follow_up_task" as const, template_id: null, assignee: fields.assignee && fields.assignee !== "interviewer" ? fields.assignee : "job_recruiter" as const, task_title: fields.task_title ?? "Review {{candidate_name}}’s answers for {{job_title}}" }
        : {}),
    });
  }

  function changeAction(action: RuleFields["action"]) {
    set(action === "email_candidate"
      ? { action, assignee: null, task_title: null }
      : { action, template_id: null, assignee: fields.assignee ?? "job_owner", task_title: fields.task_title ?? "Follow up with {{candidate_name}}" });
  }

  async function submit(event: FormEvent) {
    event.preventDefault(); if (guard.current) return;
    guard.current = true; setBusy(true); setError("");
    try {
      const conditions = (fields.conditions ?? []).map(c => ({ ...c, key: c.field === "candidate_field" || c.field === "job_field" ? c.key : null }));
      const body: RuleFields = { ...fields, job_id: fields.job_id || null, stage_kind: fields.stage_kind || null, template_id: fields.template_id || null,
        conditions, else_action: conditions.length ? fields.else_action || null : null, else_template_id: fields.else_template_id || null };
      if (rule) await automation.edit(rule.id, body); else await automation.create(body);
      onSaved();
    } catch (e) { setError(errorMessage(e, "Could not save the rule.")); }
    finally { guard.current = false; setBusy(false); }
  }

  return <form className="note-form" onSubmit={submit} aria-label={rule ? `Edit ${rule.name}` : "New automation rule"}>
    <h3>{rule ? `Edit ${rule.name}` : "New rule"}</h3>
    <fieldset disabled={busy}><div className="form-grid">
      <label>Rule name *<input required maxLength={200} value={fields.name} onChange={e => set({ name: e.target.value })} /></label>
      <label>When *<select value={fields.trigger} onChange={e => changeTrigger(e.target.value as RuleFields["trigger"])}>
        {Object.entries(triggerLabels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
      </select></label>
      {stageTrigger && <label>Stage<select value={fields.stage_kind ?? ""} onChange={e => set({ stage_kind: (e.target.value || null) as RuleFields["stage_kind"] })}>
        <option value="">Any stage</option>{stageKinds.map(kind => <option key={kind} value={kind}>{stageKindName(kind)}</option>)}
      </select></label>}
      {fields.trigger === "stage_idle" && <label>Days waiting *<input type="number" required min={1} max={365} value={fields.idle_days ?? ""} onChange={e => set({ idle_days: Number(e.target.value) || null })} /></label>}
      {feedback && <label>Hours after the interview *<input type="number" required min={1} max={720} value={fields.overdue_hours ?? ""} onChange={e => set({ overdue_hours: Number(e.target.value) || null })} /></label>}
      <label>Job<select value={fields.job_id ?? ""} onChange={e => set({ job_id: e.target.value || null })}>
        <option value="">Every job</option>{jobs.map(job => <option key={job.job_id} value={job.job_id}>{jobOption(job)}</option>)}
      </select></label>
      <label>Then *<select value={fields.action} disabled={feedback || missed} onChange={e => changeAction(e.target.value as RuleFields["action"])}>
        <option value="email_candidate">Email the candidate</option><option value="follow_up_task">Create a follow-up</option>
      </select></label>
      {missed && <p className="form-hint">A missed requirement never rejects anyone and is never emailed about. Someone reviews the answers and decides.</p>}
      {fields.action === "email_candidate" ? <label>Email template *<select required value={fields.template_id ?? ""} onChange={e => set({ template_id: e.target.value || null })}>
        <option value="">Choose…</option>{templates.filter(t => t.is_active || t.id === fields.template_id).map(t => <option key={t.id} value={t.id}>{t.name}</option>)}
      </select></label> : <>
        <label>Assign to *<select value={fields.assignee ?? ""} disabled={feedback} onChange={e => set({ assignee: e.target.value as RuleFields["assignee"] })}>
          {Object.entries(assigneeLabels).filter(([value]) => feedback === (value === "interviewer")).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </select></label>
        <label>Follow-up title *<input required maxLength={200} value={fields.task_title ?? ""} onChange={e => set({ task_title: e.target.value })} /></label>
      </>}
      <label>Wait before acting (minutes)<input type="number" min={0} max={43200} value={fields.delay_minutes ?? 0} onChange={e => set({ delay_minutes: Number(e.target.value) || 0 })} /></label>
    </div>
      <RuleConditions fields={fields} set={set} templates={templates} feedback={feedback} missed={missed} />
      <div className="entry-actions"><button type="submit">{busy ? "Saving…" : "Save rule"}</button><button type="button" className="secondary" onClick={onCancel}>Cancel</button></div>
    </fieldset>
    <p className="muted">Saved rules start switched off.</p>
    {error && <p role="alert" className="error">{error}</p>}
  </form>;
}

const isCustom = (field: Condition["field"]) => field === "candidate_field" || field === "job_field";

/**
 * "Only when" conditions and the "otherwise" step (0131). Conditions are
 * checked when the rule acts, not when the event happens.
 */
function RuleConditions({ fields, set, templates, feedback, missed }: {
  fields: RuleFields; set: (patch: Partial<RuleFields>) => void; templates: Template[]; feedback: boolean; missed: boolean;
}) {
  const conditions = fields.conditions ?? [];
  const update = (index: number, patch: Partial<Condition>) =>
    set({ conditions: conditions.map((c, n) => n === index ? { ...c, ...patch } : c) });
  const remove = (index: number) => {
    const next = conditions.filter((_, n) => n !== index);
    set({ conditions: next, ...(next.length ? {} : { else_action: null, else_template_id: null, else_assignee: null, else_task_title: null }) });
  };
  function changeField(index: number, field: Condition["field"]) {
    const current = conditions[index];
    if (!current) return;
    update(index, { field, key: isCustom(field) ? (current.key ?? "") : null, value: field === "prospect" ? "true" : current.field === "prospect" ? "" : current.value });
  }
  function changeElse(value: string) {
    if (value === "email_candidate") set({ else_action: "email_candidate", else_assignee: null, else_task_title: null });
    else if (value === "follow_up_task") set({
      else_action: "follow_up_task", else_template_id: null,
      else_assignee: feedback ? "interviewer" : (fields.else_assignee && fields.else_assignee !== "interviewer" ? fields.else_assignee : "job_owner"),
      else_task_title: fields.else_task_title ?? "Follow up with {{candidate_name}}",
    });
    else set({ else_action: null, else_template_id: null, else_assignee: null, else_task_title: null });
  }
  return <fieldset className="rule-conditions">
    <legend>Only when</legend>
    <p className="form-hint">Leave empty to act every time. Every condition must hold at the moment the rule acts; text matches ignore capital letters.</p>
    {conditions.map((condition, index) => <div className="condition-row" key={index} role="group" aria-label={`Condition ${index + 1}`}>
      <label>Field<select value={condition.field} onChange={e => changeField(index, e.target.value as Condition["field"])}>
        {Object.entries(conditionFieldLabels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
      </select></label>
      {isCustom(condition.field) && <label>Field key<input required pattern="[a-z][a-z0-9_]*" maxLength={40} value={condition.key ?? ""} onChange={e => update(index, { key: e.target.value })} /></label>}
      <label>Match<select value={condition.op ?? "is"} onChange={e => update(index, { op: e.target.value as Condition["op"] })}>
        <option value="is">is</option><option value="is_not">is not</option>
      </select></label>
      {condition.field === "prospect"
        ? <label>Value<select value={condition.value} onChange={e => update(index, { value: e.target.value })}><option value="true">Yes</option><option value="false">No</option></select></label>
        : <label>Value<input required maxLength={200} value={condition.value} onChange={e => update(index, { value: e.target.value })} /></label>}
      <button type="button" className="secondary" onClick={() => remove(index)}>Remove condition {index + 1}</button>
    </div>)}
    {conditions.length < 10 && <button type="button" className="secondary" onClick={() => set({ conditions: [...conditions, { field: "tag", op: "is", value: "" }] })}>Add a condition</button>}
    {!!conditions.length && <div className="form-grid">
      <label>Otherwise<select value={fields.else_action ?? ""} onChange={e => changeElse(e.target.value)}>
        <option value="">Do nothing</option>
        {!feedback && !missed && <option value="email_candidate">Email the candidate</option>}
        <option value="follow_up_task">Create a follow-up</option>
      </select></label>
      {fields.else_action === "email_candidate" && <label>Otherwise template *<select required value={fields.else_template_id ?? ""} onChange={e => set({ else_template_id: e.target.value || null })}>
        <option value="">Choose…</option>{templates.filter(t => t.is_active || t.id === fields.else_template_id).map(t => <option key={t.id} value={t.id}>{t.name}</option>)}
      </select></label>}
      {fields.else_action === "follow_up_task" && <>
        <label>Otherwise assign to *<select value={fields.else_assignee ?? ""} disabled={feedback} onChange={e => set({ else_assignee: e.target.value as RuleFields["assignee"] })}>
          {Object.entries(assigneeLabels).filter(([value]) => feedback === (value === "interviewer")).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </select></label>
        <label>Otherwise follow-up title *<input required maxLength={200} value={fields.else_task_title ?? ""} onChange={e => set({ else_task_title: e.target.value })} /></label>
      </>}
    </div>}
  </fieldset>;
}

const verdicts: Record<string, string> = {
  main: "Would take the main step",
  otherwise: "Would take the otherwise step",
  none: "Would skip: the conditions do not match",
};

/** Run the rule on one candidate and show what it would do. Nothing is kept. */
function TestRun({ rule }: { rule: AutomationRule }) {
  const [query, setQuery] = useState("");
  const [hits, setHits] = useState<SearchHit[] | null>(null);
  const [result, setResult] = useState<(TestResult & { name: string }) | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  async function find(event: FormEvent) {
    event.preventDefault();
    if (!query.trim() || busy) return;
    setBusy(true); setError(""); setResult(null);
    try { setHits((await api.searchCandidates({ q: query.trim(), limit: 5 })).hits); }
    catch (e) { setError(errorMessage(e, "Could not search candidates.")); }
    finally { setBusy(false); }
  }
  async function run(hit: SearchHit) {
    if (busy) return;
    setBusy(true); setError("");
    try { setResult({ ...(await automation.test(rule.id, { candidate_id: hit.candidate_id })), name: hit.name ?? "Unnamed candidate" }); }
    catch (e) { setError(errorMessage(e, "Could not test the rule.")); }
    finally { setBusy(false); }
  }
  const verdict = result && (result.status === "done" ? verdicts[result.branch ?? "main"]
    : result.branch === "none" ? verdicts.none : result.status === "cancelled" ? "Would not act" : "Would skip");
  return <details><summary>Test on a candidate</summary>
    <p className="muted">Runs this rule on one of their applications, exactly as it would run, then undoes it. Nothing is sent, created or recorded.</p>
    <form className="automation-test-search" onSubmit={find} role="search" aria-label={`Find a candidate to test ${rule.name}`}>
      <label>Candidate<input value={query} onChange={e => setQuery(e.target.value)} placeholder="Name or email" /></label>
      <button type="submit" className="secondary" disabled={busy}>Find</button>
    </form>
    {error && <p role="alert" className="error">{error}</p>}
    {hits && !hits.length && <p>No candidates match.</p>}
    {hits && !!hits.length && <ul className="automation-test-hits">{hits.map(hit => <li key={hit.candidate_id}>
      <button type="button" className="secondary" disabled={busy} onClick={() => void run(hit)}>Test on {hit.name ?? "Unnamed candidate"}</button>
      {hit.current_title && <span className="muted"> {hit.current_title}</span>}
    </li>)}</ul>}
    {result && <div className="automation-test-result" role="status">
      <p><strong>{verdict}</strong> for {result.name} · {result.job_title}</p>
      {result.outcome && <p>{result.outcome}</p>}
      {result.subject && <dl>
        <dt>To</dt><dd>{result.recipient}</dd>
        <dt>Subject</dt><dd>{result.subject}</dd>
        <dt>Message</dt><dd className="automation-test-body">{result.body}</dd>
      </dl>}
      {result.task_title && <p>Follow-up for {result.assignee_name ?? "someone"}: “{result.task_title}”</p>}
      {result.notes.map(note => <p className="muted" key={note}>{note}</p>)}
    </div>}
  </details>;
}

/** Every rule's runs in one list, newest first. */
function RunHistory() {
  const [open, setOpen] = useState(false);
  const [status, setStatus] = useState<RunRow["status"] | "">("");
  const [runs, setRuns] = useState<RunRow[] | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    if (!open) return;
    let live = true;
    automation.allRuns(status || undefined).then(r => { if (live) { setRuns(r); setError(""); } })
      .catch(e => { if (live) setError(errorMessage(e, "Could not load the run history.")); });
    return () => { live = false; };
  }, [open, status]);
  return <details className="workflow-details" onToggle={e => setOpen((e.currentTarget as HTMLDetailsElement).open)}>
    <summary>Run history across all rules</summary>
    <label>Show<select value={status} onChange={e => setStatus(e.target.value as RunRow["status"] | "")}>
      <option value="">Everything</option><option value="scheduled">Waiting</option><option value="done">Done</option>
      <option value="skipped">Skipped</option><option value="cancelled">Cancelled</option>
    </select></label>
    {error && <p role="alert" className="error">{error}</p>}
    {runs && !runs.length && <p>Nothing here yet.</p>}
    {runs && !!runs.length && <div className="table-scroll"><table>
      <thead><tr><th>Rule</th><th>Candidate</th><th>Job</th><th>Path</th><th>Result</th><th>When</th></tr></thead>
      <tbody>{runs.map(run => <tr key={run.id}>
        <td>{run.rule_name}</td>
        <td><Link to={`/candidates/${run.candidate_id}`}>{run.candidate_name ?? "Unnamed candidate"}</Link></td>
        <td>{run.job_title}</td>
        <td>{run.branch ? branchLabels[run.branch] : "Not yet"}</td>
        <td><StatusBadge value={run.status === "done" ? "completed" : run.status === "scheduled" ? "scheduled" : "cancelled"} /> {run.outcome ?? "Waiting"}</td>
        <td>{formatDateTime(run.finished_at ?? run.due_at)}</td>
      </tr>)}</tbody>
    </table></div>}
  </details>;
}
