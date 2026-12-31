/**
 * Talent pools: groups of people to come back to for future roles.
 *
 * Only people who agreed to be kept on file can be added (the database holds
 * that line), so "Add people" offers exactly those, and anyone refused is named
 * with the reason. Withdrawing consent takes a person out of every pool.
 */

import { useEffect, useState, type FormEvent } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { errorMessage, request } from "../api/client";
import type { components } from "../api/schema";
import { Avatar, EmptyState, ErrorState, Icon, LoadingState, PageHeading, Skeleton } from "../components/ui";
import { formatDate } from "../dates";
import { api, type JobSummary } from "../api/client";
import { outreachApi, type OutreachSequenceRow } from "../api/outreach";
import { BulkEmailForm } from "../components/BulkEmail";

export type PoolSummary = components["schemas"]["PoolSummary"];
type PoolDetail = components["schemas"]["PoolDetail"];
type PoolCandidate = components["schemas"]["PoolCandidate"];
type PoolAdded = components["schemas"]["PoolAdded"];
export type CandidatePools = components["schemas"]["CandidatePools"];

export const poolsApi = {
  list: () => request<PoolSummary[]>("/talent-pools"),
  create: (name: string, description: string) =>
    request<PoolSummary>("/talent-pools", { method: "POST", body: JSON.stringify({ name, description: description || null }) }),
  update: (id: string, name: string, description: string) =>
    request<PoolSummary>(`/talent-pools/${id}`, { method: "PUT", body: JSON.stringify({ name, description: description || null }) }),
  remove: (id: string) => request(`/talent-pools/${id}`, { method: "DELETE" }),
  read: (id: string) => request<PoolDetail>(`/talent-pools/${id}`),
  candidates: (id: string, q: string) => request<PoolCandidate[]>(`/talent-pools/${id}/candidates?q=${encodeURIComponent(q)}`),
  add: (id: string, candidateIds: string[], note: string) =>
    request<PoolAdded>(`/talent-pools/${id}/members`, { method: "POST", body: JSON.stringify({ candidate_ids: candidateIds, note: note || null }) }),
  removeMember: (id: string, candidateId: string) => request(`/talent-pools/${id}/members/${candidateId}`, { method: "DELETE" }),
  forCandidate: (candidateId: string) => request<CandidatePools>(`/candidates/${candidateId}/talent-pools`),
};

export function TalentPoolsPage() {
  const { poolId } = useParams();
  return poolId ? <PoolPage key={poolId} poolId={poolId} /> : <PoolList />;
}

function PoolList() {
  const navigate = useNavigate();
  const [pools, setPools] = useState<PoolSummary[] | null>(null);
  const [error, setError] = useState("");
  const [creating, setCreating] = useState(false);
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    poolsApi.list().then(setPools).catch((caught) => setError(errorMessage(caught, "Could not load talent pools.")));
  }, []);

  async function create(event: FormEvent) {
    event.preventDefault();
    setBusy(true); setError("");
    try {
      const pool = await poolsApi.create(name.trim(), description.trim());
      navigate(`/talent-pools/${pool.id}`);
    } catch (caught) {
      setError(errorMessage(caught, "Could not create the pool."));
      setBusy(false);
    }
  }

  return (
    <div className="page talent-pools">
      <PageHeading eyebrow="Talent" title="Talent pools"
        description="People worth coming back to. Only those who agreed to be kept on file can be added."
        actions={!creating && <button type="button" onClick={() => setCreating(true)}><Icon name="plus" size={16} />Create a pool</button>} />
      {error && <ErrorState message={error} />}
      {creating && (
        <form className="card pool-form" onSubmit={create} aria-label="New talent pool">
          <label htmlFor="pool-name">Name</label>
          <input id="pool-name" required maxLength={120} value={name} onChange={(e) => setName(e.target.value)} placeholder="Future engineering leads" />
          <label htmlFor="pool-description">What it’s for (optional)</label>
          <input id="pool-description" maxLength={1000} value={description} onChange={(e) => setDescription(e.target.value)} />
          <div className="note-form-actions">
            <button type="submit" disabled={busy || !name.trim()}>{busy ? "Creating…" : "Create pool"}</button>
            <button type="button" className="secondary" onClick={() => setCreating(false)}>Cancel</button>
          </div>
        </form>
      )}
      {!pools && !error && <Skeleton label="Loading talent pools…" shape="cards" count={4} />}
      {pools && !pools.length && !creating && (
        <EmptyState icon="people" title="No talent pools yet" description="Group the people you’d like to hear from again, such as strong runners-up or future leaders.">
          <button type="button" onClick={() => setCreating(true)}>Create your first pool</button>
        </EmptyState>
      )}
      {pools && !!pools.length && (
        <div className="settings-tiles pool-tiles">
          {pools.map((pool) => (
            <Link key={pool.id} to={`/talent-pools/${pool.id}`} className="settings-tile">
              <span className="settings-tile-icon"><Icon name="people" size={16} /></span>
              <span className="settings-tile-copy">
                <strong>{pool.name}</strong>
                <span>{pool.members} {pool.members === 1 ? "person" : "people"}{pool.description ? ` · ${pool.description}` : ""}</span>
              </span>
              <Icon name="chevron" size={16} />
            </Link>
          ))}
        </div>
      )}
    </div>
  );
}

