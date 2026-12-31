/**
 * Interviewer pools in Settings, and each person's weekly interview limit on
 * their Account (migration 0077).
 *
 * A pool is a kind of interview people are trained for. Members shadow a
 * qualified interviewer, then lead while one watches; the pool says how many
 * of each, and someone signs off every step. Moving someone on before they
 * have done that many needs a reason, which is kept with the step.
 */

import { useCallback, useEffect, useState, type FormEvent } from "react";
import { api, errorMessage, type OrgMember } from "../api/client";
import {
  STAGE_LABEL, loadLabel, poolsApi, progressLabel,
  type InterviewerPoolDetail, type InterviewerPoolMember, type InterviewerPoolSummary, type InterviewerStage,
  type InterviewerSuggestion,
} from "../api/pools";
import { ConfirmRemove } from "./ui";
import { formatDate } from "../dates";

const NEXT_LABEL: Record<string, string> = { reverse_shadow: "Move on to leading", qualified: "Mark qualified" };
const day = (iso: string) => formatDate(iso);

function Counts({ id, shadows, reverse, onShadows, onReverse }: {
  id: string; shadows: number; reverse: number; onShadows: (n: number) => void; onReverse: (n: number) => void;
}) {
  return <>
    <label htmlFor={`${id}-shadows`}>Shadowed interviews before leading</label>
    <input id={`${id}-shadows`} type="number" min={0} max={20} value={shadows}
      onChange={(event) => onShadows(Number(event.target.value))} />
    <label htmlFor={`${id}-reverse`}>Interviews led under watch before qualifying</label>
    <input id={`${id}-reverse`} type="number" min={0} max={20} value={reverse}
      onChange={(event) => onReverse(Number(event.target.value))} />
  </>;
}

/** Settings: the organization's interviewer pools. */
export function InterviewerPoolSettings() {
  const [pools, setPools] = useState<InterviewerPoolSummary[] | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [name, setName] = useState("");
  const [shadows, setShadows] = useState(2);
  const [reverse, setReverse] = useState(2);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const load = useCallback(() => poolsApi.list().then(setPools), []);
  useEffect(() => { load().catch((caught) => setError(errorMessage(caught, "Could not load the pools."))); }, [load]);

  async function create(event: FormEvent) {
    event.preventDefault();
    setBusy(true); setError("");
    try {
      const made = await poolsApi.create({ name: name.trim(), shadows_required: shadows, reverse_shadows_required: reverse });
      setName(""); setCreating(false);
      await load();
      setOpen(made.id);
    } catch (caught) {
      setError(errorMessage(caught, "Could not add the pool."));
    } finally {
      setBusy(false);
    }
  }

  if (open) return <PoolDetail poolId={open} onBack={() => { setOpen(null); void load(); }} />;

  return <section className="card notes-card settings-section" aria-label="Interviewer pools">
    <div className="section-head"><h3>Interviewer pools {pools && <span className="count-pill">{pools.length}</span>}</h3>
      {!creating && <button type="button" className="secondary" onClick={() => setCreating(true)}>New pool</button>}</div>
    <p className="section-intro">
      A pool is a kind of interview your team is trained for, such as “System design”. New members shadow a qualified
      interviewer, then lead while one watches, and someone signs off each step. When an interview is scheduled from a
      pool, trainees take their part automatically and the qualified interviewer with the lightest week comes first.
    </p>
    {creating && <form className="pool-form" onSubmit={(event) => void create(event)} aria-label="New pool">
      <label htmlFor="pool-name">Name</label>
      <input id="pool-name" required maxLength={80} value={name} placeholder="System design" onChange={(event) => setName(event.target.value)} />
      <Counts id="new-pool" shadows={shadows} reverse={reverse} onShadows={setShadows} onReverse={setReverse} />
      <div className="job-actions">
        <button type="submit" disabled={busy || !name.trim()}>{busy ? "Adding…" : "Add pool"}</button>
        <button type="button" className="link" onClick={() => setCreating(false)}>Cancel</button>
      </div>
    </form>}
    {error && <p role="alert" className="error">{error}</p>}
    {pools === null ? !error && <p className="muted">Loading…</p> : pools.length ? <ul className="settings-list">
      {pools.map((pool) => <li key={pool.id} className={pool.is_active ? "" : "inactive"}>
        <span><strong>{pool.name}</strong> <span className="muted">
          {pool.qualified} qualified · {pool.in_training} in training{pool.is_active ? "" : " · switched off"}</span></span>
        <span className="row-actions"><button type="button" className="link" onClick={() => setOpen(pool.id)}>Open</button></span>
      </li>)}
    </ul> : <p className="muted">No pools yet. Add one for each kind of interview you train people to run.</p>}
  </section>;
}

