/**
 * Closing a job properly (migration 0092): say how it ended, settle everyone
 * still in its pipeline, and tell the team, in one step that happens all
 * together or not at all.
 *
 * People are rejected with a reason, as anywhere else, and may be emailed from
 * a template. Anyone who agreed to be kept on file can go to a talent pool
 * first, whether or not they are rejected. Nobody is left in a closed job by
 * accident: the list shows who is still there before anything is closed.
 */

import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router";
import { ApiError, api, errorMessage, type JobDetail, type ReasonCode } from "../api/client";
import { OUTCOMES, jobHealthApi, type CloseOutPlan, type CloseOutResult, type CloseOutcome } from "../api/jobs";
import { LoadingState } from "./ui";

const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

/** What happened, in a sentence or two, for the page to show after closing. */
export function closeOutSummary(result: CloseOutResult, poolName?: string): string {
  const said = [`${OUTCOMES.find((o) => o.value === result.status)?.label ?? "Closed"}.`];
  if (result.rejected) {
    const emailed = result.emailed ? `, ${result.emailed} by email` : "";
    said.push(`${plural(result.rejected, "person", "people")} told it is not going further${emailed}.`);
  }
  if (result.not_emailed) said.push(`${plural(result.not_emailed, "person", "people")} could not be emailed.`);
  if (result.pooled) said.push(`${plural(result.pooled, "person", "people")} kept on file${poolName ? ` in ${poolName}` : ""}.`);
  if (result.already_pooled) said.push(`${plural(result.already_pooled, "person", "people")} already there.`);
  if (result.pool_refused) said.push(`${plural(result.pool_refused, "person", "people")} not kept: they have not agreed to it.`);
  if (result.notified) said.push(`${plural(result.notified, "teammate")} told by email.`);
  return said.join(" ");
}

