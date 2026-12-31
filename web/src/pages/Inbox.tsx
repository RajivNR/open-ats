/**
 * The team inbox (migration 0097): candidate replies waiting on someone.
 *
 * A thread waits when the candidate wrote last and nobody has answered or
 * marked it handled. It waits on whoever it was given to, else the recruiter
 * on the candidate's newest open application. Replying here is the same send
 * as from the profile, and answering is handling it.
 */

import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Link } from "react-router";
import { api, errorMessage, type MessageRow, type OrgMember } from "../api/client";
import { communicationApi, type InboxCounts, type InboxShow, type InboxThread } from "../api/communication";
import { inboxChanged as changed } from "../inboxCount";
import { useAuth } from "../auth";
import { formatDateTime } from "../dates";
import { patchRow, useOptimistic, type Undo } from "../optimistic";
import { EmptyState, ErrorState, PageHeading, Skeleton } from "../components/ui";

/** "2 hours", "3 days": how long something has waited. */
export function waited(iso: string, now = new Date()): string {
  const minutes = Math.max(0, Math.floor((now.getTime() - new Date(iso).getTime()) / 60_000));
  if (minutes < 60) return minutes <= 1 ? "a minute" : `${minutes} minutes`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return hours === 1 ? "an hour" : `${hours} hours`;
  const days = Math.floor(hours / 24);
  return days === 1 ? "a day" : `${days} days`;
}


export function InboxPage() {
  const [show, setShow] = useState<InboxShow>("mine");
  const [threads, setThreads] = useState<InboxThread[] | null>(null);
  const [counts, setCounts] = useState<InboxCounts | null>(null);
  const [members, setMembers] = useState<OrgMember[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [open, setOpen] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    setError(null);
    setThreads(null);
    communicationApi.inbox(show).then((rows) => { if (live) setThreads(rows); })
      .catch((caught) => { if (live) setError(errorMessage(caught, "Could not load the inbox.")); });
    communicationApi.inboxCount().then((c) => { if (live) setCounts(c); }).catch(() => undefined);
    return () => { live = false; };
  }, [show, attempt]);
  useEffect(() => {
    api.members().then((rows) => setMembers(rows.filter((m) => ["owner", "admin", "recruiter", "hiring_manager"].includes(m.role)))).catch(() => setMembers([]));
  }, []);
  const reload = () => { setAttempt((n) => n + 1); changed(); };
  const replace = (next: InboxThread) => setThreads((rows) => rows?.map((row) => (row.conversation_id === next.conversation_id ? next : row)) ?? null);
  /** Change one thread now, and hand back how to put it back if the server refuses. */
  const patch = useCallback((id: string, change: (row: InboxThread) => InboxThread): Undo =>
    patchRow(setThreads, (row) => row.conversation_id === id, change), []);

  const tabs: [InboxShow, string, number | null][] = [
    ["mine", "Waiting on me", counts ? counts.mine : null],
    ["waiting", "Waiting on anyone", counts ? counts.everyone : null],
    ["all", "All recent", null],
  ];
  return (
    <div className="page inbox-page">
      <PageHeading eyebrow="WORKSPACE" title="Inbox" description="Candidate replies waiting on the team. Answer them here, or mark them handled." />
      <nav className="segmented" aria-label="Which threads">
        {tabs.map(([key, label, count]) => (
          <button key={key} type="button" aria-pressed={show === key} className={show === key ? "active" : ""}
            onClick={() => { setShow(key); setOpen(null); }}>{label}{count !== null && <> <span className="seg-count">{count}</span></>}</button>
        ))}
      </nav>
      {error && <ErrorState message={error} onRetry={() => setAttempt((n) => n + 1)} />}
      {!threads && !error && <Skeleton label="Loading the inbox…" shape="rows" count={4} />}
      {threads && !threads.length && <EmptyState icon="mail" title={show === "all" ? "No conversations yet" : "Nothing waiting"}
        description={show === "mine" ? "Replies waiting on you appear here, oldest first." : "When a candidate writes back, it appears here until someone answers."} />}
      <ul className="inbox-list">
        {(threads ?? []).map((thread) => (
          <ThreadRow key={thread.conversation_id} thread={thread} members={members} open={open === thread.conversation_id}
            onToggle={() => setOpen((current) => (current === thread.conversation_id ? null : thread.conversation_id))}
            patch={patch} onChanged={(next) => { replace(next); changed(); }} onReplied={reload} />
        ))}
      </ul>
    </div>
  );
}