function PoolPage({ poolId }: { poolId: string }) {
  const navigate = useNavigate();
  const [pool, setPool] = useState<PoolDetail | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [adding, setAdding] = useState(false);
  const [reaching, setReaching] = useState(false);
  const [emailing, setEmailing] = useState(false);
  const [editing, setEditing] = useState(false);
  const [busy, setBusy] = useState(false);
  const reload = () => poolsApi.read(poolId).then(setPool).catch((caught) => setError(errorMessage(caught, "Could not load this pool.")));

  useEffect(() => { void reload(); }, [poolId]); // eslint-disable-line react-hooks/exhaustive-deps

  async function act(work: () => Promise<unknown>, done: string) {
    setBusy(true); setError(""); setNotice("");
    try { await work(); setNotice(done); await reload(); }
    catch (caught) { setError(errorMessage(caught, "That did not work.")); }
    finally { setBusy(false); }
  }

  if (error && !pool) return <div className="page"><ErrorState message={error} /></div>;
  if (!pool) return <LoadingState label="Loading pool…" />;

  return (
    <div className="page talent-pools">
      <Link className="back-link" to="/talent-pools"><Icon name="back" size={16} />All talent pools</Link>
      {editing
        ? <PoolEditor pool={pool} busy={busy} onCancel={() => setEditing(false)}
            onSave={(name, description) => void act(async () => { await poolsApi.update(pool.id, name, description); setEditing(false); }, "Saved.")} />
        : <PageHeading eyebrow="Talent pool" title={pool.name} description={pool.description ?? `${pool.members.length} ${pool.members.length === 1 ? "person" : "people"}`}
            actions={<>
              <button type="button" onClick={() => setAdding((value) => !value)}><Icon name="plus" size={16} />Add people</button>
              {!!pool.members.length && <button type="button" className="secondary" onClick={() => setReaching((value) => !value)}><Icon name="mail" size={16} />Start outreach</button>}
              {!!pool.members.length && <button type="button" className="secondary" onClick={() => setEmailing((value) => !value)}>Email everyone</button>}
              <button type="button" className="secondary" onClick={() => setEditing(true)}>Rename</button>
              <button type="button" className="link" disabled={busy} onClick={() => void poolsApi.remove(pool.id).then(() => navigate("/talent-pools")).catch((caught) => setError(errorMessage(caught, "Could not delete the pool.")))}>Delete pool</button>
            </>} />}
      {notice && <p className="calendar-notice" role="status">{notice}</p>}
      {error && <p className="error" role="alert">{error}</p>}
      {reaching && <PoolOutreach people={pool.members.map((member) => ({ id: member.candidate_id, name: member.name }))}
        onDone={(message) => { setReaching(false); setNotice(message); }} onCancel={() => setReaching(false)} />}
      {emailing && <BulkEmailForm candidateIds={pool.members.map((member) => member.candidate_id)}
        onCancel={() => setEmailing(false)}
        onDone={(result) => { setEmailing(false); setNotice(`${result.said}${result.skipped.length ? ` Not emailed: ${result.skipped.map((row) => `${row.name} (${row.reason})`).join("; ")}.` : ""}`); }} />}
      {adding && <AddPeople poolId={pool.id} onDone={(message) => { setAdding(false); setNotice(message); void reload(); }} onCancel={() => setAdding(false)} />}

      {!pool.members.length
        ? <EmptyState icon="people" title="Nobody in this pool yet" description="Add people who agreed to be kept on file for other roles." />
        : (
          <section className="panel">
            <div className="table-scroll">
              <table className="pool-table" data-candidate-list={pool.name}>
                <thead><tr><th>Person</th><th>Now</th><th>Skills</th><th>In process</th><th>Added</th><th><span className="sr-only">Remove</span></th></tr></thead>
                <tbody>{pool.members.map((member) => (
                  <tr key={member.candidate_id}>
                    <td><Link className="person-link" to={`/candidates/${member.candidate_id}`}><Avatar name={member.name} /><span><strong>{member.name}</strong>{member.note && <small>“{member.note}”</small>}</span></Link></td>
                    <td>{member.headline ?? "—"}{member.city && <small>{member.city}</small>}</td>
                    <td>{member.skills.slice(0, 4).join(", ") || "—"}{member.skills.length > 4 ? ` +${member.skills.length - 4}` : ""}</td>
                    <td>{member.active_applications ? `${member.active_applications} application${member.active_applications === 1 ? "" : "s"}` : "Not now"}</td>
                    <td>{formatDate(member.added_at)}{member.added_by && <small>by {member.added_by}</small>}</td>
                    <td><button type="button" className="link" disabled={busy} aria-label={`Remove ${member.name}`}
                      onClick={() => void act(() => poolsApi.removeMember(pool.id, member.candidate_id), `${member.name} removed from the pool.`)}>Remove</button></td>
                  </tr>
                ))}</tbody>
              </table>
            </div>
          </section>
        )}
    </div>
  );
}

