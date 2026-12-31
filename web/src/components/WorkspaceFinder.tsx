/**
 * Ctrl/⌘ K: the one place to get anywhere, and to the people and roles in the
 * workspace by name.
 *
 * It answers from four sources at once, in the order a recruiter means them:
 *
 * - **Pages and actions** -- a fixed list, filtered by every word typed, and
 *   trimmed to what this role may see.
 * - **Candidates** -- from the search endpoint, debounced, because that is a
 *   query per keystroke otherwise, and superseded requests are cancelled.
 * - **Jobs** -- read once when the dialog opens and filtered here. There are
 *   tens of jobs, not thousands, so one request buys instant filtering.
 * - **Recent** -- the last few things chosen from here, shown before anything
 *   is typed, because the thing you want next is usually the thing you wanted
 *   an hour ago. Kept on this browser only.
 *
 * Both lists the server answers are read under the caller's own policies, so
 * an interviewer cannot find someone here that they could not find anywhere
 * else. A refusal shows that group as empty rather than as an error: the
 * finder is a way to get around, not somewhere to report a problem.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router";
import { api, type JobSummary, type SearchHit } from "../api/client";
import { useAuth } from "../auth";
import { useDebounced } from "../timing";
import { Icon, type IconName } from "./ui";

type Group = "recent" | "page" | "action" | "candidate" | "job" | "everywhere";
type Option = { id: string; title: string; description: string; to: string; icon: IconName; group: Group };
type Destination = { title: string; description: string; to: string; icon: IconName; roles?: string[]; action?: boolean };

const GROUP_LABEL: Record<Group, string> = {
  recent: "Recent",
  page: "Go to",
  action: "Start something",
  candidate: "Candidates",
  job: "Jobs",
  everywhere: "Keep looking",
};
/** With something typed, the groups in the order they are offered. */
const ORDER: Group[] = ["page", "action", "candidate", "job", "everywhere"];
/** When the words typed are a job's title or reference, that job is what was meant. */
const JOB_FIRST: Group[] = ["page", "action", "job", "candidate", "everywhere"];
/** With the box empty. */
const RESTING: Group[] = ["recent", "page", "action"];
const MANAGERS = ["owner", "admin", "recruiter", "hiring_manager"];
const CREATORS = ["owner", "admin", "recruiter"];
const ADMINS = ["owner", "admin"];
const DESTINATIONS: Destination[] = [
  { title: "Overview", description: "Your work queue and hiring activity", to: "/", icon: "home" },
  { title: "Candidates", description: "Find people, skills and companies", to: "/candidates", icon: "people" },
  { title: "Jobs", description: "Open roles and candidate pipelines", to: "/jobs", icon: "jobs" },
  { title: "Interviews", description: "Upcoming interviews and feedback", to: "/interviews", icon: "calendar" },
  { title: "Inbox", description: "Candidate replies waiting on your team", to: "/inbox", icon: "mail", roles: MANAGERS },
  { title: "Talent pools", description: "Keep in touch with future candidates", to: "/talent-pools", icon: "bookmark", roles: CREATORS },
  { title: "New starters", description: "Onboarding checklists for new hires", to: "/onboarding", icon: "check", roles: CREATORS },
  { title: "Outreach", description: "Candidate conversations and campaigns", to: "/outreach", icon: "message", roles: CREATORS },
  { title: "Agencies", description: "Outside recruiters and the roles they work on", to: "/agencies", icon: "globe", roles: CREATORS },
  { title: "Referrals", description: "Recommend someone to your team", to: "/referrals", icon: "referral" },
  { title: "Reports", description: "Hiring funnels, sources and time in stage", to: "/reports", icon: "chart" },
  { title: "AI reviews", description: "Review assisted output before using it", to: "/ai-reviews", icon: "shield", roles: MANAGERS },
  { title: "Integrations", description: "Connect your calendar and workspace tools", to: "/integrations", icon: "plug" },
  { title: "Settings & team", description: "Organization, hiring process and team access", to: "/settings", icon: "settings", roles: ADMINS },
  { title: "Privacy", description: "Data requests and record retention", to: "/privacy", icon: "shield", roles: ADMINS },
  { title: "Your account", description: "Profile, security and preferences", to: "/account", icon: "people" },
  { title: "Create a job", description: "Start a new hiring pipeline", to: "/jobs/new", icon: "plus", roles: CREATORS, action: true },
  { title: "Add a candidate", description: "Create a candidate record", to: "/candidates/new", icon: "plus", roles: CREATORS, action: true },
  { title: "Import candidates", description: "Bring candidate records into the workspace", to: "/candidates/import", icon: "upload", roles: CREATORS, action: true },
];

