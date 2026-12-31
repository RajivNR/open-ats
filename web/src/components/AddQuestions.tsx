/**
 * Adding several application questions at once, three ways: tick from a
 * ready-made set, copy another job's, or type a few in a row. All three save
 * through one batch call, so a job gets the whole set or none of it.
 */

import { useEffect, useState } from "react";
import { api, errorMessage, type JobSummary } from "../api/client";
import type { components } from "../api/schema";
import { KIND_LABELS, libraryApi, questionsApi, type LibraryQuestion, type Question } from "./ApplicationQuestions";

type QuestionInput = components["schemas"]["QuestionInput"];
type Mode = "library" | "common" | "copy" | "quick";

/** Questions most hiring teams ask. No requirements are set: the team decides those. */
export const COMMON_QUESTIONS: QuestionInput[] = [
  { prompt: "Do you have the right to work in the country where this role is based?", kind: "yes_no", is_required: true },
  { prompt: "Will you now or in the future need visa sponsorship to work here?", kind: "yes_no", is_required: true },
  { prompt: "What is your notice period?", kind: "short_text", is_required: false },
  { prompt: "When could you start?", kind: "short_text", is_required: false },
  { prompt: "What are your salary expectations?", kind: "short_text", is_required: false },
  { prompt: "How many years of relevant experience do you have?", kind: "number", is_required: false },
  { prompt: "Link to your LinkedIn profile or portfolio", kind: "short_text", is_required: false },
  { prompt: "Would you be open to relocating for this role?", kind: "yes_no", is_required: false },
  { prompt: "Why are you interested in this role?", kind: "long_text", is_required: false },
  {
    prompt: "How did you hear about us?", kind: "single_choice", is_required: false,
    options: ["Job board", "LinkedIn", "Referral from someone here", "Our website", "Other"].map(label => ({ label, accepted: false })),
  },
];

const QUICK_KINDS = ["short_text", "long_text", "yes_no", "number"] as const;
type QuickRow = { prompt: string; kind: (typeof QUICK_KINDS)[number]; is_required: boolean };
const blankRow = (): QuickRow => ({ prompt: "", kind: "short_text", is_required: false });

const same = (a: string, b: string) => a.trim().toLocaleLowerCase() === b.trim().toLocaleLowerCase();

/** Another job's question, as input for this one: option ids are that job's, so they are dropped. */
function asInput(question: Question): QuestionInput {
  return {
    prompt: question.prompt, help_text: question.help_text, kind: question.kind, is_required: question.is_required,
    options: question.options.map(option => ({ label: option.label, accepted: option.accepted })),
    required_answer: question.required_answer, minimum_number: question.minimum_number,
  };
}