function ThreadRow({ thread, members, open, onToggle, patch, onChanged, onReplied }: {
  thread: InboxThread;
  members: OrgMember[];
  open: boolean;
  onToggle: () => void;
  patch: (id: string, change: (row: InboxThread) => InboxThread) => Undo;
  onChanged: (next: InboxThread) => void;
  onReplied: () => void;
}) {
  const { identity } = useAuth();
  // Handling a thread and passing it on are decisions already made, so the row
  // says so at once. The server's own version replaces the guess when it
  // arrives, which matters here because it carries the exact handled time.
  const { run, working, error } = useOptimistic();
  const act = (key: string, guess: (row: InboxThread) => InboxThread, send: () => Promise<InboxThread>) => void run({
    key,
    apply: () => patch(thread.conversation_id, guess),
    send,
    fallback: "That did not work.",
    then: onChanged,
  });
  const markHandled = (handled: boolean) => act("handled", (row) => ({
    ...row,
    waiting_since: handled ? null : row.waiting_since ?? row.last_at,
    handled_at: handled ? new Date().toISOString() : null,
    handled_by_name: handled ? identity?.full_name ?? null : null,
  }), () => communicationApi.handled(thread.conversation_id, handled));
  const assignTo = (userId: string) => act("assignee", (row) => ({
    ...row,
    assigned: !!userId,
    assignee_id: userId || null,
    // Given back to the job's recruiter, the name shown is theirs, which this
    // row already holds: only naming someone changes it.
    assignee_name: userId ? members.find((m) => m.user_id === userId)?.full_name ?? row.assignee_name : row.assignee_name,
  }), () => communicationApi.assign(thread.conversation_id, userId || null));
  return (
    <li className={`card inbox-thread${thread.waiting_since ? " waiting" : ""}`}>
      <div className="inbox-head">
        <div className="inbox-who">
          <Link to={`/candidates/${thread.candidate_id}?tab=messages`}><strong>{thread.candidate_name ?? "A candidate"}</strong></Link>
          <span className="muted">{[thread.job_title, thread.subject].filter(Boolean).join(" · ")}</span>
        </div>
        <span className={thread.waiting_since ? "inbox-wait" : "muted"}>
          {thread.waiting_since ? `Waiting ${waited(thread.waiting_since)}` : thread.handled_at ? `Handled${thread.handled_by_name ? ` by ${thread.handled_by_name}` : ""}` : "Answered"}
        </span>
      </div>
      <p className="inbox-preview">{thread.from_candidate ? "" : "You: "}{thread.preview}</p>
      <div className="inbox-actions">
        <label className="inbox-assign">
          <span>Waiting on</span>
          <select aria-label={`Who answers ${thread.candidate_name ?? "this candidate"}`}
            value={thread.assigned ? thread.assignee_id ?? "" : ""} disabled={working("assignee")}
            onChange={(event) => assignTo(event.target.value)}>
            <option value="">{thread.assigned ? "The job's recruiter" : `${thread.assignee_name ?? "Nobody yet"} (the job's recruiter)`}</option>
            {members.map((m) => <option key={m.user_id} value={m.user_id}>{m.full_name ?? m.email}</option>)}
          </select>
        </label>
        <button type="button" className="secondary" aria-expanded={open} onClick={onToggle}>{open ? "Close" : "Read and reply"}</button>
        {thread.waiting_since
          ? <button type="button" className="link" disabled={working("handled")} onClick={() => markHandled(true)}>Mark handled</button>
          : <button type="button" className="link" disabled={working("handled")} onClick={() => markHandled(false)}>Mark as waiting</button>}
      </div>
      {error && <p className="error" role="alert">{error}</p>}
      {open && <ThreadDetail thread={thread} onReplied={onReplied} />}
    </li>
  );
}

function ThreadDetail({ thread, onReplied }: { thread: InboxThread; onReplied: () => void }) {
  const [messages, setMessages] = useState<MessageRow[] | null>(null);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    api.messages(thread.candidate_id).then(setMessages).catch((caught) => setError(errorMessage(caught, "Could not load the messages.")));
  }, [thread.candidate_id]);
  const lastFromThem = [...(messages ?? [])].reverse().find((m) => m.direction === "inbound");
  const replyTo = lastFromThem?.from_address;

  async function reply(event: FormEvent) {
    event.preventDefault();
    if (!replyTo || !text.trim()) return;
    setBusy(true);
    setError(null);
    try {
      const subject = lastFromThem?.subject ?? thread.subject ?? null;
      await api.sendMessage(thread.candidate_id, {
        to: [replyTo], subject: subject && !/^re:/i.test(subject) ? `Re: ${subject}` : subject, body_text: text.trim(),
      });
      setText("");
      onReplied();
    } catch (caught) {
      setError(errorMessage(caught, "That reply did not send."));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="inbox-detail">
      {!messages && !error && <Skeleton label="Loading the conversation…" shape="text" count={4} />}
      <ol className="inbox-messages">
        {(messages ?? []).slice(-6).map((message) => (
          <li key={message.id} className={message.direction === "inbound" ? "from-them" : "from-us"}>
            <span className="muted">{message.direction === "inbound" ? message.from_address : message.sent_by_name ?? message.from_address} · {formatDateTime(message.sent_at ?? message.created_at)}</span>
            <p>{message.body_text}</p>
          </li>
        ))}
      </ol>
      {replyTo ? (
        <form onSubmit={reply} className="inbox-reply">
          <label htmlFor={`reply-${thread.conversation_id}`}>Reply to {replyTo}</label>
          <textarea id={`reply-${thread.conversation_id}`} rows={4} value={text} onChange={(event) => setText(event.target.value)} />
          <button type="submit" disabled={busy || !text.trim()}>{busy ? "Sending…" : "Send reply"}</button>
          <span className="hint">Templates, snippets and sending later are on their <Link to={`/candidates/${thread.candidate_id}?tab=messages`}>profile</Link>.</span>
        </form>
      ) : messages && <p className="muted">They have not written in this thread; answer from their profile.</p>}
      {error && <p className="error" role="alert">{error}</p>}
    </div>
  );
}
