/**
 * Application questions: the job's editor, the careers form fields, and the
 * answers the hiring team reads.
 *
 * A requirement never rejects anyone. An answer that misses one is flagged for
 * a person to look at, and applicants are not shown which answers flag.
 */

import { useEffect, useState, type FormEvent } from "react";
import { ApiError, errorMessage, request } from "../api/client";
import type { components } from "../api/schema";
import { AddQuestions } from "./AddQuestions";
import { formatDate } from "../dates";

export type Question = components["schemas"]["Question"];
export type LibraryQuestion = components["schemas"]["LibraryQuestion"];
type QuestionInput = components["schemas"]["QuestionInput"];
type QuestionKind = QuestionInput["kind"];
export type PublicQuestion = components["schemas"]["PublicQuestion"];
export type Answer = components["schemas"]["AnswerRow"];
export type AnswerValue = boolean | number | string | string[] | null;

export const questionsApi = {
  list: (jobId: string) => request<Question[]>(`/jobs/${jobId}/questions`),
  add: (jobId: string, body: QuestionInput) =>
    request<Question>(`/jobs/${jobId}/questions`, { method: "POST", body: JSON.stringify(body) }),
  /** Several at once, all or none; returns the job's full list. */
  addMany: (jobId: string, questions: QuestionInput[]) =>
    request<Question[]>(`/jobs/${jobId}/questions/batch`, { method: "POST", body: JSON.stringify({ questions }) }),
  edit: (jobId: string, id: string, body: QuestionInput) =>
    request<Question>(`/jobs/${jobId}/questions/${id}`, { method: "PUT", body: JSON.stringify(body) }),
  remove: (jobId: string, id: string) =>
    request<{ status: "deleted" | "retired" }>(`/jobs/${jobId}/questions/${id}`, { method: "DELETE" }),
  reorder: (jobId: string, ids: string[]) =>
    request<Question[]>(`/jobs/${jobId}/question-order`, { method: "PUT", body: JSON.stringify({ question_ids: ids }) }),
  /** Copies of library questions, all or none; returns the job's full list. */
  fromLibrary: (jobId: string, libraryQuestionIds: string[]) =>
    request<Question[]>(`/jobs/${jobId}/questions/from-library`, {
      method: "POST", body: JSON.stringify({ library_question_ids: libraryQuestionIds }),
    }),
  toLibrary: (jobId: string, id: string) =>
    request<LibraryQuestion>(`/jobs/${jobId}/questions/${id}/to-library`, { method: "POST" }),
};

/** The organization's shared questions. Curated by administrators, copied by anyone
 *  who manages a job; a copy is the job's own from then on. */
export const libraryApi = {
  list: (includeRetired = false) =>
    request<LibraryQuestion[]>(`/application-question-library${includeRetired ? "?include_retired=true" : ""}`),
  restore: (id: string) =>
    request<LibraryQuestion>(`/application-question-library/${id}/restore`, { method: "POST" }),
  add: (body: QuestionInput) =>
    request<LibraryQuestion>("/application-question-library", { method: "POST", body: JSON.stringify(body) }),
  edit: (id: string, body: QuestionInput) =>
    request<LibraryQuestion>(`/application-question-library/${id}`, { method: "PUT", body: JSON.stringify(body) }),
  remove: (id: string) =>
    request<{ status: "deleted" | "retired" }>(`/application-question-library/${id}`, { method: "DELETE" }),
};

export const KIND_LABELS: Record<QuestionKind, string> = {
  short_text: "Short answer",
  long_text: "Paragraph",
  yes_no: "Yes or no",
  single_choice: "One choice",
  multiple_choice: "Several choices",
  number: "Number",
};

const CHOICE: QuestionKind[] = ["single_choice", "multiple_choice"];