function PoolEditor({ pool, busy, onSave, onCancel }: { pool: PoolDetail; busy: boolean; onSave: (name: string, description: string) => void; onCancel: () => void }) {
  const [name, setName] = useState(pool.name);
  const [description, setDescription] = useState(pool.description ?? "");
  return (
    <form className="card pool-form" aria-label="Rename pool" onSubmit={(event) => { event.preventDefault(); onSave(name.trim(), description.trim()); }}>
      <label htmlFor="pool-rename">Name</label>
      <input id="pool-rename" required maxLength={120} value={name} onChange={(e) => setName(e.target.value)} />
      <label htmlFor="pool-redescribe">What it’s for (optional)</label>
      <input id="pool-redescribe" maxLength={1000} value={description} onChange={(e) => setDescription(e.target.value)} />
      <div className="note-form-actions">
        <button type="submit" disabled={busy || !name.trim()}>Save</button>
        <button type="button" className="secondary" onClick={onCancel}>Cancel</button>
      </div>
    </form>
  );
}

function AddPeople({ poolId, onDone, onCancel }: { poolId: string; onDone: (message: string) => void; onCancel: () => void }) {
  const [q, setQ] = useState("");
  const [people, setPeople] = useState<PoolCandidate[] | null>(null);
  const [chosen, setChosen] = useState<Set<string>>(new Set());
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    let live = true;
    const timer = setTimeout(() => {
      poolsApi.candidates(poolId, q).then((rows) => { if (live) setPeople(rows); })
        .catch((caught) => { if (live) setError(errorMessage(caught, "Could not search.")); });
    }, 200);
    return () => { live = false; clearTimeout(timer); };
  }, [poolId, q]);

  async function add() {
    setBusy(true); setError("");
    try {
      const result = await poolsApi.add(poolId, [...chosen], note.trim());
      const parts = [`Added ${result.added} ${result.added === 1 ? "person" : "people"}.`];
      if (result.already) parts.push(`${result.already} ${result.already === 1 ? "was" : "were"} already in the pool.`);
      if (result.refused.length) parts.push(`${result.refused.length} could not be added: ${result.refused[0]!.reason}`);
      onDone(parts.join(" "));
    } catch (caught) {
      setError(errorMessage(caught, "Could not add those people."));
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="card add-people" aria-label="Add people to the pool">
      <h2>Add people</h2>
      <p className="muted">Only people who agreed to be kept on file for other roles are listed. You can record that agreement on a candidate’s Privacy and consent.</p>
      <label className="sr-only" htmlFor="pool-search">Search people</label>
      <input id="pool-search" type="search" placeholder="Search by name or role" value={q} onChange={(e) => setQ(e.target.value)} />
      {error && <p className="error" role="alert">{error}</p>}
      {!people && !error && <p className="muted">Loading…</p>}
      {people && !people.length && <p className="muted">{q ? "Nobody who agreed matches that." : "Nobody has agreed to be kept on file yet."}</p>}
      {people && !!people.length && (
        <ul className="question-picker">
          {people.map((person) => (
            <li key={person.candidate_id}>
              <label className="check">
                <input type="checkbox" disabled={person.in_pool} checked={person.in_pool || chosen.has(person.candidate_id)}
                  onChange={() => setChosen((current) => { const next = new Set(current); if (next.has(person.candidate_id)) next.delete(person.candidate_id); else next.add(person.candidate_id); return next; })} />
                <span><strong>{person.name}</strong>{person.headline && <span className="muted"> · {person.headline}</span>}{person.in_pool && <span className="muted"> · already in this pool</span>}</span>
              </label>
            </li>
          ))}
        </ul>
      )}
      <label htmlFor="pool-note">Why they’re here (optional)</label>
      <input id="pool-note" maxLength={500} value={note} onChange={(e) => setNote(e.target.value)} placeholder="Great final interview; wants a senior role next year" />
      <div className="note-form-actions">
        <button type="button" disabled={busy || !chosen.size} onClick={() => void add()}>{busy ? "Adding…" : chosen.size ? `Add ${chosen.size} ${chosen.size === 1 ? "person" : "people"}` : "Add people"}</button>
        <button type="button" className="secondary" onClick={onCancel}>Cancel</button>
      </div>
    </section>
  );
}