export function AddQuestions({ jobId, existing, onAdded, onCancel }: {
  jobId: string;
  existing: Question[];
  onAdded: (questions: Question[], count: number) => void;
  onCancel: () => void;
}) {
  // Null until the library has answered: the picker cannot choose which tab to
  // open on before it knows whether there is a library, and switching tabs
  // under someone who has started ticking is worse than a moment's wait.
  const [mode, setMode] = useState<Mode | null>(null);
  const [shared, setShared] = useState<LibraryQuestion[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const asked = (prompt: string) => existing.some(question => same(question.prompt, prompt));

  const [picked, setPicked] = useState<Set<number>>(new Set());
  const [jobs, setJobs] = useState<JobSummary[] | null>(null);
  const [source, setSource] = useState("");
  const [sourceQuestions, setSourceQuestions] = useState<Question[] | null>(null);
  const [rows, setRows] = useState<QuickRow[]>([blankRow(), blankRow(), blankRow()]);

  useEffect(() => {
    let live = true;
    // The library decides whether its tab is worth showing, so it is read once
    // rather than when the tab is opened.
    libraryApi.list()
      .then(rows => { if (live) { setShared(rows); setMode(rows.length ? "library" : "common"); } })
      .catch(() => { if (live) { setShared([]); setMode("common"); } });
    return () => { live = false; };
  }, []);

  useEffect(() => {
    if (mode !== "copy" || jobs) return;
    let live = true;
    api.jobs().then(all => { if (live) setJobs(all.filter(job => job.job_id !== jobId)); })
      .catch(caught => { if (live) setError(errorMessage(caught, "Could not load your other jobs.")); });
    return () => { live = false; };
  }, [mode, jobs, jobId]);

  useEffect(() => {
    if (!source) { setSourceQuestions(null); return; }
    let live = true;
    setSourceQuestions(null);
    questionsApi.list(source).then(list => {
      if (!live) return;
      setSourceQuestions(list);
      // Everything not already asked starts ticked: copying usually means all of it.
      setPicked(new Set(list.map((question, index) => asked(question.prompt) ? -1 : index).filter(index => index >= 0)));
    }).catch(caught => { if (live) setError(errorMessage(caught, "Could not load that job's questions.")); });
    return () => { live = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [source]);

  function switchTo(next: Mode) {
    setMode(next); setPicked(new Set()); setError("");
  }

  function toggle(index: number) {
    setPicked(current => {
      const next = new Set(current);
      if (next.has(index)) next.delete(index); else next.add(index);
      return next;
    });
  }

  const fromLibrary = mode === "library" ? (shared ?? []).filter((_, index) => picked.has(index)) : [];
  const chosen: QuestionInput[] = mode === "common"
    ? COMMON_QUESTIONS.filter((_, index) => picked.has(index))
    : mode === "copy"
      ? (sourceQuestions ?? []).filter((_, index) => picked.has(index)).map(asInput)
      : rows.filter(row => row.prompt.trim()).map(row => ({ prompt: row.prompt.trim(), kind: row.kind, is_required: row.is_required }));

  async function save() {
    const count = mode === "library" ? fromLibrary.length : chosen.length;
    if (!count) return;
    setBusy(true); setError("");
    try {
      // Library questions go through their own call, which keeps each copy's
      // pointer back to the shared question it came from.
      onAdded(
        mode === "library"
          ? await questionsApi.fromLibrary(jobId, fromLibrary.map(question => question.id))
          : await questionsApi.addMany(jobId, chosen),
        count,
      );
    } catch (caught) {
      setError(errorMessage(caught, "Those questions were not added."));
    } finally {
      setBusy(false);
    }
  }

  const checklist = (items: QuestionInput[]) => (
    <ul className="question-picker">
      {items.map((item, index) => {
        const already = asked(item.prompt);
        return (
          <li key={`${index}-${item.prompt}`}>
            <label className="check">
              <input type="checkbox" disabled={already || busy} checked={!already && picked.has(index)} onChange={() => toggle(index)} />
              <span>
                <strong>{item.prompt}</strong>
                <span className="muted"> · {KIND_LABELS[item.kind]}{item.is_required ? " · required" : ""}
                  {already ? " · already asked" : ""}</span>
              </span>
            </label>
          </li>
        );
      })}
    </ul>
  );

  if (!mode) {
    return (
      <div className="add-questions" role="group" aria-label="Add several questions">
        <p className="muted">Loading…</p>
      </div>
    );
  }

  return (
    <div className="add-questions" role="group" aria-label="Add several questions">
      <nav className="segmented" aria-label="How to add questions">
        {([...(shared?.length ? [["library", "Your library"] as const] : []), ["common", "Common questions"], ["copy", "Copy from another job"], ["quick", "Write several"]] as const).map(([key, label]) => (
          <button key={key} type="button" aria-pressed={mode === key} className={mode === key ? "active" : ""} onClick={() => switchTo(key)}>{label}</button>
        ))}
      </nav>

      {mode === "library" && <>
        <p className="muted">The questions your organization asks across jobs. Taking one makes this job its own copy, which you can edit here without changing anyone else's.</p>
        {checklist((shared ?? []).map(question => ({
          prompt: question.prompt, kind: question.kind, is_required: question.is_required,
          options: question.options.map(option => ({ label: option.label, accepted: option.accepted })),
          required_answer: question.required_answer, minimum_number: question.minimum_number,
        })))}
      </>}

      {mode === "common" && <>
        <p className="muted">Tick the ones you want. You can edit any of them afterwards, and set requirements there.</p>
        {checklist(COMMON_QUESTIONS)}
      </>}

      {mode === "copy" && <>
        <label htmlFor="copy-from-job">Copy from</label>
        <select id="copy-from-job" value={source} disabled={busy} onChange={event => setSource(event.target.value)}>
          <option value="">{jobs ? "Choose a job…" : "Loading jobs…"}</option>
          {jobs?.map(job => <option key={job.job_id} value={job.job_id}>{job.title} · {job.reference}</option>)}
        </select>
        {source && !sourceQuestions && <p className="muted">Loading its questions…</p>}
        {sourceQuestions && !sourceQuestions.length && <p className="muted">That job has no questions.</p>}
        {sourceQuestions && !!sourceQuestions.length && checklist(sourceQuestions.map(asInput))}
      </>}

      {mode === "quick" && <>
        <p className="muted">One question per line. For choice questions, use “Add a question” instead, so you can list the options.</p>
        <ol className="quick-questions">
          {rows.map((row, index) => (
            <li key={index}>
              <input aria-label={`Question ${index + 1}`} placeholder="Type a question…" value={row.prompt} disabled={busy}
                onChange={event => setRows(all => all.map((r, i) => i === index ? { ...r, prompt: event.target.value } : r))} />
              <select aria-label={`Answer type for question ${index + 1}`} value={row.kind} disabled={busy}
                onChange={event => setRows(all => all.map((r, i) => i === index ? { ...r, kind: event.target.value as QuickRow["kind"] } : r))}>
                {QUICK_KINDS.map(kind => <option key={kind} value={kind}>{KIND_LABELS[kind]}</option>)}
              </select>
              <label className="check"><input type="checkbox" checked={row.is_required} disabled={busy}
                onChange={event => setRows(all => all.map((r, i) => i === index ? { ...r, is_required: event.target.checked } : r))} /><span>Required</span></label>
            </li>
          ))}
        </ol>
        <button type="button" className="link" disabled={busy} onClick={() => setRows(all => [...all, blankRow()])}>+ Another line</button>
      </>}

      {error && <p className="error" role="alert">{error}</p>}
      <div className="note-form-actions">
        <button type="button" disabled={busy || !(mode === "library" ? fromLibrary.length : chosen.length)} onClick={() => void save()}>
          {busy ? "Adding…" : (() => {
            const count = mode === "library" ? fromLibrary.length : chosen.length;
            return count ? `Add ${count} question${count === 1 ? "" : "s"}` : "Add questions";
          })()}
        </button>
        <button type="button" className="secondary" disabled={busy} onClick={onCancel}>Cancel</button>
      </div>
    </div>
  );
}
