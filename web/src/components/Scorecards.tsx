/**
 * Scorecards: the form an interviewer fills in, and a submitted one's answers.
 */

import { useEffect, useState, type FormEvent } from "react";
import { useAuth } from "../auth";
import { ApiError, api, type ScorecardAttributeRow, type ScorecardDetail } from "../api/client";
import { fetchPanelQuestions, fetchQuestionNotes, mine, saveQuestionNotes, type PanelQuestion, type QuestionNote } from "./PanelQuestions";
import { RECOMMENDATIONS, formatKind } from "./interviewShared";

/** One submitted scorecard's answers, named from the template it was scored on,
 * and the notes its author wrote against the questions they asked. */
/** A number on a rating scale with what it means, so nobody has to guess which end is good. */
export function ratingLabel(value: number, min: number, max: number): string {
  const steps = max - min + 1;
  const words = steps === 4 ? ["Well below the bar", "Below the bar", "Meets the bar", "Above the bar"]
    : steps === 5 ? ["Well below the bar", "Below the bar", "Meets the bar", "Above the bar", "Well above the bar"]
    : null;
  if (words) return `${value} · ${words[value - min]}`;
  return value === min ? `${value} · lowest` : value === max ? `${value} · highest` : String(value);
}

export function ScorecardAnswers({
  applicationId,
  interviewId,
  scorecardId,
}: {
  applicationId: string;
  interviewId: string;
  scorecardId: string;
}) {
  const [detail, setDetail] = useState<ScorecardDetail | null>(null);
  const [names, setNames] = useState<Record<string, string>>({});
  const [notes, setNotes] = useState<QuestionNote[]>([]);
  const [error, setError] = useState(false);

  useEffect(() => {
    let live = true;
    Promise.all([
      api.scorecard(applicationId, interviewId, scorecardId),
      // Once a scorecard exists the interview's template is the one it used.
      api.scorecardAttributes(applicationId, interviewId).catch(() => [] as ScorecardAttributeRow[]),
      // Most interviews use no question bank; that is no reason to hide the answers.
      fetchQuestionNotes(scorecardId).catch(() => [] as QuestionNote[]),
    ])
      .then(([card, attributes, written]) => {
        if (!live) return;
        setDetail(card);
        setNames(Object.fromEntries(attributes.map((a) => [a.id, a.name])));
        setNotes(written.filter((n) => n.note?.trim()));
      })
      .catch(() => { if (live) setError(true); });
    return () => { live = false; };
  }, [applicationId, interviewId, scorecardId]);

  if (error) return <p className="error" role="alert">Could not load these answers.</p>;
  if (!detail) return <p className="muted">Loading answers…</p>;
  return (
    <>
      {detail.responses.length ? (
        <dl className="scorecard-answers">
          {detail.responses.map((response) => (
            <div key={response.attribute_id}>
              <dt>{names[response.attribute_id] ?? "Removed question"}</dt>
              <dd>
                {response.rating !== null && response.rating !== undefined ? response.rating
                  : response.bool_value !== null && response.bool_value !== undefined ? (response.bool_value ? "Yes" : "No")
                  : response.text_value ?? "—"}
                {response.note ? ` — ${response.note}` : ""}
              </dd>
            </div>
          ))}
        </dl>
      ) : <p className="muted">No individual answers were recorded.</p>}
      {notes.length > 0 && (
        <section className="question-notes" aria-label="Notes on the questions asked">
          <strong>Notes on the questions asked</strong>
          <dl className="scorecard-answers">
            {notes.map((n) => (
              <div key={n.question_id}>
                <dt>{n.prompt}</dt>
                <dd>{n.note}</dd>
              </div>
            ))}
          </dl>
        </section>
      )}
    </>
  );
}