/** Enough to be worth a request: one letter matches half the organization. */
const LEAST_TYPED = 2;
const SHOWN_PER_GROUP = 5;
const RECENTS_KEPT = 5;
const TYPING_PAUSE = 180;

/** A ⌘ on Apple keyboards, Ctrl elsewhere. */
function onApple(): boolean {
  const data = (navigator as Navigator & { userAgentData?: { platform?: string } }).userAgentData;
  // navigator.platform is deprecated but still the only answer in some
  // browsers, so it is the fallback rather than the first question.
  return /Mac|iPhone|iPad/.test(data?.platform ?? navigator.platform ?? "");
}

function readRecents(key: string): Option[] {
  try {
    const stored: unknown = JSON.parse(localStorage.getItem(key) ?? "[]");
    if (!Array.isArray(stored)) return [];
    // Written by an older version, or edited by hand: keep only what is whole.
    return stored.filter((item): item is Option =>
      !!item && typeof item === "object"
      && typeof (item as Option).title === "string" && typeof (item as Option).to === "string"
      && typeof (item as Option).description === "string" && typeof (item as Option).icon === "string",
    ).slice(0, RECENTS_KEPT).map((item) => ({ ...item, id: `recent:${item.to}`, group: "recent" }));
  } catch {
    return [];
  }
}