type Draft = {
  prompt: string;
  help_text: string;
  kind: QuestionKind;
  is_required: boolean;
  options: { id?: string | null; label: string; accepted: boolean }[];
  required_answer: "" | "yes" | "no";
  minimum_number: string;
};

const EMPTY: Draft = {
  prompt: "", help_text: "", kind: "short_text", is_required: false,
  options: [{ label: "", accepted: false }, { label: "", accepted: false }],
  required_answer: "", minimum_number: "",
};

function toDraft(question: Question): Draft {
  return {
    prompt: question.prompt,
    help_text: question.help_text ?? "",
    kind: question.kind,
    is_required: question.is_required,
    options: question.options.length ? question.options.map(o => ({ ...o })) : EMPTY.options,
    required_answer: question.required_answer ?? "",
    minimum_number: question.minimum_number === null || question.minimum_number === undefined ? "" : String(question.minimum_number),
  };
}

function toInput(draft: Draft): QuestionInput {
  const choice = CHOICE.includes(draft.kind);
  return {
    prompt: draft.prompt,
    help_text: draft.help_text.trim() || null,
    kind: draft.kind,
    is_required: draft.is_required,
    options: choice
      ? draft.options.filter(o => o.label.trim()).map(o => ({ id: o.id ?? null, label: o.label, accepted: draft.kind === "single_choice" && o.accepted }))
      : [],
    required_answer: draft.kind === "yes_no" && draft.required_answer ? draft.required_answer : null,
    minimum_number: draft.kind === "number" && draft.minimum_number.trim() !== "" ? Number(draft.minimum_number) : null,
  };
}

const EMPTY_LIBRARY_DRAFT: Draft = EMPTY;

function toLibraryDraft(question: LibraryQuestion): Draft {
  return {
    prompt: question.prompt,
    help_text: question.help_text ?? "",
    kind: question.kind,
    is_required: question.is_required,
    options: question.options.length ? question.options.map(o => ({ ...o })) : EMPTY.options,
    required_answer: question.required_answer ?? "",
    minimum_number: question.minimum_number === null || question.minimum_number === undefined ? "" : String(question.minimum_number),
  };
}

/** The same sentence as requirementText, for a library question. */
function libraryRequirementText(question: LibraryQuestion): string | null {
  if (question.kind === "yes_no" && question.required_answer) return `Requires “${question.required_answer === "yes" ? "Yes" : "No"}” by default`;
  if (question.kind === "number" && question.minimum_number !== null && question.minimum_number !== undefined) return `Requires at least ${question.minimum_number} by default`;
  const accepted = question.options.filter(o => o.accepted).map(o => `“${o.label}”`);
  return accepted.length ? `Requires ${accepted.join(" or ")} by default` : null;
}

/** What a question's requirement is, in words, for the team's list. */
export function requirementText(question: Question): string | null {
  if (question.kind === "yes_no" && question.required_answer) return `Requires “${question.required_answer === "yes" ? "Yes" : "No"}”`;
  if (question.kind === "number" && question.minimum_number !== null && question.minimum_number !== undefined) return `Requires at least ${question.minimum_number}`;
  const accepted = question.options.filter(o => o.accepted).map(o => `“${o.label}”`);
  return accepted.length ? `Requires ${accepted.join(" or ")}` : null;
}