/** On a candidate's profile: which pools they are in, and a way to add them. */
export function CandidatePoolsCard({ candidateId }: { candidateId: string }) {
  const [data, setData] = useState<CandidatePools | null>(null);
  const [pools, setPools] = useState<PoolSummary[]>([]);
  const [choice, setChoice] = useState("");
  const [message, setMessage] = useState("");
  const [hidden, setHidden] = useState(false);
  const reload = () => poolsApi.forCandidate(candidateId).then(setData).catch(() => setHidden(true));

  useEffect(() => {
    void reload();
    poolsApi.list().then(setPools).catch(() => setPools([]));
  }, [candidateId]); // eslint-disable-line react-hooks/exhaustive-deps

  // If the pools cannot be read after all, the card simply is not shown.
  if (hidden || !data) return null;
  const available = pools.filter((pool) => !data.pools.some((mine) => mine.id === pool.id));
  return (
    <section className="card side-card" aria-label="Talent pools">
      <h2>Talent pools</h2>
      {data.pools.length
        ? <ul className="side-list">{data.pools.map((pool) => <li key={pool.id}><Link to={`/talent-pools/${pool.id}`}>{pool.name}</Link></li>)}</ul>
        : <p className="muted">Not in any pool.</p>}
      {!data.consented
        ? <p className="hint">Hasn’t agreed to be kept on file for other roles, so can’t be added to a pool.</p>
        : available.length > 0 && (
          <form className="pool-add" onSubmit={(event) => {
            event.preventDefault();
            if (!choice) return;
            void poolsApi.add(choice, [candidateId], "").then((result) => {
              setMessage(result.added ? "Added." : result.refused[0]?.reason ?? "Already in that pool.");
              setChoice(""); void reload();
            }).catch((caught) => setMessage(errorMessage(caught, "Could not add them.")));
          }}>
            <label className="sr-only" htmlFor="pool-choice">Add to a pool</label>
            <select id="pool-choice" value={choice} onChange={(e) => { setChoice(e.target.value); setMessage(""); }}>
              <option value="">Add to a pool…</option>
              {available.map((pool) => <option key={pool.id} value={pool.id}>{pool.name}</option>)}
            </select>
            <button type="submit" className="secondary" disabled={!choice}>Add</button>
          </form>
        )}
      {message && <p className="hint" role="status">{message}</p>}
    </section>
  );
}