export function WorkspaceFinder({ role }: { role: string }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const input = useRef<HTMLInputElement>(null);
  const navigate = useNavigate();
  const { identity } = useAuth();
  const [query, setQuery] = useState("");
  const [active, setActive] = useState(0);
  const [open, setOpen] = useState(false);
  /** Whether the arrow keys made the current selection, rather than the mouse. */
  const movedByKey = useRef(false);
  const term = query.trim();
  const recentsKey = `ats.finder-recents.${identity?.user_id ?? ""}`;
  const [recents, setRecents] = useState<Option[]>([]);

  // Pages and actions this role may see, matched on every word typed.
  const words = useMemo(() => term.toLocaleLowerCase().split(/\s+/).filter(Boolean), [term]);
  const local = useMemo(() => DESTINATIONS
    .filter((item) => !item.roles || item.roles.includes(role))
    .filter((item) => words.every((word) => `${item.title} ${item.description}`.toLocaleLowerCase().includes(word)))
    .map((item): Option => ({
      id: item.to, title: item.title, description: item.description, to: item.to,
      icon: item.icon, group: item.action ? "action" : "page",
    })), [words, role]);

  // Candidates come from the server; jobs are filtered from one read.
  const settled = useDebounced(term, TYPING_PAUSE);
  const [people, setPeople] = useState<SearchHit[]>([]);
  const [searching, setSearching] = useState(false);
  const [jobs, setJobs] = useState<JobSummary[]>([]);
  const askedForJobs = useRef(false);

  useEffect(() => {
    if (!open || settled.length < LEAST_TYPED) { setPeople([]); setSearching(false); return; }
    const controller = new AbortController();
    setSearching(true);
    api.searchCandidates({ q: settled, limit: SHOWN_PER_GROUP }, controller.signal)
      .then((found) => { setPeople(found.hits); setSearching(false); })
      // An aborted request was replaced by a newer one, which owns the state now.
      .catch(() => { if (!controller.signal.aborted) { setPeople([]); setSearching(false); } });
    return () => controller.abort();
  }, [settled, open]);

  useEffect(() => {
    if (!open || askedForJobs.current) return;
    askedForJobs.current = true;
    api.jobs().then(setJobs).catch(() => setJobs([]));
  }, [open]);

  const candidateOptions = useMemo(() => people.map((hit): Option => ({
    id: `candidate:${hit.candidate_id}`,
    title: hit.name ?? "Unnamed candidate",
    description: [[hit.current_title, hit.current_company].filter(Boolean).join(" at ") || hit.headline || hit.email, hit.city]
      .filter(Boolean).join(" · ") || "Candidate",
    to: `/candidates/${hit.candidate_id}`,
    icon: "people",
    group: "candidate",
  })), [people]);

  /** 0 for the title or reference exactly, 1 for one that starts with it, 2 for the rest. */
  const jobRank = useCallback((job: JobSummary) => {
    const typed = words.join(" ");
    const title = job.title.toLocaleLowerCase(), reference = job.reference.toLocaleLowerCase();
    return title === typed || reference === typed ? 0 : title.startsWith(typed) || reference.startsWith(typed) ? 1 : 2;
  }, [words]);
  const jobOptions = useMemo(() => {
    if (words.length === 0) return [];
    return jobs
      .filter((job) => words.every((word) => `${job.title} ${job.reference} ${job.department ?? ""}`.toLocaleLowerCase().includes(word)))
      // Exact and leading matches first, then live roles before finished ones.
      .map((job) => ({ job, rank: jobRank(job), finished: ["closed", "filled", "cancelled"].includes(job.status) }))
      .sort((a, b) => a.rank - b.rank || Number(a.finished) - Number(b.finished))
      .map(({ job }) => job)
      .slice(0, SHOWN_PER_GROUP)
      .map((job): Option => ({
        id: `job:${job.job_id}`,
        title: job.title,
        description: [job.reference, job.department, `${job.active_applications} active`].filter(Boolean).join(" · "),
        to: `/jobs/${job.job_id}`,
        icon: "jobs",
        group: "job",
      }));
  }, [jobs, words, jobRank]);
  const jobMeant = useMemo(() => jobs.some((job) => words.length > 0 && jobRank(job) === 0), [jobs, words, jobRank]);

  /** One flat list, in group order: the keyboard moves through it as one. */
  const results = useMemo(() => {
    if (!term) return [...recents, ...local];
    const found: Record<Group, Option[]> = {
      recent: [],
      page: local.filter((item) => item.group === "page"),
      action: local.filter((item) => item.group === "action"),
      candidate: candidateOptions,
      job: jobOptions,
      // Always a way through to the full search: the five people above are the
      // best five, not all of them. Last, so that moving down the list and
      // reading down the list are the same journey.
      everywhere: [{
        id: "search-all", title: `Search all candidates for “${term}”`,
        description: "Names, skills, companies and filters", to: `/candidates?q=${encodeURIComponent(term)}`,
        icon: "search", group: "everywhere",
      }],
    };
    return (jobMeant ? JOB_FIRST : ORDER).flatMap((group) => found[group]);
  }, [term, recents, local, candidateOptions, jobOptions, jobMeant]);
  /** Where each option sits in the flat list, so the group headings cannot
   *  disagree with the arrow keys. */
  const positions = useMemo(() => new Map(results.map((item, at) => [item.id, at])), [results]);
  const selected = Math.max(0, Math.min(active, results.length - 1));
  const isMac = useMemo(onApple, []);

  const remember = useCallback((item: Option) => {
    // Recorded by where it goes, so choosing the same thing twice moves it up
    // rather than listing it twice. The full-search row is a query, not a
    // place, so it is not worth keeping.
    if (item.id === "search-all") return;
    const entry: Option = { ...item, id: `recent:${item.to}`, group: "recent" };
    const next = [entry, ...recents.filter((other) => other.to !== item.to)].slice(0, RECENTS_KEPT);
    setRecents(next);
    try { localStorage.setItem(recentsKey, JSON.stringify(next)); } catch { /* a convenience is not worth an error */ }
  }, [recents, recentsKey]);

  /**
   * Open it now, rather than asking React to.
   *
   * A `<dialog>` has its own idea of whether it is open, and the `cancel` and
   * `close` events that change it are delivered on the browser's schedule, not
   * React's. Leaving `showModal()` to an effect on a boolean means that one
   * late event can leave the boolean saying open while the element is shut --
   * and then the next Ctrl K or click sets the boolean to a value it already
   * holds, no effect runs, and the finder cannot be opened again at all.
   * Opening the element here, guarded by its own `open`, cannot drift.
   */
  function show() {
    setQuery("");
    setActive(0);
    setRecents(readRecents(recentsKey));
    setOpen(true);
    if (dialog.current && !dialog.current.open) dialog.current.showModal();
    input.current?.focus();
  }
  function dismiss() { dialog.current?.close(); setOpen(false); }
  function choose(item: Option) {
    remember(item);
    dismiss();
    navigate(item.to);
    requestAnimationFrame(() => document.getElementById("main-content")?.focus());
  }
  useEffect(() => {
    if (!open) return;
    // Belt and braces for the one path that does not go through `show`: a
    // render that opens it, such as React restoring state.
    if (dialog.current && !dialog.current.open) dialog.current.showModal();
    input.current?.focus();
    const previous = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => { document.body.style.overflow = previous; };
  }, [open]);
  useEffect(() => {
    function shortcut(event: KeyboardEvent) {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k" && !event.altKey) {
        // Do not interrupt a protected task in another modal.
        if (document.querySelector('dialog[open], [aria-modal="true"]') && !dialog.current?.open) return;
        event.preventDefault();
        if (dialog.current?.open) dismiss(); else show();
      }
    }
    window.addEventListener("keydown", shortcut);
    return () => window.removeEventListener("keydown", shortcut);
  }, []);
  /**
   * Back and forward close it.
   *
   * This used to watch React Router's location instead, which looks equivalent
   * and is not: route components are loaded lazily, so a navigation commits
   * -- and its effects run -- only once the chunk has arrived. Choosing a
   * result and immediately reopening the finder meant the *previous*
   * navigation's effect landed afterwards and shut the finder the person had
   * just opened, with no way to reopen it. The browser's own event has no such
   * lag, and back and forward are the only navigations that can happen while
   * this is open: choosing a result closes it first, and nothing else on the
   * page can be clicked through a modal backdrop.
   */
  useEffect(() => {
    const close = () => { dialog.current?.close(); setOpen(false); };
    window.addEventListener("popstate", close);
    return () => window.removeEventListener("popstate", close);
  }, []);
  useEffect(() => {
    // Only the keyboard scrolls the list. Scrolling for the mouse as well
    // feeds back on itself: the list moves under a still cursor, that counts
    // as pointer movement, the row under it becomes selected, and selecting it
    // scrolls the list again.
    if (!open || !movedByKey.current) return;
    movedByKey.current = false;
    document.getElementById(`workspace-result-${selected}`)?.scrollIntoView({ block: "nearest" });
  }, [selected, open]);

  // Said once, under the box: what is on offer, and whether more is coming.
  const summary = !term
    ? recents.length ? "Recent first, then everywhere you can go" : "Jump to a page or start something new"
    : searching && !candidateOptions.length
      ? "Looking for people…"
      : `${results.length - 1} ${results.length === 2 ? "match" : "matches"}${searching ? " so far" : ""}`;

  return <>
    <button type="button" className="global-search" aria-label="Find in workspace" aria-haspopup="dialog" onClick={show}>
      <Icon name="search" size={16}/><span>Find in workspace</span><kbd>{isMac ? "⌘ K" : "Ctrl K"}</kbd>
    </button>
    <dialog ref={dialog} className="workspace-finder" aria-labelledby="workspace-finder-title"
      onCancel={() => setOpen(false)} onClose={event => {
        // Native close events are queued; a previous close may arrive after reopening.
        if (!event.currentTarget.open) setOpen(false);
      }}
      onClick={event => { if (event.target === event.currentTarget) {
        const bounds = event.currentTarget.getBoundingClientRect();
        if (event.clientX < bounds.left || event.clientX > bounds.right || event.clientY < bounds.top || event.clientY > bounds.bottom) dismiss();
      } }}>
      <h2 id="workspace-finder-title" className="sr-only">Find in workspace</h2>
      <div className="finder-input-row"><Icon name="search"/>
        <input ref={input} role="combobox" aria-label="Search workspace" aria-expanded={open} aria-controls="workspace-results"
          aria-autocomplete="list" aria-activedescendant={open ? `workspace-result-${selected}` : undefined}
          placeholder="Search people, jobs, pages or actions…" value={query}
          onChange={event => { setQuery(event.target.value); setActive(0); }}
          onKeyDown={event => {
            if (event.nativeEvent.isComposing) return;
            if (event.key === "ArrowDown" || event.key === "ArrowUp") {
              event.preventDefault();
              if (!results.length) return;
              movedByKey.current = true;
              setActive((selected + (event.key === "ArrowDown" ? 1 : -1) + results.length) % results.length);
            } else if (event.key === "Enter") {
              event.preventDefault();
              const item = results[selected];
              if (item) choose(item);
            }
          }}/>
        <button type="button" className="icon-button" aria-label="Close workspace finder" onClick={dismiss}><Icon name="close" size={16}/></button>
      </div>
      <p className="finder-summary" role="status">{summary}</p>
      <div className="finder-results" id="workspace-results" role="listbox" aria-label="Workspace destinations">
        {(term ? (jobMeant ? JOB_FIRST : ORDER) : RESTING).map((group) => {
          const items = results.filter((item) => item.group === group);
          if (!items.length) return null;
          return <div key={group} role="group" aria-labelledby={`finder-group-${group}`} className="finder-group">
            <p className="finder-group-label" id={`finder-group-${group}`}>{GROUP_LABEL[group]}</p>
            {items.map((item) => {
              const at = positions.get(item.id) ?? 0;
              return <div key={item.id} id={`workspace-result-${at}`} role="option" aria-selected={selected === at}
                className="finder-result" onPointerMove={() => { if (active !== at) setActive(at); }}
                onMouseDown={event => event.preventDefault()} onClick={() => choose(item)}>
                <span className="finder-icon"><Icon name={item.icon}/></span><span className="finder-copy"><strong>{item.title}</strong><span>{item.description}</span></span>
                <Icon name="arrow" size={16}/>
              </div>;
            })}
          </div>;
        })}
        {term && results.length === 1 && !searching && <p className="finder-none">No page, person or job matches “{term}”.</p>}
      </div>
      <footer className="finder-footer"><span><kbd>↑</kbd><kbd>↓</kbd> to navigate <kbd>Enter</kbd> to open</span><span><kbd>Esc</kbd> to close</span></footer>
    </dialog>
  </>;
}
