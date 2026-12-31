/**
 * The questions one interview asks: who owns each, and what was heard.
 *
 * Whoever schedules the interview divides the stage's question kit across the
 * panel: who asks each question, in what order, and which to leave out. A
 * question left to no one belongs to the whole panel.
 *
 * A note is written against the interviewer's own scorecard, so it is saved
 * once that scorecard exists. The prompt is stored with the note server-side,
 * which is what lets the bank be reworded later without rewriting history.
 */
import { useCallback, useEffect, useState, type FormEvent } from "react";
import { errorMessage, request } from "../api/client";

export type PanelQuestion = {
  id: string; question_id: string; assigned_to: string | null; position: number;
  prompt: string; guidance: string | null; tags: string[];
  attribute_id: string | null; attribute_name: string | null;
  assigned_to_name: string | null;
};
type Suggested = { id: string; prompt: string; guidance: string | null; tags: string[]; position: number };
type Panelist = { user_id: string; full_name: string };
export type PanelPlan = { assigned: PanelQuestion[]; suggested: Suggested[]; panel: Panelist[] };
/** What an interviewer wrote against one question, on their scorecard. */
export type QuestionNote = { question_id: string; prompt: string; note: string | null; guidance: string | null; retired_at: string | null };

export function fetchPanelQuestions(interviewId: string): Promise<PanelPlan> {
  return request<PanelPlan>(`/interviews/${interviewId}/questions`);
}

/** Who asks what, in order. Replaces the interview's whole plan. */
export function savePanelPlan(interviewId: string, assignments: { question_id: string; assigned_to: string | null }[]) {
  return request(`/interviews/${interviewId}/questions`, { method: "PUT", body: JSON.stringify({ assignments }) });
}

export function fetchQuestionNotes(scorecardId: string): Promise<QuestionNote[]> {
  return request<{ notes: QuestionNote[] }>(`/interviews/scorecards/${scorecardId}/questions`).then(found => found.notes ?? []);
}

/** Save one note per question. Returns the questions that would not save. */
export async function saveQuestionNotes(
  scorecardId: string,
  notes: { questionId: string; note: string }[],
): Promise<string[]> {
  const failed: string[] = [];
  for (const { questionId, note } of notes) {
    try {
      await request(`/interviews/scorecards/${scorecardId}/questions/${questionId}`, {
        method: "PUT",
        body: JSON.stringify({ note: note.trim() || null }),
      });
    } catch {
      failed.push(questionId);
    }
  }
  return failed;
}

/** Whose question is this? Unassigned questions belong to the whole panel. */
export function mine(question: PanelQuestion, userId: string | null): boolean {
  return question.assigned_to === null || question.assigned_to === userId;
}

/** What this panel asks and who asks it, and, for whoever schedules it, a way to divide it. */
export function PanelQuestionList({ interviewId, canPlan = false }: { interviewId: string; canPlan?: boolean }) {
  const [plan, setPlan] = useState<PanelPlan | null>(null);
  const [failed, setFailed] = useState(false);
  const [planning, setPlanning] = useState(false);
  const [notice, setNotice] = useState("");
  const load = useCallback(() => fetchPanelQuestions(interviewId), [interviewId]);
  useEffect(() => {
    let live = true;
    setFailed(false);
    load()
      .then(value => { if (live) setPlan(value); })
      .catch(() => { if (live) setFailed(true); });
    return () => { live = false; };
  }, [load]);

  if (failed) return <p className="muted">Could not load the questions for this interview.</p>;
  if (!plan) return <p className="muted">Loading questions…</p>;
  // An interview with no bank configured is the ordinary case, and this sits
  // inside the interview list: it renders nothing rather than taking the list
  // down with it when the shape is not what it expected.
  const assigned = plan.assigned ?? [];
  const suggested = plan.suggested ?? [];
  if (!assigned.length && !suggested.length) return null;

  if (planning) {
    return <PanelPlanner interviewId={interviewId} plan={plan} onCancel={() => setPlanning(false)}
      onSaved={async () => {
        setPlan(await load());
        setPlanning(false);
        setNotice("Saved. Each interviewer sees their questions on their scorecard.");
      }} />;
  }

  return <div className="workflow-details panel-questions">
    {assigned.length > 0 ? <>
      <strong>Questions for this interview</strong>
      <ol className="scorecard-list">
        {assigned.map(question => <li key={question.id}>
          {question.prompt}
          {" · "}
          {question.assigned_to_name ? <em>{question.assigned_to_name}</em> : <em>whole panel</em>}
          {question.attribute_name && ` · scores ${question.attribute_name}`}
          {question.guidance && <p className="muted">{question.guidance}</p>}
        </li>)}
      </ol>
    </> : <>
      <strong>This stage's question kit</strong>
      <p className="muted">Not yet divided across the panel.</p>
      <ol className="scorecard-list">
        {suggested.map(question => <li key={question.id}>{question.prompt}</li>)}
      </ol>
    </>}
    {notice && <p role="status" className="muted">{notice}</p>}
    {canPlan && <button type="button" className="link" onClick={() => { setNotice(""); setPlanning(true); }}>
      {assigned.length ? "Change who asks what" : "Divide the questions across the panel"}</button>}
  </div>;
}