function QuestionForm({ initial, answered, busy, onSave, onCancel }: {
  initial: Draft; answered: number; busy: boolean;
  onSave: (input: QuestionInput) => Promise<boolean>; onCancel: () => void;
}) {
  const [draft, setDraft] = useState(initial);
  const set = (patch: Partial<Draft>) => setDraft(current => ({ ...current, ...patch }));
  const choice = CHOICE.includes(draft.kind);

  function setOption(index: number, patch: Partial<Draft["options"][number]>) {
    set({ options: draft.options.map((o, i) => i === index ? { ...o, ...patch } : o) });
  }

  return (
    <form className="question-form" aria-label={initial.prompt ? "Edit question" : "New question"} onSubmit={(event: FormEvent) => {
      event.preventDefault();
      void onSave(toInput(draft));
    }}>
      <label htmlFor="question-prompt">Question</label>
      <input id="question-prompt" required maxLength={500} value={draft.prompt} onChange={e => set({ prompt: e.target.value })}
        placeholder="Are you authorized to work in the UK?" />
      <label htmlFor="question-help">Help text (optional)</label>
      <input id="question-help" maxLength={1000} value={draft.help_text} onChange={e => set({ help_text: e.target.value })} />
      <div className="pair">
        <div>
          <label htmlFor="question-kind">Answer type</label>
          <select id="question-kind" value={draft.kind} disabled={answered > 0}
            onChange={e => set({ kind: e.target.value as QuestionKind, required_answer: "", minimum_number: "" })}>
            {Object.entries(KIND_LABELS).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </select>
          {answered > 0 && <p className="form-hint">Answered {answered} {answered === 1 ? "time" : "times"}, so the type is fixed.</p>}
        </div>
        <label className="checkbox-row question-required">
          <input type="checkbox" checked={draft.is_required} onChange={e => set({ is_required: e.target.checked })} />
          Applicants must answer
        </label>
      </div>

      {choice && (
        <fieldset className="question-options">
          <legend>Options</legend>
          {draft.options.map((o, index) => (
            <div className="question-option" key={o.id ?? `new-${index}`}>
              <input aria-label={`Option ${index + 1}`} maxLength={200} value={o.label} onChange={e => setOption(index, { label: e.target.value })} />
              {draft.kind === "single_choice" && (
                <label className="checkbox-row">
                  <input type="checkbox" checked={o.accepted} onChange={e => setOption(index, { accepted: e.target.checked })} />
                  Meets requirement
                </label>
              )}
              <button type="button" className="link" disabled={draft.options.length <= 2}
                onClick={() => set({ options: draft.options.filter((_, i) => i !== index) })}>Remove</button>
            </div>
          ))}
          <button type="button" className="secondary" disabled={draft.options.length >= 50}
            onClick={() => set({ options: [...draft.options, { label: "", accepted: false }] })}>Add option</button>
          {draft.kind === "single_choice" && <p className="form-hint">Tick the options that meet the role's requirement, or none to set no requirement.</p>}
        </fieldset>
      )}

      {draft.kind === "yes_no" && (
        <>
          <label htmlFor="question-required-answer">Requirement</label>
          <select id="question-required-answer" value={draft.required_answer} onChange={e => set({ required_answer: e.target.value as Draft["required_answer"] })}>
            <option value="">None</option>
            <option value="yes">Answer must be Yes</option>
            <option value="no">Answer must be No</option>
          </select>
        </>
      )}
      {draft.kind === "number" && (
        <>
          <label htmlFor="question-minimum">Minimum that meets the requirement (optional)</label>
          <input id="question-minimum" type="number" step="any" value={draft.minimum_number} onChange={e => set({ minimum_number: e.target.value })} />
        </>
      )}
      <p className="form-hint">An answer that misses a requirement is flagged for your review. Nobody is rejected automatically, and applicants do not see requirements.</p>
      <div className="job-actions">
        <button type="submit" disabled={busy || !draft.prompt.trim()}>{busy ? "Saving…" : "Save question"}</button>
        <button type="button" className="link" onClick={onCancel}>Cancel</button>
      </div>
    </form>
  );
}

/** The job's questions, editable by people who manage the job. */
export function JobQuestions({ jobId, canEdit, canCurateLibrary = false }: {
  jobId: string;
  canEdit: boolean;
  // Curating the shared library is an administrator's, as it is in Settings.
  canCurateLibrary?: boolean;
}) {
  const canCurate = canEdit && canCurateLibrary;
  const [questions, setQuestions] = useState<Question[] | null>(null);
  const [editing, setEditing] = useState<string | "new" | "several" | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  useEffect(() => {
    let live = true;
    questionsApi.list(jobId)
      .then(rows => { if (live) setQuestions(rows); })
      .catch(caught => { if (live) setError(errorMessage(caught, "Could not load the application questions.")); });
    return () => { live = false; };
  }, [jobId]);

  async function run(work: () => Promise<void>): Promise<boolean> {
    setBusy(true); setError(""); setNotice("");
    try {
      await work();
      return true;
    } catch (caught) {
      setError(errorMessage(caught, "That did not work."));
      return false;
    } finally {
      setBusy(false);
    }
  }

  async function move(index: number, by: -1 | 1) {
    if (!questions) return;
    const ids = questions.map(q => q.id);
    [ids[index], ids[index + by]] = [ids[index + by]!, ids[index]!];
    await run(async () => setQuestions(await questionsApi.reorder(jobId, ids)));
  }

  return (
    <section className="card posting application-questions" aria-label="Application questions">
      <h2>Application questions</h2>
      <p className="muted">Asked on the careers site when someone applies. Answers appear on each candidate's profile.</p>
      {notice && <p role="status" className="calendar-notice">{notice}</p>}
      {error && <p className="error" role="alert">{error}</p>}
      {!questions && !error && <p className="muted">Loading…</p>}
      {questions && questions.length === 0 && editing !== "new" && editing !== "several" && <p className="muted">No questions yet. Start from the common questions, or write your own.</p>}
      {questions && questions.length > 0 && (
        <ol className="question-list">
          {questions.map((question, index) => (
            <li key={question.id}>
              {editing === question.id ? (
                <QuestionForm initial={toDraft(question)} answered={question.answers} busy={busy} onCancel={() => setEditing(null)}
                  onSave={input => run(async () => {
                    const saved = await questionsApi.edit(jobId, question.id, input);
                    setQuestions(rows => rows?.map(row => row.id === saved.id ? saved : row) ?? rows);
                    setEditing(null);
                  })} />
              ) : (
                <>
                  <div className="question-summary">
                    <strong>{question.prompt}</strong>
                    <span className="muted">
                      {KIND_LABELS[question.kind]}{question.is_required ? " · required" : " · optional"}
                      {question.options.length ? ` · ${question.options.map(o => o.label).join(", ")}` : ""}
                      {question.from_library ? " · from the library" : ""}
                    </span>
                    {requirementText(question) && <span className="requirement-note">{requirementText(question)}</span>}
                  </div>
                  {canEdit && (
                    <div className="question-actions">
                      <button type="button" className="link" disabled={busy || index === 0} aria-label={`Move “${question.prompt}” up`} onClick={() => void move(index, -1)}>↑</button>
                      <button type="button" className="link" disabled={busy || index === questions.length - 1} aria-label={`Move “${question.prompt}” down`} onClick={() => void move(index, 1)}>↓</button>
                      <button type="button" className="link" disabled={busy} onClick={() => setEditing(question.id)}>Edit</button>
                      {canCurate && !question.from_library && (
                        <button type="button" className="link" disabled={busy} onClick={() => void run(async () => {
                          await questionsApi.toLibrary(jobId, question.id);
                          setQuestions(await questionsApi.list(jobId));
                          setNotice("Added to the library. Other jobs can take a copy of it now.");
                        })}>Save to library</button>
                      )}
                      <button type="button" className="link" disabled={busy} onClick={() => void run(async () => {
                        const result = await questionsApi.remove(jobId, question.id);
                        setQuestions(rows => rows?.filter(row => row.id !== question.id) ?? rows);
                        setNotice(result.status === "retired"
                          ? "Removed from the careers site. Answers already given stay on candidates' profiles."
                          : "Question removed.");
                      })}>Remove</button>
                    </div>
                  )}
                </>
              )}
            </li>
          ))}
        </ol>
      )}
      {canEdit && (editing === "new" ? (
        <QuestionForm initial={EMPTY} answered={0} busy={busy} onCancel={() => setEditing(null)}
          onSave={input => run(async () => {
            const saved = await questionsApi.add(jobId, input);
            setQuestions(rows => [...(rows ?? []), saved]);
            setEditing(null);
          })} />
      ) : editing === "several" ? (
        <AddQuestions jobId={jobId} existing={questions ?? []} onCancel={() => setEditing(null)}
          onAdded={(all, count) => { setQuestions(all); setEditing(null); setNotice(`Added ${count} question${count === 1 ? "" : "s"}. Edit any of them to set a requirement.`); }} />
      ) : (
        <div className="question-add-actions">
          <button type="button" className="secondary" disabled={busy || editing !== null} onClick={() => setEditing("new")}>Add a question</button>
          <button type="button" className="secondary" disabled={busy || editing !== null} onClick={() => { setNotice(""); setEditing("several"); }}>Add several questions</button>
        </div>
      ))}
    </section>
  );
}

/** The applicant's side: one field per question, keyed by question id. */
export function QuestionFields({ questions, values, onChange }: {
  questions: PublicQuestion[]; values: Record<string, AnswerValue>;
  onChange: (id: string, value: AnswerValue) => void;
}) {
  if (!questions.length) return null;
  return (
    <fieldset className="review-group application-question-fields">
      <legend>Questions from the hiring team</legend>
      {questions.map(question => {
        const id = `question-${question.id}`;
        const label = `${question.prompt}${question.is_required ? "" : " (optional)"}`;
        const value = values[question.id];
        const help = question.help_text ? <p className="form-hint" id={`${id}-help`}>{question.help_text}</p> : null;
        const described = question.help_text ? `${id}-help` : undefined;
        switch (question.kind) {
          case "short_text":
          case "long_text":
            return (
              <div key={question.id} className="application-question">
                <label htmlFor={id}>{label}</label>
                {help}
                {question.kind === "short_text"
                  ? <input id={id} required={question.is_required} maxLength={300} aria-describedby={described}
                      value={typeof value === "string" ? value : ""} onChange={e => onChange(question.id, e.target.value)} />
                  : <textarea id={id} rows={4} required={question.is_required} maxLength={5000} aria-describedby={described}
                      value={typeof value === "string" ? value : ""} onChange={e => onChange(question.id, e.target.value)} />}
              </div>
            );
          case "number":
            return (
              <div key={question.id} className="application-question">
                <label htmlFor={id}>{label}</label>
                {help}
                <input id={id} type="number" step="any" required={question.is_required} aria-describedby={described}
                  value={typeof value === "number" ? String(value) : ""}
                  onChange={e => onChange(question.id, e.target.value === "" ? null : Number(e.target.value))} />
              </div>
            );
          case "yes_no":
          case "single_choice": {
            const choices = question.kind === "yes_no"
              ? [{ id: "yes", label: "Yes", value: true as AnswerValue }, { id: "no", label: "No", value: false as AnswerValue }]
              : question.options.map(o => ({ id: o.id, label: o.label, value: o.id as AnswerValue }));
            return (
              <fieldset key={question.id} className="application-question" aria-describedby={described}>
                <legend>{label}</legend>
                {help}
                {choices.map(choice => (
                  <label className="checkbox-row" key={choice.id}>
                    <input type="radio" name={id} required={question.is_required} checked={value === choice.value}
                      onChange={() => onChange(question.id, choice.value)} />
                    {choice.label}
                  </label>
                ))}
              </fieldset>
            );
          }
          case "multiple_choice": {
            const chosen = Array.isArray(value) ? value : [];
            return (
              <fieldset key={question.id} className="application-question" aria-describedby={described}>
                <legend>{label}</legend>
                {help}
                {question.options.map(o => (
                  <label className="checkbox-row" key={o.id}>
                    <input type="checkbox" checked={chosen.includes(o.id)}
                      onChange={e => onChange(question.id, e.target.checked ? [...chosen, o.id] : chosen.filter(c => c !== o.id))} />
                    {o.label}
                  </label>
                ))}
              </fieldset>
            );
          }
          default:
            return null;
        }
      })}
    </fieldset>
  );
}

/** The first required question left blank, which the browser cannot check for checkbox groups. */
export function unansweredRequired(questions: PublicQuestion[], values: Record<string, AnswerValue>): PublicQuestion | null {
  return questions.find(q => {
    if (!q.is_required) return false;
    const value = values[q.id];
    return value === undefined || value === null || (typeof value === "string" && !value.trim()) || (Array.isArray(value) && value.length === 0);
  }) ?? null;
}

function shown(value: Answer["value"]): string {
  if (typeof value === "boolean") return value ? "Yes" : "No";
  if (Array.isArray(value)) return value.join(", ");
  return String(value);
}

/** What an applicant answered, with any missed requirement called out. */
export function ApplicationAnswers({ answers }: { answers: Answer[] }) {
  if (!answers.length) return null;
  const unmet = answers.filter(a => a.meets_requirement === false).length;
  return (
    <details className="application-answers" open={unmet > 0}>
      <summary>
        Application answers ({answers.length})
        {unmet > 0 && <span className="badge-quiet requirement-badge">{unmet} requirement{unmet === 1 ? "" : "s"} not met</span>}
      </summary>
      <dl>
        {answers.map(answer => (
          <div key={answer.question_id} className={answer.meets_requirement === false ? "unmet" : undefined}>
            <dt>{answer.prompt}</dt>
            <dd>
              {shown(answer.value)}
              {answer.meets_requirement === false && <span className="requirement-note"> · does not meet the requirement</span>}
            </dd>
          </div>
        ))}
      </dl>
    </details>
  );
}

/**
 * Settings: the application questions an organization asks across jobs.
 *
 * Administrators curate the wording here; anyone who manages a job takes a copy
 * of a question into it. A copy is the job's own from then on, so changing the
 * wording here never changes what a live posting asks or what an applicant was
 * asked.
 */
export function QuestionLibrary() {
  const [questions, setQuestions] = useState<LibraryQuestion[] | null>(null);
  const [editing, setEditing] = useState<string | "new" | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [hidden, setHidden] = useState(false);
  // Questions taken out after a job copied them: kept, so they can come back.
  const [retired, setRetired] = useState<LibraryQuestion[]>([]);
  const [showRetired, setShowRetired] = useState(false);

  useEffect(() => {
    let live = true;
    libraryApi.list(true)
      .then(rows => {
        if (!live) return;
        setQuestions(rows.filter(row => !row.retired_at));
        setRetired(rows.filter(row => row.retired_at));
      })
      .catch(caught => { if (live) setError(errorMessage(caught, "Could not load the question library.")); });
    return () => { live = false; };
  }, []);

  async function run(work: () => Promise<void>): Promise<boolean> {
    setBusy(true); setError(""); setNotice("");
    try {
      await work();
      return true;
    } catch (caught) {
      const message = errorMessage(caught, "That did not work.");
      // A recruiter can read the library but not curate it.
      if (caught instanceof ApiError && caught.status === 403) setHidden(true);
      else setError(message);
      return false;
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="card posting application-questions" aria-label="Question library">
      <h2>Application question library</h2>
      <p className="section-intro">Questions your jobs ask applicants. A job takes its own copy, so editing one here never changes a job already asking it.</p>
      {notice && <p role="status" className="calendar-notice">{notice}</p>}
      {error && <p className="error" role="alert">{error}</p>}
      {!questions && !error && <p className="muted">Loading…</p>}
      {questions && !questions.length && editing !== "new" && <p className="muted">No shared questions yet.</p>}
      {questions && !!questions.length && (
        <ol className="question-list">
          {questions.map(question => (
            <li key={question.id}>
              {editing === question.id ? (
                <QuestionForm initial={toLibraryDraft(question)} answered={0} busy={busy} onCancel={() => setEditing(null)}
                  onSave={input => run(async () => {
                    const saved = await libraryApi.edit(question.id, input);
                    setQuestions(rows => rows?.map(row => row.id === saved.id ? saved : row) ?? rows);
                    setEditing(null);
                  })} />
              ) : (
                <>
                  <div className="question-summary">
                    <strong>{question.prompt}</strong>
                    <span className="muted">
                      {KIND_LABELS[question.kind]}{question.is_required ? " · required by default" : " · optional"}
                      {question.options.length ? ` · ${question.options.map(o => o.label).join(", ")}` : ""}
                      {question.used_by_jobs ? ` · asked by ${question.used_by_jobs} job${question.used_by_jobs === 1 ? "" : "s"}` : " · not used yet"}
                    </span>
                    {libraryRequirementText(question) && <span className="requirement-note">{libraryRequirementText(question)}</span>}
                  </div>
                  {!hidden && (
                    <div className="question-actions">
                      <button type="button" className="link" disabled={busy} onClick={() => setEditing(question.id)}>Edit</button>
                      <button type="button" className="link" disabled={busy} onClick={() => void run(async () => {
                        const result = await libraryApi.remove(question.id);
                        setQuestions(rows => rows?.filter(row => row.id !== question.id) ?? rows);
                        if (result.status === "retired") setRetired(rows => [{ ...question, retired_at: new Date().toISOString() }, ...rows]);
                        setNotice(result.status === "retired"
                          ? "Taken out of the library. The jobs already asking it keep their copies."
                          : "Removed from the library.");
                      })}>Remove</button>
                    </div>
                  )}
                </>
              )}
            </li>
          ))}
        </ol>
      )}
      {!hidden && retired.length > 0 && (
        <div className="retired-questions">
          <button type="button" className="link" aria-expanded={showRetired} onClick={() => setShowRetired(open => !open)}>
            {showRetired ? "Hide" : "Show"} {retired.length} taken out of the library
          </button>
          {showRetired && <ol className="question-list retired">
            {retired.map(question => <li key={question.id}>
              <div className="question-summary">
                <strong>{question.prompt}</strong>
                <span className="muted">
                  {KIND_LABELS[question.kind]} · taken out {formatDate(question.retired_at!)}
                  {question.used_by_jobs ? ` · still asked by ${question.used_by_jobs} job${question.used_by_jobs === 1 ? "" : "s"}` : ""}
                </span>
              </div>
              <div className="question-actions">
                <button type="button" className="link" disabled={busy} onClick={() => void run(async () => {
                  const back = await libraryApi.restore(question.id);
                  setRetired(rows => rows.filter(row => row.id !== question.id));
                  setQuestions(rows => [...(rows ?? []), back].sort((a, b) => a.prompt.localeCompare(b.prompt)));
                  setNotice("Back in the library.");
                })}>Put back</button>
              </div>
            </li>)}
          </ol>}
        </div>
      )}
      {!hidden && (editing === "new" ? (
        <QuestionForm initial={EMPTY_LIBRARY_DRAFT} answered={0} busy={busy} onCancel={() => setEditing(null)}
          onSave={input => run(async () => {
            const saved = await libraryApi.add(input);
            setQuestions(rows => [...(rows ?? []), saved].sort((a, b) => a.prompt.localeCompare(b.prompt)));
            setEditing(null);
            setNotice("Added. Jobs can take a copy when they add questions.");
          })} />
      ) : (
        <button type="button" className="secondary" disabled={busy} onClick={() => { setEditing("new"); setError(""); setNotice(""); }}>Add a shared question</button>
      ))}
    </section>
  );
}