export function JobCloseOut({ job, onClosed, onCancel }: {
  job: JobDetail;
  onClosed: (result: CloseOutResult, summary: string) => void;
  onCancel: () => void;
}) {
  const [plan, setPlan] = useState<CloseOutPlan | null>(null);
  const [codes, setCodes] = useState<ReasonCode[]>([]);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [outcome, setOutcome] = useState<CloseOutcome | null>(null);
  const [reason, setReason] = useState("");
  const [rejecting, setRejecting] = useState<Set<string>>(new Set());
  const [keeping, setKeeping] = useState<Set<string>>(new Set());
  const [code, setCode] = useState("");
  const [note, setNote] = useState("");
  const [template, setTemplate] = useState("");
  const [pool, setPool] = useState("");
  const [notify, setNotify] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let live = true;
    Promise.all([jobHealthApi.closeOutPlan(job.job_id), api.reasonCodes("rejection")])
      .then(([found, reasons]) => {
        if (!live) return;
        setPlan(found);
        setCodes(reasons);
        // Filled is the likely answer once every opening has someone.
        if (found.hires >= found.openings && found.hires > 0) setOutcome("filled");
        // Everyone still there is rejected unless someone says otherwise.
        setRejecting(new Set(found.still_open.map((person) => person.application_id)));
        // An automation already emails the rejected: do not send a second one.
        const rejection = found.templates.find((item) => item.kind === "rejection");
        setTemplate(found.rejection_automation ? "" : rejection?.id ?? "");
        if (found.pools.length === 1) setPool(found.pools[0]!.id);
      })
      .catch((caught) => { if (live) setLoadError(errorMessage(caught, "Could not load who is still in this job.")); });
    return () => { live = false; };
  }, [job.job_id]);

  const selectedCode = codes.find((item) => item.id === code) ?? null;
  const people = plan?.still_open ?? [];
  const keptCandidates = useMemo(
    () => people.filter((person) => keeping.has(person.application_id)).map((person) => person.candidate_id),
    [people, keeping],
  );

  if (loadError) return <section className="card close-out"><p className="error" role="alert">{loadError}</p>
    <button type="button" className="link" onClick={onCancel}>Back</button></section>;
  if (!plan) return <section className="card close-out"><LoadingState label="Checking who is still in this job…" /></section>;

  const toggle = (set: Set<string>, id: string, on: boolean) => {
    const next = new Set(set);
    if (on) next.add(id); else next.delete(id);
    return next;
  };
  const chooseOutcome = (value: CloseOutcome) => {
    // Pausing rarely means telling people no; the other endings usually do.
    if (value === "on_hold" && outcome !== "on_hold") setRejecting(new Set());
    if (value !== "on_hold" && outcome === "on_hold") setRejecting(new Set(people.map((person) => person.application_id)));
    setOutcome(value);
  };

  const rejectCount = rejecting.size;
  const problem = !outcome ? "Choose how the job ended."
    : rejectCount && !code ? "Choose why the people still in it are not going further."
      : rejectCount && selectedCode?.requires_note && !note.trim() ? "This reason needs a note."
        : keptCandidates.length && !pool ? "Choose the talent pool to keep people in."
          : null;
  const action = outcome === "on_hold" ? "Put on hold" : `Mark as ${OUTCOMES.find((o) => o.value === outcome)?.label.toLowerCase() ?? "closed"}`;

  async function submit() {
    if (!outcome || problem) return;
    setBusy(true);
    setError(null);
    try {
      const result = await jobHealthApi.closeOut(job.job_id, {
        outcome,
        reason: reason.trim() || null,
        reject_application_ids: [...rejecting],
        reason_code_id: rejectCount ? code : null,
        note: rejectCount ? note.trim() || null : null,
        template_id: rejectCount ? template || null : null,
        pool_id: keptCandidates.length ? pool : null,
        pool_candidate_ids: keptCandidates,
        notify_team: notify,
      });
      onClosed(result, closeOutSummary(result, plan?.pools.find((item) => item.id === pool)?.name));
    } catch (caught) {
      const cause = caught instanceof ApiError ? (caught.details?.cause as { message?: string } | string | undefined) : undefined;
      const why = typeof cause === "string" ? cause : cause?.message;
      setError(`${errorMessage(caught, "Could not close the job.")}${why ? ` ${why}` : ""}`);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="card close-out" aria-label="Close this job" onSubmit={(event) => { event.preventDefault(); void submit(); }}>
      <h2>Close this job</h2>
      <p className="muted">
        {plan.hires} of {plan.openings} opening{plan.openings === 1 ? "" : "s"} filled.
        Closing takes the posting off the careers site, and the job can be reopened later.
      </p>

      <fieldset className="outcome-choice">
        <legend>How did it end?</legend>
        {OUTCOMES.filter((item) => item.value !== job.status).map((item) => (
          <label key={item.value} className={`outcome-option${outcome === item.value ? " chosen" : ""}`}>
            <input type="radio" name="outcome" value={item.value} checked={outcome === item.value}
              onChange={() => chooseOutcome(item.value)} />
            <span><strong>{item.label}</strong><small>{item.hint}</small></span>
          </label>
        ))}
      </fieldset>

      <label htmlFor="close-reason">Anything to record about why? (optional)</label>
      <input id="close-reason" value={reason} maxLength={1000} placeholder="Filled by an internal move"
        onChange={(event) => setReason(event.target.value)} />

      <fieldset className="still-open">
        <legend>{people.length ? `Still in the pipeline (${people.length})` : "Still in the pipeline"}</legend>
        {people.length === 0 ? <p className="muted">Nobody: everyone has been hired, rejected or has withdrawn.</p> : <>
          <p className="muted">
            Tick who should be told it is not going further, and who to keep on file for other roles.
            Anyone left unticked stays where they are.
          </p>
          <div className="table-scroll">
            <table className="still-open-table">
              <thead><tr>
                <th>Person</th><th>Stage</th>
                <th><label className="check inline"><input type="checkbox" aria-label="Reject everyone"
                  checked={rejectCount === people.length}
                  onChange={(event) => setRejecting(event.target.checked ? new Set(people.map((p) => p.application_id)) : new Set())} />Reject</label></th>
                <th>Keep on file</th>
              </tr></thead>
              <tbody>{people.map((person) => {
                const name = person.candidate_name ?? "Unnamed candidate";
                return <tr key={person.application_id}>
                  <td><Link to={`/candidates/${person.candidate_id}`}>{name}</Link>
                    <small className="muted">{person.status === "on_hold" ? "On hold · " : ""}{person.email ?? "No email address"}</small></td>
                  <td>{person.stage_name ?? "—"}</td>
                  {/* On a phone the header is hidden, so each box carries its own word. */}
                  <td><label className="row-check"><input type="checkbox" aria-label={`Reject ${name}`} checked={rejecting.has(person.application_id)}
                    onChange={(event) => setRejecting(toggle(rejecting, person.application_id, event.target.checked))} /><span aria-hidden="true">Reject</span></label></td>
                  <td>{person.can_keep_on_file
                    ? <label className="row-check"><input type="checkbox" aria-label={`Keep ${name} on file`} checked={keeping.has(person.application_id)}
                        disabled={!plan.pools.length}
                        onChange={(event) => setKeeping(toggle(keeping, person.application_id, event.target.checked))} /><span aria-hidden="true">Keep on file</span></label>
                    : <span className="muted" title="They have not agreed to be kept on file for other roles.">Not agreed to be kept on file</span>}</td>
                </tr>;
              })}</tbody>
            </table>
          </div>
        </>}
      </fieldset>

      {rejectCount > 0 && (
        <fieldset className="close-out-rejection">
          <legend>Telling {plural(rejectCount, "person", "people")} no</legend>
          <label htmlFor="close-code">Reason</label>
          <select id="close-code" value={code} required onChange={(event) => setCode(event.target.value)}>
            <option value="">Choose a reason</option>
            {codes.map((item) => <option key={item.id} value={item.id}>{item.label}</option>)}
          </select>
          {selectedCode?.requires_note && <>
            <label htmlFor="close-note">Note (this reason needs one)</label>
            <textarea id="close-note" rows={2} value={note} onChange={(event) => setNote(event.target.value)} />
          </>}
          <label htmlFor="close-template">Email</label>
          <select id="close-template" value={template} onChange={(event) => setTemplate(event.target.value)}>
            <option value="">Don't email them</option>
            {plan.templates.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
          </select>
          <p className="hint">
            {plan.rejection_automation
              ? <>The automation “{plan.rejection_automation}” already emails people who are rejected, so nothing is chosen here.</>
              : template ? "Each person gets it with their own name and this job's title filled in, from your outbox."
                : "Nobody is emailed. You can still write to them from their profile."}
          </p>
        </fieldset>
      )}

      {keeping.size > 0 && (
        <fieldset>
          <legend>Keeping {plural(keeping.size, "person", "people")} on file</legend>
          <label htmlFor="close-pool">Talent pool</label>
          <select id="close-pool" value={pool} onChange={(event) => setPool(event.target.value)}>
            <option value="">Choose a pool</option>
            {plan.pools.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
          </select>
        </fieldset>
      )}
      {people.some((person) => person.can_keep_on_file) && !plan.pools.length && (
        <p className="hint">To keep people on file, first <Link to="/talent-pools">create a talent pool</Link>.</p>
      )}

      <label className="check">
        <input type="checkbox" checked={notify} onChange={(event) => setNotify(event.target.checked)} />
        <span>Email the hiring team that it {outcome === "on_hold" ? "is on hold" : "closed"}{plan.team_size ? ` (${plural(plan.team_size, "person", "people")} on the team)` : ""}</span>
      </label>

      {error && <p className="error" role="alert">{error}</p>}
      {problem && outcome && <p className="hint" role="status">{problem}</p>}
      <div className="job-actions">
        <button type="submit" disabled={busy || !!problem}>
          {busy ? "Closing…" : rejectCount ? `${action} and reject ${plural(rejectCount, "person", "people")}` : action}
        </button>
        <button type="button" className="link" onClick={onCancel}>Keep it {job.status === "on_hold" ? "on hold" : "open"}</button>
      </div>
    </form>
  );
}
