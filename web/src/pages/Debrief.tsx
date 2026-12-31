/**
 * The debrief (migration 0094): the panel's feedback side by side, where it
 * disagrees, each member's vote, and the decision, made as a pipeline move.
 *
 * Someone who still owes feedback sees only what they owe: reading the panel
 * first would anchor them, which is what structured feedback exists to avoid.
 */

import { useEffect, useState, type FormEvent } from "react";
import { Link, useParams } from "react-router";
import { api, errorMessage, type ReasonCode } from "../api/client";
import { VOTES, interviewsApi, type Debrief, type DebriefVote } from "../api/interviews";
import { ErrorState, Icon, LoadingState, PageHeading, StatusBadge } from "../components/ui";
import { formatKind } from "../components/interviewShared";
import { formatDate, formatDateTime } from "../dates";
import { useBlindReview } from "../blind";

const voteLabel = (vote: string) => VOTES.find((item) => item.vote === vote)?.label ?? formatKind(vote);
const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

export function DebriefPage() {
  const blind = useBlindReview();
  const { applicationId = "" } = useParams();
  const [debrief, setDebrief] = useState<Debrief | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  // What was just decided here, until the reader chooses to debrief the next stage.
  const [decided, setDecided] = useState<Outcome | null>(null);
  useEffect(() => {
    let live = true;
    setError(null);
    interviewsApi.debrief(applicationId)
      .then((found) => { if (live) setDebrief(found); })
      .catch((caught) => { if (live) setError(errorMessage(caught, "Could not load the debrief.")); });
    return () => { live = false; };
  }, [applicationId, attempt]);

  if (error) return <div className="page"><ErrorState message={error} onRetry={() => setAttempt((n) => n + 1)} /></div>;
  if (!debrief) return <div className="page"><LoadingState label="Gathering the panel's feedback…" /></div>;

  const profile = `/candidates/${debrief.candidate_id}?tab=interviews`;
  // Feedback is late only for interviews that have happened; later ones are just ahead.
  const happened = (start: string | null) => !!start && new Date(start).getTime() <= Date.now();
  const waiting = debrief.interviews.filter((i) => happened(i.scheduled_start))
    .flatMap((i) => i.panel.filter((p) => !p.sent).map((p) => p.name ?? "Someone"));
  return (
    <div className="page debrief-page">
      <Link className="back-link" to={profile}><Icon name="back" size={16}/>{blind.name(debrief.candidate_id, debrief.candidate_name)}</Link>
      <PageHeading eyebrow="DEBRIEF" title={`${blind.name(debrief.candidate_id, debrief.candidate_name)} · ${debrief.job_title}`}
        description={debrief.stage_name ? `Now at ${debrief.stage_name}. Read the panel, vote, then decide.` : "Read the panel, vote, then decide."} />

      <section className="card debrief-panel" aria-labelledby="panel-heading">
        <h2 id="panel-heading">The panel</h2>
        {debrief.interviews.length === 0 ? <p className="muted">No interviews yet.</p> : (
          <ul className="debrief-interviews">
            {debrief.interviews.map((interview) => (
              <li key={interview.id}>
                <strong>{interview.title}</strong>
                <span className="muted">{[interview.stage_name, interview.scheduled_start ? formatDate(interview.scheduled_start) : null].filter(Boolean).join(" · ")}</span>
                <span className="debrief-people">
                  {interview.panel.map((person) => (
                    <span key={person.user_id} className={`debrief-person${person.sent ? " sent" : ""}`}>
                      {person.sent ? <Icon name="check" size={16} /> : <Icon name="clock" size={16} />}
                      {person.name ?? "Someone"}{person.sent ? "" : happened(interview.scheduled_start) ? " (waiting)" : " (not yet)"}
                    </span>
                  ))}
                </span>
              </li>
            ))}
          </ul>
        )}
        {!debrief.locked && waiting.length > 0 && <p className="hint">Still to send feedback: {waiting.join(", ")}.</p>}
      </section>

      {debrief.locked ? (
        <section className="card debrief-locked" role="status">
          <h2>Send your own feedback first</h2>
          <p className="muted">
            So that everyone's view is their own, the panel's feedback opens once yours is in. You are on the panel for:
          </p>
          <ul>{debrief.owed.map((item) => {
            const start = debrief.interviews.find((i) => i.id === item.interview_id)?.scheduled_start ?? null;
            return <li key={item.interview_id}><Link to={`/candidates/${debrief.candidate_id}?tab=interviews&interview=${item.interview_id}`}>{item.title}</Link>
              {start && !happened(start) ? <span className="muted"> · {formatDateTime(start)}, still ahead</span> : null}</li>;
          })}</ul>
        </section>
      ) : <>
        {debrief.disagreements.length > 0 && (
          <section className="card debrief-split" aria-labelledby="split-heading">
            <h2 id="split-heading">Where the panel disagrees</h2>
            <ul>{debrief.disagreements.map((line) => <li key={line}>{line}</li>)}</ul>
            <p className="muted">Talk these through before voting, rather than averaging them away.</p>
          </section>
        )}

        <section className="card" aria-labelledby="verdict-heading">
          <h2 id="verdict-heading">Recommendations</h2>
          {debrief.verdicts.length === 0 ? <p className="muted">Nobody has sent feedback yet.</p> : (
            <ul className="debrief-verdicts">
              {debrief.verdicts.map((verdict) => (
                <li key={verdict.scorecard_id}>
                  <span className={`verdict verdict-${verdict.overall ?? "none"}`}>{verdict.overall ? formatKind(verdict.overall) : "No recommendation"}</span>
                  <span><strong>{verdict.interviewer ?? "Someone"}</strong> · {verdict.interview_title}</span>
                  {verdict.summary && <p>{verdict.summary}</p>}
                </li>
              ))}
            </ul>
          )}
        </section>

        {debrief.criteria.length > 0 && (
          <section className="card" aria-labelledby="criteria-heading">
            <h2 id="criteria-heading">By criterion</h2>
            <div className="table-scroll">
              <table className="debrief-matrix">
                <thead><tr><th>Criterion</th>{debrief.verdicts.map((v) => <th key={v.scorecard_id}>{v.interviewer ?? "Someone"}<small>{v.interview_title}</small></th>)}</tr></thead>
                <tbody>{debrief.criteria.map((criterion) => (
                  <tr key={criterion.name} className={criterion.split ? "split" : ""}>
                    <th scope="row">{criterion.name}{criterion.split && <span className="split-flag">Disagreement</span>}</th>
                    {debrief.verdicts.map((v) => {
                      const cell = criterion.cells.find((c) => c.scorecard_id === v.scorecard_id);
                      const shown = !cell ? "—" : cell.rating != null ? `${cell.rating}${cell.scale_max ? ` / ${cell.scale_max}` : ""}`
                        : cell.yes_no != null ? (cell.yes_no ? "Yes" : "No") : cell.text ?? "—";
                      return <td key={v.scorecard_id} title={cell?.note ?? undefined}>{shown}{cell?.note && <small>{cell.note}</small>}</td>;
                    })}
                  </tr>
                ))}</tbody>
              </table>
            </div>
          </section>
        )}

        {decided ? <Decided debrief={debrief} outcome={decided} onStay={() => setDecided(null)} /> : <>
          {/* Remounted per stage: a decision starts the next round's votes afresh. */}
          <Votes key={debrief.stage_id ?? "none"} debrief={debrief} onChanged={setDebrief} />
          {debrief.can_decide && <Decide debrief={debrief} onDecided={(next, outcome) => { setDebrief(next); setDecided(outcome); }} />}
        </>}

        {debrief.decisions.length > 0 && (
          <section className="card" aria-labelledby="history-heading">
            <h2 id="history-heading">Decided</h2>
            <ul className="debrief-history">
              {debrief.decisions.map((d, index) => (
                <li key={index}>
                  <StatusBadge value={d.outcome === "advance" ? "advanced" : d.outcome === "reject" ? "rejected" : "on_hold"} />{" "}
                  {d.stage_name ? `At ${d.stage_name}, ` : ""}by {d.decided_by_name ?? "someone"}, {formatDateTime(d.decided_at)}
                  {Object.keys(d.tally).length > 0 && <span className="muted"> · votes: {Object.entries(d.tally).map(([vote, n]) => `${n} ${voteLabel(vote).toLowerCase()}`).join(", ")}</span>}
                  {d.note && <p>{d.note}</p>}
                </li>
              ))}
            </ul>
          </section>
        )}
      </>}
    </div>
  );
}

