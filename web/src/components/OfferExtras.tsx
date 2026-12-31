/**
 * The parts of an offer added in migration 0095: where its approval chain
 * stands, its history through negotiation, recording what the candidate asked
 * for, and the start checklist once it is accepted.
 */

import { useEffect, useState, type FormEvent } from "react";
import { Link } from "react-router";
import { errorMessage } from "../api/client";
import { EVENT_LABELS, FIELD_LABELS, offersApi, shown, type ApprovalStep, type OfferEvent, type Starter } from "../api/offers";
import type { Offer } from "../api/workflows";
import { formatDate, formatDateTime } from "../dates";

export function ApprovalSteps({ steps }: { steps: ApprovalStep[] }) {
  if (!steps.length) return null;
  return (
    <ol className="approval-steps" aria-label="Approval chain">
      {steps.map((step) => (
        <li key={step.position} className={`approval-step ${step.status}${step.current ? " current" : ""}`}>
          <strong>{step.label ?? `Step ${step.position}`}</strong>: {step.approver_name ?? "a former member"}
          {" · "}
          {step.status === "approved" ? `approved${step.decided_at ? ` ${formatDate(step.decided_at)}` : ""}`
            : step.status === "sent_back" ? "sent it back"
            : step.status === "skipped" ? "not needed"
            : step.current ? "their turn" : "after the step before"}
          {step.note && <span className="muted"> · “{step.note}”</span>}
        </li>
      ))}
    </ol>
  );
}

export function OfferHistory({ applicationId, offerId, version }: { applicationId: string; offerId: string; version: number }) {
  const [events, setEvents] = useState<OfferEvent[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    offersApi.history(applicationId, offerId)
      .then((rows) => { if (live) setEvents(rows); })
      .catch((caught) => { if (live) setError(errorMessage(caught, "Could not load the history.")); });
    return () => { live = false; };
  }, [applicationId, offerId, version]);
  if (error) return <p className="error">{error}</p>;
  if (!events) return <p className="muted">Loading…</p>;
  return (
    <ol className="offer-history">
      {events.map((event, index) => (
        <li key={index} className={`offer-event offer-event-${event.kind}`}>
          <span className="offer-event-head"><strong>{EVENT_LABELS[event.kind] ?? event.kind}</strong>
            <span className="muted"> · {formatDateTime(event.at)}{event.actor_name ? ` · ${event.actor_name}` : event.kind === "accepted" || event.kind === "declined" ? " · the candidate" : ""}</span></span>
          {event.changes.length > 0 && (
            <ul className="offer-changes">
              {event.changes.map((change, i) => {
                const field = FIELD_LABELS[String(change.field)] ?? String(change.field);
                return <li key={i}>{event.kind === "candidate_asked"
                  ? `${field}: ${shown(change.to)}${change.from != null ? ` (offered ${shown(change.from)})` : ""}`
                  : `${field}: ${shown(change.from)} → ${shown(change.to)}`}</li>;
              })}
            </ul>
          )}
          {event.note && <p className="offer-event-note">{event.kind === "candidate_asked" ? `“${event.note}”` : event.note}</p>}
        </li>
      ))}
    </ol>
  );
}

/** "The candidate came back": what they asked for, and whether to revise. */
export function CandidateAskForm({ applicationId, offer, onRecorded }: { applicationId: string; offer: Offer; onRecorded: () => void }) {
  const [ask, setAsk] = useState("");
  const [pay, setPay] = useState("");
  const [start, setStart] = useState("");
  const [revise, setRevise] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await offersApi.ask(applicationId, offer.id, { ask: ask.trim(), base_salary: pay || null, start_date: start || null, revise });
      setAsk(""); setPay(""); setStart("");
      onRecorded();
    } catch (caught) {
      setError(errorMessage(caught, "Could not record that."));
    } finally {
      setBusy(false);
    }
  }
  return (
    <form className="candidate-ask" onSubmit={submit}>
      <label htmlFor={`ask-${offer.id}`}>What did they ask for?</label>
      <textarea id={`ask-${offer.id}`} rows={2} maxLength={2000} required value={ask} onChange={(e) => setAsk(e.target.value)}
        placeholder="Has a competing offer at 100k and would like to start in January." />
      <div className="pair">
        <div>
          <label htmlFor={`ask-pay-${offer.id}`}>Base pay they asked for ({offer.currency}, optional)</label>
          <input id={`ask-pay-${offer.id}`} type="number" min={0} value={pay} onChange={(e) => setPay(e.target.value)} />
        </div>
        <div>
          <label htmlFor={`ask-start-${offer.id}`}>Start date they asked for (optional)</label>
          <input id={`ask-start-${offer.id}`} type="date" value={start} onChange={(e) => setStart(e.target.value)} />
        </div>
      </div>
      <label className="check">
        <input type="checkbox" checked={revise} onChange={(e) => setRevise(e.target.checked)} />
        <span>Return the offer to draft to revise it (any letter waiting for a signature is withdrawn)</span>
      </label>
      {error && <p className="error" role="alert">{error}</p>}
      <button type="submit" disabled={busy || !ask.trim()}>{busy ? "Recording…" : "Record their ask"}</button>
    </form>
  );
}

/** On an accepted offer: how getting them ready is going. */
export function StarterSummary({ applicationId }: { applicationId: string }) {
  const [starter, setStarter] = useState<Starter | null | undefined>(undefined);
  useEffect(() => {
    let live = true;
    offersApi.starterFor(applicationId).then((found) => { if (live) setStarter(found); }).catch(() => { if (live) setStarter(null); });
    return () => { live = false; };
  }, [applicationId]);
  if (!starter) return null;
  return (
    <p className="starter-summary">
      <strong>Getting ready:</strong> {starter.done} of {starter.total} done
      {starter.start_date ? `, starting ${formatDate(`${starter.start_date}T00:00:00`)}` : ", no start date yet"}
      {starter.late ? <span className="load-flag">{starter.late} late</span> : null}{" "}
      <Link to={`/onboarding#${starter.id}`}>Open the checklist</Link>
    </p>
  );
}