function PoolDetail({ poolId, onBack }: { poolId: string; onBack: () => void }) {
  const [pool, setPool] = useState<InterviewerPoolDetail | null>(null);
  const [week, setWeek] = useState<Record<string, InterviewerSuggestion>>({});
  const [members, setMembers] = useState<OrgMember[]>([]);
  const [adding, setAdding] = useState({ user: "", stage: "shadow" as InterviewerStage });
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState({ name: "", shadows: 2, reverse: 2 });
  const [signing, setSigning] = useState<string | null>(null);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const refreshWeek = useCallback(() => poolsApi.suggestions(poolId)
    .then((found) => setWeek(Object.fromEntries(found.people.map((person) => [person.user_id, person]))))
    .catch(() => setWeek({})), [poolId]);

  useEffect(() => {
    poolsApi.get(poolId).then(setPool).catch((caught) => setError(errorMessage(caught, "Could not load the pool.")));
    void refreshWeek();
    api.members().then(setMembers).catch(() => setMembers([]));
  }, [poolId, refreshWeek]);

  async function run(work: () => Promise<InterviewerPoolDetail | void>, failure: string): Promise<boolean> {
    setBusy(true); setError("");
    try {
      const updated = await work();
      if (updated) setPool(updated);
      void refreshWeek();
      return true;
    } catch (caught) {
      setError(errorMessage(caught, failure));
      return false;
    } finally {
      setBusy(false);
    }
  }

  if (!pool) return <section className="card notes-card settings-section"><button type="button" className="link" onClick={onBack}>All pools</button>
    {error ? <p role="alert" className="error">{error}</p> : <p className="muted">Loading…</p>}</section>;

  const outside = members.filter((person) => !pool.members.some((member) => member.user_id === person.user_id));

  function signOff(member: InterviewerPoolMember) {
    const reason = note.trim() || null;
    void run(() => poolsApi.advance(pool!.id, member.user_id, reason), "Could not sign that off.")
      .then((ok) => { if (ok) { setSigning(null); setNote(""); } });
  }

  return <section className="card notes-card settings-section interviewer-pool" aria-label={`Pool: ${pool.name}`}>
    <button type="button" className="link back-link" onClick={onBack}>All pools</button>
    {editing ? <form className="pool-form" aria-label="Edit pool" onSubmit={(event) => {
      event.preventDefault();
      void run(() => poolsApi.change(pool.id, { name: draft.name.trim(), shadows_required: draft.shadows, reverse_shadows_required: draft.reverse }),
        "Could not save the pool.").then((ok) => { if (ok) setEditing(false); });
    }}>
      <label htmlFor="pool-rename">Name</label>
      <input id="pool-rename" required maxLength={80} value={draft.name} onChange={(event) => setDraft({ ...draft, name: event.target.value })} />
      <Counts id="edit-pool" shadows={draft.shadows} reverse={draft.reverse}
        onShadows={(n) => setDraft({ ...draft, shadows: n })} onReverse={(n) => setDraft({ ...draft, reverse: n })} />
      <div className="job-actions"><button type="submit" disabled={busy || !draft.name.trim()}>Save</button>
        <button type="button" className="link" onClick={() => setEditing(false)}>Cancel</button></div>
    </form> : <div className="section-head">
      <div><h3>{pool.name} {!pool.is_active && <span className="muted pool-off">· switched off</span>}</h3>
        <p className="muted">Shadow {pool.shadows_required} interview{pool.shadows_required === 1 ? "" : "s"}, then lead {pool.reverse_shadows_required} under watch, before qualifying.</p></div>
      <span className="row-actions">
        <button type="button" className="link" onClick={() => { setEditing(true); setDraft({ name: pool.name, shadows: pool.shadows_required, reverse: pool.reverse_shadows_required }); }}>Edit</button>
        <button type="button" className="link" disabled={busy} onClick={() => void run(() => poolsApi.change(pool.id, { is_active: !pool.is_active }), "Could not change the pool.")}>
          {pool.is_active ? "Switch off" : "Switch on"}</button>
        <ConfirmRemove what={`the pool ${pool.name}`} busy={busy}
          onConfirm={() => void run(async () => { await poolsApi.remove(pool.id); onBack(); }, "Could not delete the pool.")} />
      </span>
    </div>}
    {error && <p role="alert" className="error">{error}</p>}

    {pool.members.length ? <div className="table-scroll"><table className="settings-table pool-members" aria-label="Pool members">
      <thead><tr><th scope="col">Person</th><th scope="col">Stage</th><th scope="col">Progress</th><th scope="col">This week</th><th scope="col"><span className="sr-only">Actions</span></th></tr></thead>
      <tbody>{pool.members.map((member) => {
        const load = week[member.user_id];
        return <tr key={member.user_id}>
          <td><strong>{member.full_name ?? member.email}</strong><br /><span className="muted">since {day(member.stage_since)}</span></td>
          <td><span className={`stage-chip stage-${member.stage}`}>{STAGE_LABEL[member.stage]}</span></td>
          <td>{progressLabel(member, pool)}{member.ready && <span className="ready-chip">Ready to sign off</span>}
            {member.steps.length > 1 && <details className="pool-steps"><summary>History</summary><ul>
              {member.steps.map((step, index) => <li key={index}>
                {step.from_stage ? `${STAGE_LABEL[step.from_stage]} → ` : "Joined as "}{STAGE_LABEL[step.to_stage]}
                {" · "}{day(step.decided_at)}{step.decided_by_name ? ` · ${step.decided_by_name}` : ""}
                {step.early && " · early"}{step.note && <span className="muted"> · “{step.note}”</span>}
              </li>)}</ul></details>}</td>
          <td className={load?.at_limit ? "at-limit" : ""}>{load ? loadLabel(load) : "—"}</td>
          <td><span className="row-actions">
            {member.next_stage && signing !== member.user_id && <button type="button" className="link" disabled={busy}
              onClick={() => { setSigning(member.user_id); setNote(""); }}>{NEXT_LABEL[member.next_stage]}</button>}
            <ConfirmRemove what={`${member.full_name ?? member.email} from this pool`} busy={busy}
              onConfirm={() => void run(() => poolsApi.removeMember(pool.id, member.user_id), "Could not remove them.")} />
          </span>
            {signing === member.user_id && <div className="sign-off">
              <label htmlFor={`note-${member.user_id}`}>{member.ready ? "Note (optional)" : "They have not done enough yet. Why move them on now?"}</label>
              <input id={`note-${member.user_id}`} maxLength={1000} value={note} onChange={(event) => setNote(event.target.value)} />
              <span className="row-actions"><button type="button" disabled={busy || (!member.ready && !note.trim())} onClick={() => signOff(member)}>Sign off</button>
                <button type="button" className="link" onClick={() => setSigning(null)}>Cancel</button></span>
            </div>}
          </td>
        </tr>;
      })}</tbody>
    </table></div> : <p className="muted">Nobody is in this pool yet.</p>}

    <form className="settings-inline-add" aria-label="Add someone to the pool" onSubmit={(event) => {
      event.preventDefault();
      if (adding.user) void run(() => poolsApi.addMember(pool.id, adding.user, adding.stage), "Could not add them.")
        .then((ok) => { if (ok) setAdding({ user: "", stage: "shadow" }); });
    }}>
      <select aria-label="Person to add" value={adding.user} onChange={(event) => setAdding({ ...adding, user: event.target.value })}>
        <option value="">Add someone…</option>
        {outside.map((person) => <option key={person.user_id} value={person.user_id}>{person.full_name ?? person.email}</option>)}
      </select>
      <select aria-label="Starting stage" value={adding.stage} onChange={(event) => setAdding({ ...adding, stage: event.target.value as InterviewerStage })}>
        {(["shadow", "reverse_shadow", "qualified"] as const).map((stage) => <option key={stage} value={stage}>{STAGE_LABEL[stage]}</option>)}
      </select>
      <button type="submit" className="secondary" disabled={busy || !adding.user}>Add to pool</button>
    </form>
  </section>;
}

