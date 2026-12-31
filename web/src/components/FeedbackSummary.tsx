/**
 * A model's synthesis of what the panel said, and the person who signs it off.
 *
 * Disagreement is rendered first and loudest. A synthesis that reads as a
 * verdict would defeat the point: this helps a hiring manager read four
 * scorecards quickly, it does not decide anything, and the interface should not
 * let it look like it did.
 *
 * Nothing is fetched for an interviewer who still owes feedback at this stage —
 * the server returns nothing to them, so this renders nothing.
 */
import { useEffect, useRef, useState } from "react";
import { request, errorMessage } from "../api/client";

type Point = { point: string; interviewers?: string[] };
type SplitPoint = { point: string; positions?: string[] };
type Summary = {
  id: string; summary: string; status: "pending_review" | "released";
  agreed: Point[]; split: SplitPoint[]; unresolved: Point[];
  created_at: string; review_note: string | null;
  reviewed_by_name: string | null; reviewed_at: string | null;
  stale_by: number;
};

export function FeedbackSummary({ applicationId, canManage }: {
  applicationId: string; canManage: boolean;
}) {
  const [summary, setSummary] = useState<Summary | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [available, setAvailable] = useState(false);
  const [error, setError] = useState("");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [version, setVersion] = useState(0);
  const acting = useRef(false);
  const reload = () => setVersion(v => v + 1);

  useEffect(() => {
    let live = true;
    request<{ summary: Summary | null; available?: boolean }>(`/applications/${applicationId}/feedback-summary`)
      .then(value => {
        if (!live) return;
        setSummary(value?.summary ?? null);
        setAvailable(value?.available ?? false);
        setLoaded(true);
        setError("");
      })
      .catch(() => { if (live) { setSummary(null); setLoaded(true); } });
    return () => { live = false; };
  }, [applicationId, version]);

  async function act(path: string, body: unknown, failure: string) {
    if (acting.current) return;
    acting.current = true; setBusy(true); setError("");
    try {
      await request(`/applications/${applicationId}/feedback-summary${path}`, {
        method: "POST", body: JSON.stringify(body),
      });
      setNote("");
      reload();
    } catch (e) { setError(errorMessage(e, failure)); }
    finally { acting.current = false; setBusy(false); }
  }

  if (!loaded) return null;
  if (!summary && (!canManage || !available)) return null;

  return <div className="workflow-details">
    <strong>Panel summary</strong>
    {error && <p className="error" role="alert">{error}</p>}

    {!summary && canManage && <>
      <p className="muted">Draw the submitted scorecards for this application into one
        read. A person reviews it before anyone else sees it, and it never records a
        decision.</p>
      <button type="button" disabled={busy}
        onClick={() => void act("", {}, "Could not summarize the feedback.")}>
        {busy ? "Summarizing…" : "Summarize the feedback"}
      </button>
    </>}

    {summary && <>
      {summary.status === "pending_review" &&
        <p className="muted">Waiting for review. Only people who can manage this job can see it.</p>}
      {summary.stale_by > 0 && <p className="muted">
        {summary.stale_by} scorecard{summary.stale_by === 1 ? "" : "s"} submitted since this was
        written. Summarize again to take {summary.stale_by === 1 ? "it" : "them"} in.
      </p>}

      <p>{summary.summary}</p>

      {!!summary.split?.length && <div>
        <strong>Where the panel did not agree</strong>
        <ul className="scorecard-list">
          {summary.split.map((row, i) => <li key={i}>{row.point}
            {!!row.positions?.length && <ul>
              {row.positions.map((position, n) => <li key={n}>{position}</li>)}
            </ul>}
          </li>)}
        </ul>
      </div>}

      {!!summary.agreed?.length && <div>
        <strong>Where they agreed</strong>
        <ul className="scorecard-list">
          {summary.agreed.map((row, i) => <li key={i}>{row.point}
            {!!row.interviewers?.length && <span className="muted"> — {row.interviewers.join(", ")}</span>}
          </li>)}
        </ul>
      </div>}

      {!!summary.unresolved?.length && <div>
        <strong>Nobody probed</strong>
        <ul className="scorecard-list">
          {summary.unresolved.map((row, i) => <li key={i}>{row.point}</li>)}
        </ul>
      </div>}

      <p className="muted">Written by a model from the submitted scorecards. It does not
        assess the candidate and records no decision.</p>

      {summary.status === "pending_review" && canManage && <>
        <label>Note (optional to release, required to reject)
          <input maxLength={2000} value={note} onChange={e => setNote(e.target.value)} /></label>
        <div className="entry-actions">
          <button type="button" disabled={busy} onClick={() =>
            void act(`/${summary.id}/release`, { note: note.trim() || null },
              "Could not release the summary.")}>Release to the hiring team</button>
          <button type="button" disabled={busy || !note.trim()}
            title={note.trim() ? undefined : "Say why before rejecting"}
            onClick={() => void act(`/${summary.id}/reject`, { note: note.trim() },
              "Could not reject the summary.")}>Reject</button>
        </div>
      </>}

      {summary.status === "released" && summary.reviewed_by_name &&
        <p className="muted">Released by {summary.reviewed_by_name}
          {summary.review_note ? ` — ${summary.review_note}` : ""}</p>}
    </>}
  </div>;
}
