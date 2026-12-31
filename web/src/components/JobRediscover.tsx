/**
 * People already known who may fit this job (migration 0093 round): past
 * applicants, people who came close elsewhere, and talent-pool members, ranked
 * by a rule shown on the page rather than by a model. Adding someone makes
 * them a prospect in the job's first stage; ticking several opens the same
 * actions as the Candidates list.
 */

import { useEffect, useState } from "react";
import { Link } from "react-router";
import { candidatesApi, type Rediscovered, type Rediscovery } from "../api/candidates";
import { errorMessage, request } from "../api/client";
import { BulkBar } from "./CandidateBulk";
import { EmptyState, ErrorState, LoadingState } from "./ui";

export function JobRediscover({ jobId, onAdded }: { jobId: string; onAdded: () => void }) {
  const [found, setFound] = useState<Rediscovery | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [ticked, setTicked] = useState<Map<string, string>>(new Map());
  const [added, setAdded] = useState<Set<string>>(new Set());
  const [rowError, setRowError] = useState<{ id: string; text: string } | null>(null);
  useEffect(() => {
    let live = true;
    setError(null);
    candidatesApi.rediscover(jobId)
      .then((result) => { if (live) setFound(result); })
      .catch((caught) => { if (live) setError(errorMessage(caught, "Could not look for people.")); });
    return () => { live = false; };
  }, [jobId, attempt]);

  if (error) return <ErrorState message={error} onRetry={() => setAttempt((n) => n + 1)} />;
  if (!found) return <LoadingState label="Looking through the people you already know…" />;

  const { looked_for: wanted, people } = found;
  const tick = (person: Rediscovered, on: boolean) => setTicked((current) => {
    const next = new Map(current);
    if (on) next.set(person.candidate_id, person.name ?? "Unnamed candidate");
    else next.delete(person.candidate_id);
    return next;
  });

  async function add(person: Rediscovered) {
    setRowError(null);
    try {
      await request(`/candidates/${person.candidate_id}/applications`, {
        method: "POST", body: JSON.stringify({ job_id: jobId, is_prospect: true }),
      });
      setAdded((current) => new Set(current).add(person.candidate_id));
      onAdded();
    } catch (caught) {
      setRowError({ id: person.candidate_id, text: errorMessage(caught, "Could not add them.") });
    }
  }

  return (
    <div className="rediscover">
      <section className="card rediscover-rule">
        <h2>People you already know</h2>
        <p className="muted">
          Past applicants, people who came close for other jobs, and talent-pool members who may fit {found.job_title}.
          Nobody already in this job is listed, and nothing leaves your server.
        </p>
        <dl className="rediscover-wanted">
          <dt>Skills the job names</dt><dd>{wanted.skills.join(", ") || "none found in its title, description or requirements"}</dd>
          <dt>Title words</dt><dd>{wanted.title_words.join(", ") || "none"}</dd>
          {wanted.places.length > 0 && <><dt>Places</dt><dd>{wanted.places.join(", ")}</dd></>}
        </dl>
        {!wanted.skills.length && <p className="setup-warning">
          This job's description and requirements name no skills anyone here has, so only job titles are matched.{" "}
          <Link to={`/jobs/${jobId}/settings`}>Add the skills it needs</Link> to find more people.
        </p>}
        <details className="format-hint">
          <summary>How the score works</summary>
          <p className="muted">
            3 points for each skill the job names (up to 15), 4 for each title word in their current or an earlier job
            title (up to 12; a generic word such as "engineer" or "manager" adds 1, and only alongside something more telling), 3 for living in one of the job's places, 5 for reaching an offer or 3 for reaching interviews
            for another job, 2 for being in a talent pool, 1 for agreeing to be kept on file, and 3 off after two years
            without activity. Someone needs a skill or a telling title word in common to be listed.
          </p>
        </details>
      </section>

      {ticked.size > 0 && <BulkBar picked={[...ticked].map(([id, name]) => ({ id, name }))} onClear={() => setTicked(new Map())} />}

      {!people.length ? (
        <EmptyState icon="people" title="Nobody yet"
          description={wanted.skills.length || wanted.title_words.length
            ? "Nobody you can see shares a skill or a job title with this role."
            : "Name skills in the job's requirements so there is something to match on."} />
      ) : (
        <ol className="rediscover-list">
          {people.map((person) => (
            <li key={person.candidate_id} className="card rediscover-person">
              <input type="checkbox" className="result-tick" aria-label={`Tick ${person.name ?? "this candidate"}`}
                checked={ticked.has(person.candidate_id)} onChange={(event) => tick(person, event.target.checked)} />
              <div className="rediscover-main">
                <div className="rediscover-head">
                  <Link to={`/candidates/${person.candidate_id}`}>{person.name ?? "Unnamed candidate"}</Link>
                  <span className="rediscover-score" title="Points by the rule above">{person.score} points</span>
                </div>
                <p className="muted">{[person.headline, person.city].filter(Boolean).join(" · ") || "No current role recorded"}</p>
                <ul className="rediscover-reasons">{person.reasons.map((reason) => <li key={reason}>{reason}</li>)}</ul>
                <p className="rediscover-flags">
                  {person.kept_on_file ? <span className="tag-chip tag-green">Agreed to be kept on file</span>
                    : <span className="tag-chip tag-grey" title="Contact them about this role only if you have another lawful basis">Not asked to be kept on file</span>}
                  {person.in_process_for && <span className="tag-chip tag-amber">In process for {person.in_process_for}</span>}
                  {person.hired_as && <span className="tag-chip tag-blue">Hired as {person.hired_as}</span>}
                </p>
                {rowError?.id === person.candidate_id && <p className="error" role="alert">{rowError.text}</p>}
              </div>
              <div className="rediscover-actions">
                {added.has(person.candidate_id)
                  ? <span className="muted" role="status">Added as a prospect</span>
                  : <button type="button" className="secondary" onClick={() => void add(person)}>Add to this job</button>}
              </div>
            </li>
          ))}
        </ol>
      )}
    </div>
  );
}
