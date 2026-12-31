/**
 * People who are probably the same person under two records (migration 0093):
 * a review page that shows each pair side by side, to merge or to mark as two
 * different people, and a note on a profile that has a likely twin. Both are
 * administrators', as merging is.
 */

import { useEffect, useState } from "react";
import { Link } from "react-router";
import { candidatesApi, type DuplicatePair, type DuplicateSide } from "../api/candidates";
import { api, errorMessage } from "../api/client";
import { formatDate } from "../dates";
import { EmptyState, ErrorState, Icon, LoadingState, PageHeading } from "./ui";

/** The record to keep by default: the one with more history, then the older one. */
export function likelyKeeper(pair: DuplicatePair): DuplicateSide {
  const { first, second } = pair;
  if (first.applications !== second.applications) return first.applications > second.applications ? first : second;
  return first.created_at <= second.created_at ? first : second;
}

const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

function SideCard({ side, keep, onKeep, name }: { side: DuplicateSide; keep: boolean; onKeep: () => void; name: string }) {
  return (
    <div className={`duplicate-side${keep ? " kept" : ""}`}>
      <label className="check duplicate-keep">
        <input type="radio" name={name} checked={keep} onChange={onKeep} />
        <span>Keep this record</span>
      </label>
      <Link className="duplicate-name" to={`/candidates/${side.candidate_id}`}>{side.name ?? "Unnamed candidate"}</Link>
      <dl>
        <dt>Email</dt><dd>{side.emails.join(", ") || "—"}</dd>
        <dt>Phone</dt><dd>{side.phones.join(", ") || "—"}</dd>
        <dt>Now</dt><dd>{[side.current_title, side.current_company].filter(Boolean).join(" at ") || "—"}{side.city ? ` · ${side.city}` : ""}</dd>
        <dt>History</dt><dd>{plural(side.applications, "application")}{side.live_applications ? `, ${side.live_applications} in process` : ""} · added {formatDate(side.created_at)}</dd>
      </dl>
    </div>
  );
}

function PairCard({ pair, onDone }: { pair: DuplicatePair; onDone: (message: string, gone: string[]) => void }) {
  const [keep, setKeep] = useState(likelyKeeper(pair).candidate_id);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const kept = keep === pair.first.candidate_id ? pair.first : pair.second;
  const folded = kept === pair.first ? pair.second : pair.first;
  const group = `keep-${pair.first.candidate_id}-${pair.second.candidate_id}`;

  async function work(action: () => Promise<unknown>, message: string, gone: string[]) {
    setBusy(true);
    setError(null);
    try {
      await action();
      onDone(message, gone);
    } catch (caught) {
      setError(errorMessage(caught, "That did not work."));
      setBusy(false);
    }
  }

  return (
    <li className="card duplicate-pair">
      <ul className="duplicate-reasons" aria-label="Why they may be one person">
        {pair.reason_labels.map((label) => <li key={label}>{label}</li>)}
      </ul>
      <div className="duplicate-sides">
        <SideCard side={pair.first} keep={keep === pair.first.candidate_id} name={group} onKeep={() => setKeep(pair.first.candidate_id)} />
        <SideCard side={pair.second} keep={keep === pair.second.candidate_id} name={group} onKeep={() => setKeep(pair.second.candidate_id)} />
      </div>
      {pair.blocked && <p className="setup-warning">
        Both records have a live application to the same job. Close one of those applications before merging.
      </p>}
      {error && <p className="error" role="alert">{error}</p>}
      <div className="job-actions">
        <button type="button" disabled={busy || pair.blocked}
          onClick={() => void work(() => api.mergeCandidate(kept.candidate_id, folded.candidate_id),
            `Merged ${folded.name ?? "the duplicate"} into ${kept.name ?? "the record kept"}. Their applications, notes and history are kept.`,
            [folded.candidate_id])}>
          Merge into {kept.name ?? "this record"}
        </button>
        <button type="button" className="secondary" disabled={busy}
          onClick={() => void work(() => candidatesApi.notTheSame(pair.first.candidate_id, pair.second.candidate_id),
            "Marked as two different people. They will not be offered again.", [])}>
          Not the same person
        </button>
      </div>
    </li>
  );
}

export function DuplicatesPage() {
  const [pairs, setPairs] = useState<DuplicatePair[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    let live = true;
    setError(null);
    candidatesApi.duplicates()
      .then((found) => { if (live) setPairs(found); })
      .catch((caught) => { if (live) setError(errorMessage(caught, "Could not look for duplicates.")); });
    return () => { live = false; };
  }, [attempt]);

  return (
    <div className="page duplicates-page">
      <Link className="back-link" to="/candidates"><Icon name="back" size={16}/>All candidates</Link>
      <PageHeading eyebrow="YOUR TALENT POOL" title="Possible duplicates"
        description="Records that share a phone number, a LinkedIn profile, or a name and current employer. Merge them, or say they are different people." />
      {notice && <p className="close-out-done" role="status">{notice}</p>}
      {error && <ErrorState message={error} onRetry={() => setAttempt((n) => n + 1)} />}
      {!pairs && !error && <LoadingState label="Looking for duplicates…" />}
      {pairs && !pairs.length && <EmptyState icon="people" title="No likely duplicates"
        description="Nobody shares a phone number, LinkedIn profile, or name and employer with someone else." />}
      {pairs && pairs.length > 0 && <ol className="duplicate-list">
        {pairs.map((pair) => (
          <PairCard key={`${pair.first.candidate_id}-${pair.second.candidate_id}`} pair={pair}
            onDone={(message, gone) => {
              setNotice(message);
              const first = pair.first.candidate_id;
              const second = pair.second.candidate_id;
              setPairs((rows) => rows?.filter((row) =>
                !(row.first.candidate_id === first && row.second.candidate_id === second)
                && !gone.includes(row.first.candidate_id) && !gone.includes(row.second.candidate_id)) ?? null);
            }} />
        ))}
      </ol>}
    </div>
  );
}

/** On a profile, for administrators: other records that may be this person. */
export function DuplicateNotice({ candidateId }: { candidateId: string }) {
  const [pairs, setPairs] = useState<DuplicatePair[]>([]);
  useEffect(() => {
    let live = true;
    candidatesApi.duplicatesOf(candidateId).then((found) => { if (live) setPairs(found); }).catch(() => { if (live) setPairs([]); });
    return () => { live = false; };
  }, [candidateId]);
  if (!pairs.length) return null;
  return (
    <div className="duplicate-notice" role="note">
      <span>
        May be the same person as{" "}
        {pairs.map((pair, index) => {
          const other = pair.first.candidate_id === candidateId ? pair.second : pair.first;
          return <span key={other.candidate_id}>{index > 0 ? ", " : ""}
            <Link to={`/candidates/${other.candidate_id}`}>{other.name ?? "another record"}</Link>
            {" "}({pair.reason_labels.join(", ").toLowerCase()})</span>;
        })}.
      </span>
      <Link to="/candidates/duplicates">Review duplicates</Link>
    </div>
  );
}
