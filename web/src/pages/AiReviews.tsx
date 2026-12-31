/**
 * Human review of high-risk model output.
 *
 * The database will not record a decision a high-risk model drove until a
 * person has reviewed that exact run, so this screen is the only way such a
 * model can be used at all. It leads with the explanation rather than the
 * score: a reviewer who can only see a number can only agree with it.
 */

import { useEffect, useRef, useState, type FormEvent } from "react";
import { Link } from "react-router";
import { ai, actionLabels, purposeLabels, type NewReview, type QueueItem, type QueueState, type RunDetail } from "../api/ai";
import { api, errorMessage, type ReasonCode, type StageColumn } from "../api/client";
import { EmptyState, ErrorState, LoadingState, PageHeading, Skeleton, StatusBadge } from "../components/ui";
import { formatDateTime } from "../dates";

const states: [QueueState, string][] = [["pending", "Awaiting review"], ["reviewed", "Reviewed"], ["all", "All model output"]];
const percent = (value: string | number | null | undefined) =>
  value === null || value === undefined ? "—" : `${Math.round(Number(value) * 100)}%`;
const when = (value: string) => formatDateTime(value);

export function AiReviews() {
  const [state, setState] = useState<QueueState>("pending");
  const [items, setItems] = useState<QueueItem[] | null>(null);
  const [error, setError] = useState("");
  const [version, setVersion] = useState(0);
  const [selected, setSelected] = useState<string | null>(null);
  const [flash, setFlash] = useState("");
  useEffect(() => {
    let live = true;
    setItems(null); setError("");
    ai.queue(state).then(rows => { if (live) setItems(rows); })
      .catch(e => { if (live) setError(errorMessage(e, "Could not load reviews.")); });
    return () => { live = false; };
  }, [state, version]);

  return <div className="page">
    <PageHeading eyebrow="Human oversight" title="AI reviews"
      description="Output from high-risk AI systems about candidates you can access. Nothing a high-risk model suggests takes effect until a person reviews it here." />
    <div className="workflow-toolbar">
      <label>Show<select value={state} onChange={e => { setState(e.target.value as QueueState); setSelected(null); setFlash(""); }}>
        {states.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
      </select></label>
      <button className="secondary" onClick={() => setVersion(v => v + 1)}>Refresh</button>
    </div>
    {flash && <p role="status" className="flash">{flash}</p>}
    {error && <ErrorState message={error} onRetry={() => setVersion(v => v + 1)} />}
    {!items && !error && <Skeleton label="Loading model output…" shape="table" count={5} />}
    {items && !items.length && <EmptyState icon="shield" title={state === "pending" ? "Nothing waiting for review" : "No model output yet"}
      description={state === "pending" ? "When a high-risk AI system scores an application you can access, it appears here." : "Nothing matches this view."} />}
    {items && !!items.length && <section className="panel"><div className="table-scroll"><table>
      <thead><tr><th>Candidate</th><th>Job</th><th>AI system</th><th>Score</th><th>Scored</th><th>Status</th><th><span className="sr-only">Open</span></th></tr></thead>
      <tbody>{items.map(item => <tr key={item.model_run_id} aria-selected={selected === item.model_run_id}>
        <td><Link to={`/candidates/${item.candidate_id}`}>{item.candidate_name ?? "Unnamed candidate"}</Link><small>{item.stage_name ?? item.application_status}</small></td>
        <td>{item.job_title}</td>
        <td>{item.model_name} <small>v{item.model_version} · {item.risk_tier} risk</small></td>
        <td>{percent(item.score)}</td>
        <td>{when(item.started_at)}</td>
        <td><StatusBadge value={item.decided ? "completed" : item.last_review_action ? item.last_review_action : "needs_review"} /></td>
        <td><button className="secondary" onClick={() => { setSelected(item.model_run_id); setFlash(""); }}>
          {item.can_review && !item.decided ? "Review" : "View"}{" "}<span className="sr-only">output for {item.candidate_name ?? "candidate"}</span></button></td>
      </tr>)}</tbody>
    </table></div></section>}
    {selected && <RunPanel key={selected} runId={selected} onClose={() => setSelected(null)}
      onReviewed={message => { setFlash(message); setSelected(null); setVersion(v => v + 1); }} />}
  </div>;
}

function RunPanel({ runId, onClose, onReviewed }: { runId: string; onClose: () => void; onReviewed: (message: string) => void }) {
  const [run, setRun] = useState<RunDetail | null>(null);
  const [error, setError] = useState("");
  const [version, setVersion] = useState(0);
  useEffect(() => {
    let live = true;
    setError("");
    ai.run(runId).then(detail => { if (live) setRun(detail); })
      .catch(e => { if (live) setError(errorMessage(e, "Could not load this output.")); });
    return () => { live = false; };
  }, [runId, version]);
  if (error) return <section className="card notes-card"><ErrorState message={error} onRetry={() => setVersion(v => v + 1)} /></section>;
  if (!run) return <section className="card notes-card"><LoadingState label="Loading the explanation…" /></section>;
  const reviewable = run.can_review && !run.decided && run.status === "succeeded";

  return <section className="card notes-card" aria-labelledby="run-heading">
    <div className="entry-head"><h2 id="run-heading">{run.candidate_name ?? "Unnamed candidate"} · {run.job_title}</h2>
      <button className="secondary" onClick={onClose}>Close</button></div>
    <p>{run.model_name} v{run.model_version} ({purposeLabels[run.purpose]}, {run.risk_tier} risk) scored this application <strong>{percent(run.score)}</strong> on {when(run.started_at)}.
      {run.documentation_url && /^https?:\/\//i.test(run.documentation_url) && <> <a href={run.documentation_url} target="_blank" rel="noreferrer">Model documentation</a>.</>}</p>

    {run.status !== "succeeded" && <p className="error" role="status">This run {run.status.replace(/_/g, " ")}{run.status_reason ? `: ${run.status_reason}` : "."}</p>}

    <h3>Why this score</h3>
    {run.factors.length ? <div className="table-scroll"><table>
      <thead><tr><th>Factor</th><th>Weight</th><th>Assessed</th><th>Contribution</th><th>Evidence from the application</th></tr></thead>
      <tbody>{run.factors.map(f => <tr key={f.factor_key}><td>{f.factor_label}</td><td>{percent(f.weight)}</td><td>{percent(f.value)}</td><td>{percent(f.contribution)}</td><td>{f.evidence ?? "—"}</td></tr>)}</tbody>
    </table></div> : <p className="error">This output has no explanation. Treat the score with caution, or set it aside.</p>}
    {run.output !== null && run.output !== undefined && <details><summary>Raw model output</summary><pre className="mono">{JSON.stringify(run.output, null, 2)}</pre></details>}

    {!!run.history.length && <><h3>Reviews</h3>{run.history.map(h => <div className="workflow-details" key={h.id}>
      <strong>{actionLabels[h.action]}</strong> by {h.reviewer_name ?? "a former member"} on {when(h.reviewed_at)}{h.rationale && <>: {h.rationale}</>}</div>)}</>}
    {!!run.decisions.length && <><h3>Decisions from this output</h3>{run.decisions.map(d => <div className="workflow-details" key={d.id}>
      {d.decision_type.replace(/_/g, " ")}{d.to_stage && ` to ${d.to_stage}`}{d.reason_label && ` (${d.reason_label})`} · {d.is_automated ? "system decision after review" : "reviewer's own decision"} · {when(d.occurred_at)}</div>)}</>}

    {reviewable ? <ReviewForm run={run} onReviewed={onReviewed} />
      : <p className="muted">{run.decided ? "A decision has been recorded from this output." : run.can_review ? "This output cannot be reviewed." : "You can see this output, but reviewing it needs permission to manage the job."}</p>}
  </section>;
}

type Outcome = "none" | "advance" | "reject";

export function ReviewForm({ run, onReviewed }: { run: RunDetail; onReviewed: (message: string) => void }) {
  const [action, setAction] = useState<NewReview["action"] | "">("");
  const [rationale, setRationale] = useState("");
  const [outcome, setOutcome] = useState<Outcome>("none");
  const [stage, setStage] = useState("");
  const [reason, setReason] = useState("");
  const [note, setNote] = useState("");
  const [stages, setStages] = useState<StageColumn[]>([]);
  const [reasons, setReasons] = useState<ReasonCode[]>([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const guard = useRef(false);
  const active = run.application_status === "active";

  useEffect(() => {
    if (!active) return;
    let live = true;
    Promise.all([api.board(run.job_id), api.reasonCodes("rejection")])
      .then(([board, codes]) => { if (live) { setStages(board.columns); setReasons(codes); } })
      .catch(() => { if (live) setError("Could not load stages and reasons. You can still record the review."); });
    return () => { live = false; };
  }, [run.job_id, active]);

  const current = stages.find(s => s.job_stage_id === run.job_stage_id);
  // Terminal stages are left out: a hire is not something to reach from a score review.
  const later = stages.filter(s => !s.is_terminal && (!current || s.stage_position > current.stage_position));
  const chosenReason = reasons.find(r => r.id === reason);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (guard.current || !action) return;
    guard.current = true; setBusy(true); setError("");
    const decision = action === "ignored" || outcome === "none" ? null
      : outcome === "advance" ? { type: "advance" as const, to_stage_id: stage, note: note || null }
      : { type: "reject" as const, reason_code_id: reason, note: note || null };
    try {
      const result = await ai.review(run.model_run_id, { action, rationale: rationale.trim() || null, decision });
      const who = run.candidate_name ?? "The candidate";
      onReviewed(result.decision
        ? `Review recorded. ${who} is now ${result.decision.status === "active" ? `in ${result.decision.current_stage_name}` : result.decision.status}.`
        : "Review recorded. No decision was made.");
    } catch (e) {
      setError(errorMessage(e, "Could not record the review."));
    } finally { guard.current = false; setBusy(false); }
  }

  return <form className="note-form" onSubmit={submit} aria-label="Record your review">
    <h3>Your review</h3>
    <fieldset disabled={busy}>
      <legend>Do you agree with this output?</legend>
      <label className="check"><input type="radio" name="action" value="accepted" checked={action === "accepted"} onChange={() => setAction("accepted")} />Accept it: the evidence supports the score</label>
      <label className="check"><input type="radio" name="action" value="overridden" checked={action === "overridden"} onChange={() => setAction("overridden")} />Override it: I reach a different conclusion</label>
      <label className="check"><input type="radio" name="action" value="ignored" checked={action === "ignored"} onChange={() => { setAction("ignored"); setOutcome("none"); }} />Set it aside: don't use this output</label>
      <label>Rationale{action === "overridden" ? " *" : ""}<textarea value={rationale} required={action === "overridden"} maxLength={4000}
        onChange={e => setRationale(e.target.value)} placeholder={action === "overridden" ? "What did the model get wrong?" : "Optional"} /></label>

      {action && action !== "ignored" && active && <>
        <label>Decision<select value={outcome} onChange={e => setOutcome(e.target.value as Outcome)}>
          <option value="none">No decision now</option>
          <option value="advance" disabled={!later.length}>Advance to a later stage</option>
          <option value="reject">Reject</option>
        </select></label>
        {outcome === "advance" && <label>Stage *<select required value={stage} onChange={e => setStage(e.target.value)}>
          <option value="">Choose…</option>{later.map(s => <option key={s.job_stage_id} value={s.job_stage_id}>{s.stage_name}</option>)}
        </select></label>}
        {outcome === "reject" && <label>Reason *<select required value={reason} onChange={e => setReason(e.target.value)}>
          <option value="">Choose…</option>{reasons.map(r => <option key={r.id} value={r.id}>{r.label}</option>)}
        </select></label>}
        {outcome !== "none" && <label>Note{chosenReason?.requires_note ? " *" : ""}<textarea value={note} required={!!chosenReason?.requires_note} maxLength={4000} onChange={e => setNote(e.target.value)} /></label>}
        {outcome !== "none" && <p className="muted">{action === "accepted"
          ? "Recorded as the AI system's decision, authorized by your review."
          : "Recorded as your own decision, linked to the output you overrode."}</p>}
      </>}
      {action && !active && <p className="muted">This application is closed, so this review records no decision.</p>}
      <div className="entry-actions"><button type="submit" disabled={!action || busy}>{busy ? "Recording…" : "Record review"}</button></div>
    </fieldset>
    {error && <p role="alert" className="error">{error}</p>}
  </form>;
}
