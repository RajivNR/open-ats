/**
 * New starters (migration 0095): everyone whose offer was accepted, soonest
 * first, with their start checklist. The team's items are worked here; the
 * new hire's own appear in their portal and tick themselves off from there.
 */

import { useEffect, useRef, useState } from "react";
import { Link } from "react-router";
import { api, errorMessage, type OrgMember } from "../api/client";
import { exportStarters, offersApi, type Starter } from "../api/offers";
import { useAuth } from "../auth";
import { formatDate } from "../dates";
import { ConfirmRemove, EmptyState, ErrorState, Icon, PageHeading, Skeleton } from "../components/ui";

const day = (date: string | null) => (date ? formatDate(`${date}T00:00:00`) : "not set");

/** "in 5 days", "tomorrow", "today", "3 days ago". */
export function startsIn(date: string | null, today = new Date()): string {
  if (!date) return "no start date yet";
  const [y, m, d] = date.split("-").map(Number);
  const days = Math.round((Date.UTC(y!, m! - 1, d!) - Date.UTC(today.getFullYear(), today.getMonth(), today.getDate())) / 86_400_000);
  if (days === 0) return "starts today";
  if (days === 1) return "starts tomorrow";
  if (days > 1) return `starts in ${days} days`;
  return `started ${-days} day${days === -1 ? "" : "s"} ago`;
}

