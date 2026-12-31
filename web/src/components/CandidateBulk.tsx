/**
 * Acting on everyone ticked in the Candidates list (migration 0093): tag them,
 * keep them in a talent pool, add them to a job, start them on an outreach
 * sequence, email them (0097), or export them as a spreadsheet. Each person goes through the
 * same checks as one at a time, and whoever could not be included is named
 * with the reason, rather than the whole action failing.
 */

import { useEffect, useState } from "react";
import { candidatesApi, exportCandidates, type PoolChoice } from "../api/candidates";
import { api, errorMessage, type JobSummary } from "../api/client";
import { outreachApi, type OutreachSequenceRow } from "../api/outreach";
import { tagsApi, type TagRow } from "../api/tags";
import { BulkEmailForm } from "./BulkEmail";

type Action = "tag" | "pool" | "job" | "outreach";
const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

export interface Picked {
  id: string;
  name: string;
}

/** What happened, as a sentence, and who was left out and why. */
export interface Outcome {
  said: string;
  skipped: { name: string; reason: string }[];
}

export function BulkBar({ picked, onClear }: { picked: Picked[]; onClear: () => void }) {
  const [action, setAction] = useState<Action | null>(null);
  const [emailing, setEmailing] = useState(false);
  const [tags, setTags] = useState<TagRow[]>([]);
  const [pools, setPools] = useState<PoolChoice[]>([]);
  const [jobs, setJobs] = useState<JobSummary[]>([]);
  const [sequences, setSequences] = useState<OutreachSequenceRow[]>([]);
  const [choice, setChoice] = useState("");
  const [about, setAbout] = useState("");
  const [busy, setBusy] = useState(false);
  const [outcome, setOutcome] = useState<Outcome | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setChoice("");
    setAbout("");
    setError(null);
    if (action === "tag") tagsApi.list().then(setTags).catch(() => setTags([]));
    if (action === "pool") candidatesApi.pools().then(setPools).catch(() => setPools([]));
    if (action === "job" || action === "outreach") api.jobs().then((rows) => setJobs(rows.filter((job) => job.status === "open"))).catch(() => setJobs([]));
    if (action === "outreach") outreachApi.sequences().then(setSequences).catch(() => setSequences([]));
  }, [action]);

  const ids = picked.map((person) => person.id);
  const nameOf = (id: string) => picked.find((person) => person.id === id)?.name ?? "Someone";
  const sequence = sequences.find((row) => row.id === choice);

  async function apply() {
    if (!action || !choice) return;
    setBusy(true);
    setError(null);
    try {
      if (action === "tag") {
        const result = await tagsApi.tagMany(choice, ids);
        const tag = tags.find((row) => row.id === choice)?.name ?? "the tag";
        setOutcome({
          said: `Tagged ${plural(result.added, "person", "people")} ${tag}${result.already ? `; ${result.already} already had it` : ""}.`,
          skipped: result.refused.map((id) => ({ name: nameOf(id), reason: "You cannot change their profile." })),
        });
      } else if (action === "pool") {
        const result = await candidatesApi.addToPool(choice, ids);
        const pool = pools.find((row) => row.id === choice)?.name ?? "the pool";
        setOutcome({
          said: `Kept ${plural(result.added, "person", "people")} in ${pool}${result.already ? `; ${result.already} already there` : ""}.`,
          skipped: result.refused.map((row) => ({ name: nameOf(row.candidate_id), reason: row.reason })),
        });
      } else {
        const result = await candidatesApi.bulk(action === "job"
          ? { action, job_id: choice, candidate_ids: ids }
          : { action, sequence_id: choice, job_id: about || null, candidate_ids: ids });
        const where = action === "job"
          ? `Added ${plural(result.done, "person", "people")} to ${jobs.find((job) => job.job_id === choice)?.title ?? "the job"}, as prospects.`
          : `Started ${plural(result.done, "person", "people")} on ${sequence?.name ?? "the sequence"}.`;
        setOutcome({ said: where, skipped: result.skipped.map((row) => ({ name: row.name ?? "Someone", reason: row.reason })) });
      }
      setAction(null);
    } catch (caught) {
      setError(errorMessage(caught, "That did not work."));
    } finally {
      setBusy(false);
    }
  }

  async function exportThem() {
    setBusy(true);
    setError(null);
    try {
      await exportCandidates(ids);
      setOutcome({ said: `Exported ${plural(ids.length, "person", "people")} as a spreadsheet. The export is in the audit log.`, skipped: [] });
    } catch (caught) {
      setError(errorMessage(caught, "Could not export them."));
    } finally {
      setBusy(false);
    }
  }

  const options: Record<Action, { label: string; placeholder: string; rows: { id: string; name: string }[]; confirm: string }> = {
    tag: { label: "Tag", placeholder: "Choose a tag", rows: tags.map((row) => ({ id: row.id, name: row.name })), confirm: "Tag them" },
    pool: { label: "Talent pool", placeholder: "Choose a pool", rows: pools, confirm: "Keep them on file" },
    job: { label: "Job", placeholder: "Choose an open job", rows: jobs.map((job) => ({ id: job.job_id, name: `${job.title} · ${job.reference}` })), confirm: "Add them" },
    outreach: { label: "Sequence", placeholder: "Choose a sequence", rows: sequences.map((row) => ({ id: row.id, name: row.name })), confirm: "Start outreach" },
  };

  return (
    <div className="bulk-bar" role="region" aria-label="Act on the people ticked">
      <div className="bulk-bar-row">
        <strong>{plural(picked.length, "person", "people")} ticked</strong>
        <div className="bulk-actions">
          {(["tag", "pool", "job", "outreach"] as Action[]).map((item) => (
            <button key={item} type="button" className={action === item ? "" : "secondary"} aria-pressed={action === item}
              onClick={() => { setOutcome(null); setEmailing(false); setAction(action === item ? null : item); }}>
              {{ tag: "Tag", pool: "Add to a talent pool", job: "Add to a job", outreach: "Start outreach" }[item]}
            </button>
          ))}
          <button type="button" className={emailing ? "" : "secondary"} aria-pressed={emailing}
            onClick={() => { setOutcome(null); setAction(null); setEmailing((open) => !open); }}>Email them</button>
          <button type="button" className="secondary" disabled={busy} onClick={() => void exportThem()}>Export CSV</button>
          <button type="button" className="link" onClick={() => { onClear(); setAction(null); setOutcome(null); }}>Clear</button>
        </div>
      </div>
      {action && (
        <form className="bulk-form" onSubmit={(event) => { event.preventDefault(); void apply(); }}>
          <label>{options[action].label}
            <select value={choice} onChange={(event) => setChoice(event.target.value)}>
              <option value="">{options[action].placeholder}</option>
              {options[action].rows.map((row) => <option key={row.id} value={row.id}>{row.name}</option>)}
            </select>
          </label>
          {action === "outreach" && sequence?.names_job && (
            <label>The job it is about
              <select value={about} onChange={(event) => setAbout(event.target.value)}>
                <option value="">Choose the job</option>
                {jobs.map((job) => <option key={job.job_id} value={job.job_id}>{job.title} · {job.reference}</option>)}
              </select>
            </label>
          )}
          <button type="submit" disabled={busy || !choice || (action === "outreach" && !!sequence?.names_job && !about)}>
            {busy ? "Working…" : options[action].confirm}
          </button>
          {action === "pool" && <p className="hint">Only people who agreed to be kept on file can join a pool.</p>}
          {action === "outreach" && <p className="hint">Outreach is for people not already in hiring; anyone who is will be skipped.</p>}
          {action === "job" && <p className="hint">They join the job's first stage as prospects, without applying.</p>}
        </form>
      )}
      {emailing && <BulkEmailForm candidateIds={ids} onCancel={() => setEmailing(false)}
        onDone={(result) => { setEmailing(false); setOutcome(result); }} />}
      {error && <p className="error" role="alert">{error}</p>}
      {outcome && (
        <div className="bulk-outcome" role="status">
          <p>{outcome.said}</p>
          {outcome.skipped.length > 0 && <>
            <p className="muted">Not included ({outcome.skipped.length}):</p>
            <ul>{outcome.skipped.map((row, index) => <li key={index}><strong>{row.name}</strong>: {row.reason}</li>)}</ul>
          </>}
        </div>
      )}
    </div>
  );
}