/**
 * Everyone in a pool on one outreach sequence. Each person is started as from
 * their profile, so the same rules hold: someone already in a sequence, or who
 * has asked not to be contacted, is left alone and counted.
 */
function PoolOutreach({ people, onDone, onCancel }: {
  people: { id: string; name: string }[]; onDone: (message: string) => void; onCancel: () => void;
}) {
  const [sequences, setSequences] = useState<OutreachSequenceRow[] | null>(null);
  const [jobs, setJobs] = useState<JobSummary[]>([]);
  const [sequenceId, setSequenceId] = useState("");
  const [jobId, setJobId] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    outreachApi.sequences().then((rows) => setSequences(rows.filter((row) => row.is_active))).catch(() => setSequences([]));
    api.jobs().then((rows) => setJobs(rows.filter((job) => job.status === "open"))).catch(() => setJobs([]));
  }, []);
  const sequence = sequences?.find((row) => row.id === sequenceId);

  async function start(event: FormEvent) {
    event.preventDefault();
    if (!sequence) return;
    setBusy(true); setError("");
    let started = 0;
    const skipped: string[] = [];
    for (const person of people) {
      try { await outreachApi.start(person.id, sequence.id, jobId || null); started += 1; }
      catch (caught) { skipped.push(`${person.name}: ${errorMessage(caught, "could not be started")}`); }
    }
    setBusy(false);
    const message = `Started ${started} ${started === 1 ? "person" : "people"} on ${sequence.name}.`;
    if (skipped.length) setError(`${message} Not started: ${skipped.join(" ")}`);
    else onDone(message);
  }

  if (sequences && !sequences.length) return <section className="panel pool-outreach"><p>No sequences yet. <Link to="/outreach">Write one on the Outreach page</Link>, then start this pool on it.</p>
    <button type="button" className="link" onClick={onCancel}>Close</button></section>;
  return (
    <form className="panel pool-outreach" onSubmit={start} aria-label="Start outreach for this pool">
      <h2>Start everyone on a sequence</h2>
      <p className="muted">Emails go from you. Anyone already in a sequence, or who asked not to be contacted, is skipped and listed.</p>
      <label>Sequence<select required value={sequenceId} onChange={(event) => setSequenceId(event.target.value)}>
        <option value="">Choose a sequence…</option>
        {sequences?.map((row) => <option key={row.id} value={row.id}>{row.name}</option>)}
      </select></label>
      {sequence?.names_job && <label>About the role<select required value={jobId} onChange={(event) => setJobId(event.target.value)}>
        <option value="">Choose an open job…</option>
        {jobs.map((job) => <option key={job.job_id} value={job.job_id}>{job.title}</option>)}
      </select></label>}
      {error && <p className="error" role="alert">{error}</p>}
      <div className="job-actions">
        <button type="submit" disabled={busy || !sequence}>{busy ? "Starting…" : `Start ${people.length} ${people.length === 1 ? "person" : "people"}`}</button>
        <button type="button" className="link" onClick={onCancel}>Cancel</button>
      </div>
    </form>
  );
}