/** Account: the most interviews someone will take in a week. */
export function InterviewLimitSettings() {
  const [limit, setLimit] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");

  useEffect(() => {
    poolsApi.myLimit().then((saved) => setLimit(saved.weekly_limit ? String(saved.weekly_limit) : ""))
      .catch(() => setError("Could not load your weekly limit."));
  }, []);

  async function save(event: FormEvent) {
    event.preventDefault();
    setBusy(true); setError(""); setMessage("");
    try {
      const saved = await poolsApi.setMyLimit(limit ? Number(limit) : null);
      setMessage(saved.weekly_limit
        ? `Saved. Scheduling will warn before giving you more than ${saved.weekly_limit} in a week.`
        : "Saved. You have no weekly limit.");
    } catch (caught) {
      setError(errorMessage(caught, "Could not save your limit."));
    } finally {
      setBusy(false);
    }
  }

  return <form className="form-card apply interview-limit" onSubmit={(event) => void save(event)} aria-label="Weekly interview limit">
    <h2>Interviews in a week</h2>
    <p className="muted">The most interviews you want in one week. People scheduling see how close you are, and are warned before going over. Leave it empty for no limit.</p>
    {limit === null && !error ? <p className="muted">Loading…</p> : <>
      <label htmlFor="interview-limit">Most interviews in a week</label>
      <input id="interview-limit" type="number" min={1} max={50} value={limit ?? ""} placeholder="No limit"
        onChange={(event) => { setLimit(event.target.value); setMessage(""); }} />
      {error && <p className="error" role="alert">{error}</p>}
      {message && <p role="status">{message}</p>}
      <button type="submit" disabled={busy || limit === null}>{busy ? "Saving…" : "Save limit"}</button>
    </>}
  </form>;
}