type Row = { question_id: string; prompt: string; guidance: string | null; assigned_to: string | null };

/** Choose who asks each question, put them in order, and leave out any not wanted. */
function PanelPlanner({ interviewId, plan, onSaved, onCancel }: {
  interviewId: string; plan: PanelPlan; onSaved: () => Promise<void>; onCancel: () => void;
}) {
  const panel = plan.panel ?? [];
  const [rows, setRows] = useState<Row[]>(() => (plan.assigned ?? []).length
    ? plan.assigned.map(q => ({ question_id: q.question_id, prompt: q.prompt, guidance: q.guidance, assigned_to: q.assigned_to }))
    : (plan.suggested ?? []).map(q => ({ question_id: q.id, prompt: q.prompt, guidance: q.guidance, assigned_to: null })));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  // Kit questions not in the plan, to add back.
  const unused = (plan.suggested ?? []).filter(q => !rows.some(row => row.question_id === q.id));

  const change = (index: number, assignedTo: string | null) =>
    setRows(current => current.map((row, i) => i === index ? { ...row, assigned_to: assignedTo } : row));
  function move(index: number, by: number) {
    setRows(current => {
      const next = [...current];
      const [row] = next.splice(index, 1);
      if (!row) return current;
      next.splice(index + by, 0, row);
      return next;
    });
  }
  function add(questionId: string) {
    const question = (plan.suggested ?? []).find(q => q.id === questionId);
    if (question) setRows(current => [...current, { question_id: question.id, prompt: question.prompt, guidance: question.guidance, assigned_to: null }]);
  }
  /** One question each in turn, so the panel shares them out evenly. */
  const shareOut = () => setRows(current => current.map((row, i) => ({ ...row, assigned_to: panel[i % panel.length]?.user_id ?? null })));

  async function save(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      await savePanelPlan(interviewId, rows.map(row => ({ question_id: row.question_id, assigned_to: row.assigned_to })));
      await onSaved();
    } catch (caught) {
      setError(errorMessage(caught, "Could not save who asks what."));
      setBusy(false);
    }
  }

  return <form className="workflow-details panel-planner" aria-label="Divide the questions" onSubmit={save}><fieldset disabled={busy}>
    <strong>Who asks what</strong>
    <p className="muted">{panel.length
      ? "Give each question to one interviewer, or leave it to the whole panel. Each interviewer sees their questions on their scorecard, with room for notes."
      : "Add interviewers to this interview first. Until then every question belongs to the whole panel."}</p>
    {rows.length === 0 && <p className="muted">No questions. Add some from the kit below, or save to ask none.</p>}
    <ol className="panel-plan">
      {rows.map((row, index) => <li key={row.question_id}>
        <div className="panel-plan-question">{row.prompt}{row.guidance && <span className="muted">{row.guidance}</span>}</div>
        <select aria-label={`Who asks: ${row.prompt}`} value={row.assigned_to ?? ""} onChange={e => change(index, e.target.value || null)}>
          <option value="">Whole panel</option>
          {panel.map(person => <option key={person.user_id} value={person.user_id}>{person.full_name}</option>)}
        </select>
        <span className="panel-plan-actions">
          <button type="button" className="link" aria-label={`Move up: ${row.prompt}`} disabled={index === 0} onClick={() => move(index, -1)}>↑</button>
          <button type="button" className="link" aria-label={`Move down: ${row.prompt}`} disabled={index === rows.length - 1} onClick={() => move(index, 1)}>↓</button>
          <button type="button" className="link" aria-label={`Leave out: ${row.prompt}`} onClick={() => setRows(current => current.filter((_, i) => i !== index))}>Leave out</button>
        </span>
      </li>)}
    </ol>
    {unused.length > 0 && <label>Add a question from the kit
      <select value="" onChange={e => add(e.target.value)}>
        <option value="">Choose a question…</option>
        {unused.map(question => <option key={question.id} value={question.id}>{question.prompt}</option>)}
      </select></label>}
    {error && <p className="error" role="alert">{error}</p>}
    <div className="entry-actions">
      <button type="submit">{busy ? "Saving…" : "Save"}</button>
      {panel.length > 1 && rows.length > 0 && <button type="button" className="secondary" onClick={shareOut}>Share out evenly</button>}
      <button type="button" className="link" onClick={onCancel}>Cancel</button>
    </div>
  </fieldset></form>;
}
