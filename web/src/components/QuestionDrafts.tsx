/**
 * Drafts a model wrote, and the person deciding on each.
 *
 * Nothing here writes to the bank on its own. A draft becomes a question when
 * an administrator approves it, and the approval is recorded against the model
 * run either way — accepted if the wording stood, overridden if it was edited
 * or discarded. The editing fields are the point rather than a convenience:
 * a reviewer who cannot change the wording tends to approve it unchanged.
 */
import { useEffect, useRef, useState, type FormEvent } from "react";
import { request, errorMessage } from "../api/client";

type Draft = {
  id: string; prompt: string; guidance: string | null; tags: string[];
  rationale: string | null; job_id: string | null; job_title: string | null;
  suggested_attribute_id: string | null; suggested_attribute_name: string | null;
};
type Job = { id: string; title: string };
// `problem` says why a switched-on feature still cannot run, such as a missing API key.
type Data = { drafts: Draft[]; jobs: Job[]; enabled: boolean; problem: string | null };

export function QuestionDrafts({ onChanged }: { onChanged: () => void }) {
  const [data, setData] = useState<Data | null>(null);
  const [version, setVersion] = useState(0);
  const [error, setError] = useState("");
  const [jobId, setJobId] = useState("");
  const [count, setCount] = useState(5);
  const [focus, setFocus] = useState("");
  const [busy, setBusy] = useState(false);
  const drafting = useRef(false);
  const reload = () => setVersion(v => v + 1);

  useEffect(() => {
    let live = true;
    request<Data>("/settings/question-bank/drafts").then(value => {
      if (!live) return;
      // Normalised on arrival: this panel sits inside the settings page, and an
      // older server or an unexpected shape must not take the page down with it.
      const next: Data = {
        drafts: Array.isArray(value?.drafts) ? value.drafts : [],
        jobs: Array.isArray(value?.jobs) ? value.jobs : [],
        enabled: value?.enabled === true,
        problem: typeof value?.problem === "string" ? value.problem : null,
      };
      setData(next);
      setError("");
      if (!jobId && next.jobs[0]) setJobId(next.jobs[0].id);
    }).catch(e => { if (live) setError(e.message); });
    return () => { live = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [version]);

  async function draft(event: FormEvent) {
    event.preventDefault(); if (drafting.current) return;
    drafting.current = true; setBusy(true); setError("");
    try {
      await request("/settings/question-bank/drafts", {
        method: "POST",
        body: JSON.stringify({ job_id: jobId, count, focus: focus.trim() || null }),
      });
      reload();
    } catch (e) { setError(errorMessage(e, "Could not draft questions.")); }
    finally { drafting.current = false; setBusy(false); }
  }

  if (data && !data.enabled && !data.drafts.length) {
    return <section className="card notes-card"><h3>Drafting with a model</h3>
      <p className="muted">Switched off. Set <code>QUESTION_DRAFTING=true</code> and give the
        deployment a model (an Anthropic key, or Ollama or another OpenAI-compatible server) to let administrators draft questions from a job.
        Every draft still needs a person to approve it before it reaches the bank.</p>
    </section>;
  }

  return <section className="card notes-card"><h3>Drafting with a model</h3>
    <p>A model reads the job — never a candidate — and proposes questions. Nothing it writes
      reaches a panel until you approve it here, and your decision is recorded against the
      model run either way.</p>
    {error && <p className="error" role="alert">{error} <button onClick={reload}>Retry</button></p>}
    {data?.problem && <p className="error" role="status">{data.problem}</p>}

    {data?.enabled && <form className="note-form" onSubmit={draft}>
      <label>Draft from<select value={jobId} onChange={e => setJobId(e.target.value)} required>
        {data.jobs.map(job => <option key={job.id} value={job.id}>{job.title}</option>)}
      </select></label>
      <label>How many<input type="number" min={1} max={10} value={count}
        onChange={e => setCount(Number(e.target.value))} /></label>
      <label>Anything to focus on<input maxLength={500} value={focus}
        onChange={e => setFocus(e.target.value)} placeholder="how they handle ambiguity" /></label>
      <button type="submit" disabled={busy || !jobId}>{busy ? "Drafting…" : "Draft questions"}</button>
    </form>}

    {data?.drafts.map(draft => <DraftDecision key={draft.id} draft={draft}
      onDecided={() => { reload(); onChanged(); }} onError={setError} />)}
    {data && !data.drafts.length && <p className="muted">No drafts waiting.</p>}
  </section>;
}

function DraftDecision({ draft, onDecided, onError }: {
  draft: Draft; onDecided: () => void; onError: (message: string) => void;
}) {
  const [prompt, setPrompt] = useState(draft.prompt);
  const [guidance, setGuidance] = useState(draft.guidance ?? "");
  const [tags, setTags] = useState(draft.tags.join(", "));
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const deciding = useRef(false);
  const edited = prompt !== draft.prompt
    || guidance !== (draft.guidance ?? "")
    || tags !== draft.tags.join(", ");

  async function decide(path: string, body: unknown, failure: string) {
    if (deciding.current) return;
    deciding.current = true; setBusy(true);
    try {
      await request(`/settings/question-bank/drafts/${draft.id}/${path}`, {
        method: "POST", body: JSON.stringify(body),
      });
      onDecided();
    } catch (e) { onError(errorMessage(e, failure)); }
    finally { deciding.current = false; setBusy(false); }
  }

  return <div className="workflow-details">
    {draft.job_title && <p className="muted">Drafted from {draft.job_title}</p>}
    <label>Question<textarea maxLength={1000} value={prompt}
      onChange={e => setPrompt(e.target.value)} /></label>
    <label>What to listen for<textarea maxLength={4000} value={guidance}
      onChange={e => setGuidance(e.target.value)} /></label>
    <label>Tags<input maxLength={400} value={tags} onChange={e => setTags(e.target.value)} /></label>
    {draft.rationale && <p className="muted"><strong>Why the model suggests it:</strong> {draft.rationale}</p>}
    {draft.suggested_attribute_name && <p className="muted">Suggested criterion: {draft.suggested_attribute_name}</p>}
    <label>Note{edited ? "" : " (optional)"}<input maxLength={2000} value={note}
      onChange={e => setNote(e.target.value)}
      placeholder={edited ? "What you changed, and why" : "Why you kept or dropped it"} /></label>
    {edited && <p className="muted">Edited, so this will be recorded as an override of the model.</p>}
    <div className="entry-actions">
      <button type="button" disabled={busy} onClick={() => void decide("approve", {
        prompt, guidance: guidance || null,
        tags: tags.split(",").map(t => t.trim()).filter(Boolean),
        note: note.trim() || null,
      }, "Could not approve the draft.")}>{busy ? "Saving…" : "Approve into the bank"}</button>
      <button type="button" disabled={busy || !note.trim()}
        title={note.trim() ? undefined : "Say why before discarding"}
        onClick={() => void decide("discard", { note: note.trim() }, "Could not discard the draft.")}>
        Discard
      </button>
    </div>
  </div>;
}