function Votes({ debrief, onChanged }: { debrief: Debrief; onChanged: (next: Debrief) => void }) {
  const [choice, setChoice] = useState<DebriefVote | null>(debrief.my_vote?.vote ?? null);
  const [note, setNote] = useState(debrief.my_vote?.note ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const total = debrief.votes.length;
  return (
    <section className="card debrief-votes" aria-labelledby="votes-heading">
      <h2 id="votes-heading">Votes{debrief.stage_name ? ` at ${debrief.stage_name}` : ""}</h2>
      {total > 0 && (
        <div className="vote-tally" aria-label="Votes so far">
          {VOTES.map(({ vote, label }) => {
            const n = debrief.tally[vote] ?? 0;
            return n ? <span key={vote} className={`vote-chip vote-${vote}`}>{label}: {n}</span> : null;
          })}
        </div>
      )}
      <ul className="vote-list">
        {debrief.votes.map((v) => (
          <li key={v.user_id}><strong>{v.name ?? "Someone"}</strong>: {voteLabel(v.vote)}{v.note ? ` · ${v.note}` : ""}</li>
        ))}
      </ul>
      {debrief.can_vote && (
        <form onSubmit={(event: FormEvent) => {
          event.preventDefault();
          if (!choice) return;
          setBusy(true);
          setError(null);
          interviewsApi.vote(debrief.application_id, choice, note.trim() || null)
            .then(onChanged)
            .catch((caught) => setError(errorMessage(caught, "Could not record your vote.")))
            .finally(() => setBusy(false));
        }}>
          <fieldset className="vote-choice">
            <legend>{debrief.my_vote ? "Your vote (you can change it)" : "Your vote"}</legend>
            {VOTES.map(({ vote, label }) => (
              <label key={vote} className={`vote-option${choice === vote ? " chosen" : ""}`}>
                <input type="radio" name="debrief-vote" checked={choice === vote} onChange={() => setChoice(vote)} />{label}
              </label>
            ))}
          </fieldset>
          <label htmlFor="vote-note">Why (optional)</label>
          <input id="vote-note" maxLength={2000} value={note} onChange={(event) => setNote(event.target.value)} />
          {error && <p className="error" role="alert">{error}</p>}
          <div className="job-actions"><button type="submit" disabled={busy || !choice}>{debrief.my_vote ? "Change vote" : "Vote"}</button></div>
        </form>
      )}
      {!total && !debrief.can_vote && <p className="muted">No votes.</p>}
      {total > 0 && <p className="muted">{plural(total, "vote")} so far. Votes inform the decision; whoever manages the job makes it.</p>}
    </section>
  );
}

type Outcome = "advance" | "reject" | "hold";

/** Said once a decision is in, with the step that usually follows it. */
function Decided({ debrief, outcome, onStay }: { debrief: Debrief; outcome: Outcome; onStay: () => void }) {
  const blind = useBlindReview();
  const name = blind.name(debrief.candidate_id, debrief.candidate_name);
  const profile = `/candidates/${debrief.candidate_id}`;
  const [said, to, label] =
    outcome === "reject" ? [`${name} is not progressing for ${debrief.job_title}.`, `${profile}?tab=applications`, "Back to their applications"]
    : outcome === "hold" ? [`${name} is on hold for ${debrief.job_title}.`, `${profile}?tab=applications`, "Back to their applications"]
    : debrief.status === "hired" || debrief.stage_kind === "hired" ? [`${name} is hired.`, `${profile}?tab=applications`, "Back to their applications"]
    : debrief.stage_kind === "offer" ? [`${name} moved to ${debrief.stage_name ?? "the offer stage"}.`, `${profile}?tab=applications`, "Draft the offer"]
    : [`${name} moved to ${debrief.stage_name ?? "the next stage"}.`, `${profile}?tab=interviews`, "Schedule the next interview"];
  return (
    <section className="card debrief-done" role="status" aria-labelledby="decided-heading">
      <h2 id="decided-heading">Decision recorded</h2>
      <p>{said}</p>
      <div className="job-actions">
        <Link className="button" to={to}>{label}</Link>
        {outcome === "advance" && debrief.status === "active" && debrief.stage_name && (
          <button type="button" className="link" onClick={onStay}>Debrief {debrief.stage_name} here</button>
        )}
      </div>
    </section>
  );
}

function Decide({ debrief, onDecided }: { debrief: Debrief; onDecided: (next: Debrief, outcome: Outcome) => void }) {
  const [outcome, setOutcome] = useState<Outcome>("advance");
  const [stage, setStage] = useState(debrief.later_stages[0]?.id ?? "");
  const [reasons, setReasons] = useState<ReasonCode[]>([]);
  const [reason, setReason] = useState("");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    setReason("");
    if (outcome === "advance") return;
    api.reasonCodes(outcome === "reject" ? "rejection" : "hold").then(setReasons).catch(() => setReasons([]));
  }, [outcome]);
  const needsNote = reasons.find((r) => r.id === reason)?.requires_note ?? false;
  const ready = outcome === "advance" ? !!stage : !!reason && (!needsNote || !!note.trim());
  return (
    <form className="card debrief-decide" aria-label="Decide" onSubmit={(event) => {
      event.preventDefault();
      if (!ready) return;
      setBusy(true);
      setError(null);
      interviewsApi.decide(debrief.application_id, {
        outcome, to_stage_id: outcome === "advance" ? stage : null,
        reason_code_id: outcome === "advance" ? null : reason, note: note.trim() || null,
      }).then((next) => onDecided(next, outcome))
        .catch((caught) => setError(errorMessage(caught, "Could not record the decision.")))
        .finally(() => setBusy(false));
    }}>
      <h2>Decide</h2>
      <p className="muted">The decision moves the candidate in the pipeline and goes in the decision log, with the votes as they stand.</p>
      <fieldset className="outcome-choice decide-choice">
        <legend className="sr-only">Decision</legend>
        {([["advance", "Move forward"], ["hold", "Put on hold"], ["reject", "Not progressing"]] as const).map(([value, label]) => (
          <label key={value} className={`outcome-option${outcome === value ? " chosen" : ""}`}>
            <input type="radio" name="decide" checked={outcome === value} onChange={() => setOutcome(value)} /><span><strong>{label}</strong></span>
          </label>
        ))}
      </fieldset>
      {outcome === "advance" ? (
        debrief.later_stages.length ? <>
          <label htmlFor="decide-stage">To stage</label>
          <select id="decide-stage" value={stage} onChange={(event) => setStage(event.target.value)}>
            {debrief.later_stages.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
          </select>
        </> : <p className="hint">This is the last stage. Hire them from their profile.</p>
      ) : <>
        <label htmlFor="decide-reason">Reason</label>
        <select id="decide-reason" value={reason} onChange={(event) => setReason(event.target.value)}>
          <option value="">Choose a reason</option>
          {reasons.map((r) => <option key={r.id} value={r.id}>{r.label}</option>)}
        </select>
      </>}
      <label htmlFor="decide-note">{needsNote ? "Note (this reason needs one)" : "Note (optional)"}</label>
      <textarea id="decide-note" rows={2} maxLength={2000} value={note} onChange={(event) => setNote(event.target.value)} />
      {error && <p className="error" role="alert">{error}</p>}
      <div className="job-actions"><button type="submit" disabled={busy || !ready}>{busy ? "Recording…" : "Record the decision"}</button></div>
    </form>
  );
}