export function ScorecardForm({
  applicationId,
  interviewId,
  onSubmitted,
}: {
  applicationId: string;
  interviewId: string;
  onSubmitted: () => Promise<void>;
}) {
  const { identity } = useAuth();
  const [attributes, setAttributes] = useState<ScorecardAttributeRow[] | null>(null);
  const [loadError, setLoadError] = useState(false);
  const [loadVersion, setLoadVersion] = useState(0);
  const [answers, setAnswers] = useState<Record<string, string>>({});
  const [questions, setQuestions] = useState<PanelQuestion[]>([]);
  const [notes, setNotes] = useState<Record<string, string>>({});
  // No verdict until the interviewer gives one: a preset would be a recommendation nobody made.
  const [overall, setOverall] = useState<(typeof RECOMMENDATIONS)[number] | "">("");
  const [summary, setSummary] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let live = true;
    setLoadError(false);
    setAttributes(null);
    setAnswers({});
    setQuestions([]);
    setNotes({});
    api
      .scorecardAttributes(applicationId, interviewId)
      .then(rows => { if (live) setAttributes(rows); })
      .catch(() => { if (live) setLoadError(true); });
    // A missing or empty bank is ordinary; it must not block feedback.
    fetchPanelQuestions(interviewId)
      .then(plan => {
        if (live) setQuestions((plan.assigned ?? []).filter(q => mine(q, identity?.user_id ?? null)));
      })
      .catch(() => { if (live) setQuestions([]); });
    return () => { live = false; };
  }, [applicationId, interviewId, loadVersion, identity?.user_id]);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!overall) return;
    setBusy(true);
    setError(null);
    try {
      const card = await api.submitScorecard(applicationId, interviewId, {
        overall,
        summary: summary.trim() || null,
        responses: (attributes ?? []).flatMap(a => {
          const answer = answers[a.id] ?? "";
          if (!answer.trim()) return [];
          return [{ attribute_id: a.id,
            ...(a.kind === "yes_no" ? { bool_value: answer === "true" }
              : a.kind === "text" ? { text_value: answer.trim() }
              : { rating: Number(answer) }) }];
        }),
      });
      const written = questions
        .map(q => ({ questionId: q.question_id, note: notes[q.question_id] ?? "" }))
        .filter(entry => entry.note.trim());
      const failed = written.length ? await saveQuestionNotes(card.id, written) : [];
      await onSubmitted();
      if (failed.length) {
        setError(`The scorecard was submitted, but ${failed.length} question note${failed.length === 1 ? "" : "s"} did not save. Reopen the scorecard to add them.`);
      }
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : "That did not submit.");
    } finally {
      setBusy(false);
    }
  }

  if (loadError) return <p className="error" role="alert">
    Could not load the scorecard. <button type="button" onClick={() => setLoadVersion(v => v + 1)}>Retry scorecard</button>
  </p>;
  if (attributes === null) return <p className="muted">Loading scorecard…</p>;

  return (
    <form className="note-form" onSubmit={submit}>
      {attributes.length === 0 && (
        <p className="muted">No scorecard template is configured for this organization.</p>
      )}
      {questions.length > 0 && <fieldset><legend>Your questions</legend>
        {questions.map(question => <div key={question.id}>
          <label htmlFor={`q-${question.question_id}`}>{question.prompt}</label>
          {question.guidance && <p className="muted">{question.guidance}</p>}
          <textarea id={`q-${question.question_id}`} maxLength={10000}
            value={notes[question.question_id] ?? ""}
            onChange={e => setNotes(rows => ({ ...rows, [question.question_id]: e.target.value }))} />
        </div>)}
      </fieldset>}
      {attributes.map((attribute) => (
        <div key={attribute.id}>
          <label htmlFor={`attr-${attribute.id}`}>{attribute.name}</label>
          {attribute.description && <p className="muted">{attribute.description}</p>}
          {attribute.kind === "text" ? <textarea id={`attr-${attribute.id}`}
            required={attribute.is_required} maxLength={2000} value={answers[attribute.id] ?? ""}
            onChange={e => setAnswers(rows => ({ ...rows, [attribute.id]: e.target.value }))} /> : <select
            id={`attr-${attribute.id}`}
            required={attribute.is_required}
            value={answers[attribute.id] ?? ""}
            onChange={(event) =>
              setAnswers((rows) => ({ ...rows, [attribute.id]: event.target.value }))
            }
          >
            <option value="">Choose an answer</option>
            {attribute.kind === "yes_no" ? <><option value="true">Yes</option><option value="false">No</option></> : Array.from(
              { length: attribute.scale_max - attribute.scale_min + 1 },
              (_, i) => attribute.scale_min + i,
            ).map((value) => (
              <option key={value} value={value}>
                {ratingLabel(value, attribute.scale_min, attribute.scale_max)}
              </option>
            ))}
          </select>}
        </div>
      ))}

      <label htmlFor="overall">Overall</label>
      <select
        id="overall"
        required
        value={overall}
        onChange={(event) => setOverall(event.target.value as (typeof RECOMMENDATIONS)[number])}
      >
        <option value="" disabled>Choose your recommendation</option>
        {RECOMMENDATIONS.map((value) => (
          <option key={value} value={value}>
            {formatKind(value)}
          </option>
        ))}
      </select>

      <label htmlFor="summary">Summary</label>
      <textarea
        id="summary"
        value={summary}
        onChange={(event) => setSummary(event.target.value)}
      />

      {error && <p className="error">{error}</p>}
      <div className="note-form-actions">
        <span />
        <button type="submit" disabled={busy || attributes.length === 0 || !overall}>
          {busy ? "Submitting…" : "Submit scorecard"}
        </button>
      </div>
    </form>
  );
}