export function OnboardingPage() {
  const { identity } = useAuth();
  const [starters, setStarters] = useState<Starter[] | null>(null);
  const [members, setMembers] = useState<OrgMember[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [past, setPast] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const canExport = !!identity && ["owner", "admin", "recruiter"].includes(identity.role);
  useEffect(() => {
    let live = true;
    setError(null);
    offersApi.starters(past)
      .then((rows) => { if (live) setStarters(rows); })
      .catch((caught) => { if (live) setError(errorMessage(caught, "Could not load new starters.")); });
    api.members().then(setMembers).catch(() => setMembers([]));
    return () => { live = false; };
  }, [past, attempt]);
  // Arriving from a profile's "Open the checklist": bring that person into view.
  useEffect(() => {
    if (!starters || !window.location.hash) return;
    document.getElementById(window.location.hash.slice(1))?.scrollIntoView?.({ block: "start" });
  }, [starters]);

  const replace = (next: Starter) => setStarters((rows) => rows?.map((row) => (row.id === next.id ? next : row)) ?? null);
  return (
    <div className="page onboarding-page">
      <PageHeading eyebrow="BUILD YOUR TEAM" title="New starters"
        description="Everyone whose offer was accepted, and what is left to get them ready."
        actions={canExport ? <button type="button" className="secondary" onClick={() => {
          setNotice(null);
          exportStarters().then(() => setNotice("Exported for the HR system. The export is in the audit log."))
            .catch((caught) => setNotice(errorMessage(caught, "Could not export the list.")));
        }}><Icon name="download" size={16}/>Export for HR</button> : undefined} />
      <label className="check inline"><input type="checkbox" checked={past} onChange={(e) => setPast(e.target.checked)} /><span>Include people who have started</span></label>
      {notice && <p className="muted" role="status">{notice}</p>}
      {error && <ErrorState message={error} onRetry={() => setAttempt((n) => n + 1)} />}
      {!starters && !error && <Skeleton label="Loading new starters…" shape="rows" count={3} />}
      {starters && !starters.length && <EmptyState icon="people" title="Nobody to get ready"
        description="When a candidate accepts an offer, their start checklist appears here." />}
      <ul className="starter-list">
        {(starters ?? []).map((starter) => (
          <StarterCard key={starter.id} starter={starter} members={members} onChanged={replace} />
        ))}
      </ul>
      {identity && ["owner", "admin"].includes(identity.role) && <p className="muted">
        The checklist each new starter gets is set under <Link to="/settings/onboarding-checklist">Settings, Start checklist</Link>.
        The HR system can also hear about each new starter through the onboarding.started webhook, under <Link to="/integrations/api">Integrations</Link>.
      </p>}
    </div>
  );
}

function StarterCard({ starter, members, onChanged }: { starter: Starter; members: OrgMember[]; onChanged: (next: Starter) => void }) {
  const [editing, setEditing] = useState(false);
  const [start, setStart] = useState(starter.start_date ?? "");
  const [firstDay, setFirstDay] = useState(starter.first_day_notes ?? "");
  const [welcome, setWelcome] = useState(starter.welcome_note ?? "");
  const [newTask, setNewTask] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const saving = useRef(false);
  async function run(work: () => Promise<Starter>): Promise<boolean> {
    if (saving.current) return false;
    saving.current = true;
    setBusy(true);
    try {
      const next = await work();
      onChanged(next);
      setError(null);
      return true;
    } catch (caught) {
      setError(errorMessage(caught, "That did not save."));
      return false;
    } finally {
      saving.current = false;
      setBusy(false);
    }
  }
  const team = starter.tasks.filter((t) => !t.for_candidate);
  const theirs = starter.tasks.filter((t) => t.for_candidate);
  return (
    <li className="card starter-card" id={starter.id}>
      <div className="starter-head">
        <div>
          <h2><Link to={`/candidates/${starter.candidate_id}?tab=applications`}>{starter.name ?? "New starter"}</Link></h2>
          <p className="muted">{starter.job_title} · {startsIn(starter.start_date)} ({day(starter.start_date)})</p>
        </div>
        <span className="starter-progress-wrap">
          <span className="starter-progress" role="img" aria-label={`${starter.done} of ${starter.total} done`}>
            <span style={{ width: `${starter.total ? (100 * starter.done) / starter.total : 0}%` }} />
          </span>
          <small aria-hidden="true">{starter.done} of {starter.total} done</small>
        </span>
      </div>
      {starter.late > 0 && <p className="setup-warning">{starter.late} of the team's items {starter.late === 1 ? "is" : "are"} past due.</p>}
      {starter.can_manage && !editing && <button type="button" className="link" disabled={busy} onClick={() => setEditing(true)}>Start date, first day and welcome</button>}
      {editing && (
        <form className="starter-form" onSubmit={(event) => {
          event.preventDefault();
          void run(() => offersApi.changeStarter(starter.id, { start_date: start || null, first_day_notes: firstDay || null, welcome_note: welcome || null }))
            .then((ok) => { if (ok) setEditing(false); });
        }}>
          <label htmlFor={`start-${starter.id}`}>Start date</label>
          <input id={`start-${starter.id}`} type="date" value={start} disabled={busy} onChange={(e) => setStart(e.target.value)} />
          <label htmlFor={`first-${starter.id}`}>First day (the new hire sees this)</label>
          <textarea id={`first-${starter.id}`} rows={2} maxLength={4000} value={firstDay} disabled={busy} onChange={(e) => setFirstDay(e.target.value)}
            placeholder="9:30 at reception, 2 Market Street. Ask for Rita." />
          <label htmlFor={`welcome-${starter.id}`}>Welcome (the new hire sees this)</label>
          <textarea id={`welcome-${starter.id}`} rows={2} maxLength={4000} value={welcome} disabled={busy} onChange={(e) => setWelcome(e.target.value)} />
          <div className="job-actions"><button type="submit" disabled={busy}>{busy ? "Saving…" : "Save"}</button><button type="button" className="link" disabled={busy} onClick={() => setEditing(false)}>Cancel</button></div>
        </form>
      )}
      <div className="starter-columns">
        <section aria-label="The team's items">
          <h3>The team</h3>
          <ul className="starter-tasks">
            {team.map((task) => (
              <li key={task.id} className={task.done_at ? "done" : ""}>
                <label className="check inline">
                  <input type="checkbox" checked={!!task.done_at} disabled={!starter.can_manage || busy}
                    onChange={(e) => { const done = e.target.checked; void run(() => offersApi.changeTask(starter.id, task.id, { done })); }} />
                  <span>{task.title}</span>
                </label>
                <span className="muted">
                  {task.done_at ? `done ${formatDate(task.done_at)}${task.done_by_name ? ` by ${task.done_by_name}` : ""}` : `due ${day(task.due_date)}`}
                </span>
                {starter.can_manage && !task.done_at && (
                  <select aria-label={`Who does ${task.title}`} value={task.assignee_id ?? ""} disabled={busy}
                    onChange={(e) => { const assignee_id = e.target.value || null; void run(() => offersApi.changeTask(starter.id, task.id, { assignee_id })); }}>
                    <option value="">Nobody yet</option>
                    {members.map((m) => <option key={m.user_id} value={m.user_id}>{m.full_name ?? m.email}</option>)}
                  </select>
                )}
                {starter.can_manage && <ConfirmRemove what={task.title} busy={busy} onConfirm={() => void run(() => offersApi.removeTask(starter.id, task.id))} />}
              </li>
            ))}
          </ul>
          {starter.can_manage && (
            <form className="starter-add" onSubmit={(event) => {
              event.preventDefault();
              if (!newTask.trim()) return;
              void run(() => offersApi.addTask(starter.id, { title: newTask.trim(), for_candidate: false }))
                .then((ok) => { if (ok) setNewTask(""); });
            }}>
              <input aria-label="Add an item" maxLength={200} value={newTask} disabled={busy} placeholder="Add an item" onChange={(e) => setNewTask(e.target.value)} />
              <button type="submit" className="secondary" disabled={busy || !newTask.trim()}>Add</button>
            </form>
          )}
        </section>
        <section aria-label="The new hire's items">
          <h3>The new hire</h3>
          <ul className="starter-tasks">
            {theirs.map((task) => (
              <li key={task.id} className={task.done_at ? "done" : ""}>
                <span>{task.done_at && <><Icon name="check" size={16}/><span className="sr-only">Completed: </span></>}{task.title}</span>
                <span className="muted">{task.done_at ? `done ${formatDate(task.done_at)}${task.done_by_candidate ? " in their portal" : ""}` : `due ${day(task.due_date)}`}</span>
              </li>
            ))}
          </ul>
          <p className="hint">They see these, the first day and the welcome in their candidate portal.</p>
        </section>
      </div>
      {error && <p className="error" role="alert">{error}</p>}
    </li>
  );
}
