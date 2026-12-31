/**
 * Candidate search.
 *
 * One box. A recruiter typing "stripe" does not want to be asked whether that
 * is an employer, a skill or a name, so the server tries all of them and ranks
 * what comes back. The result rows say which part matched by showing the
 * context, rather than making the user guess why someone appeared.
 */

import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { Link, useLocation, useNavigate, useNavigationType, useSearchParams } from "react-router";
import { ApiError, api, errorMessage, type CandidateOptions, type JobSummary, type SearchHit } from "../api/client";
import { stagesApi, type JobStageRow } from "../api/stages";

import { Avatar, EmptyState, ErrorState, Icon, PageHeading, Skeleton } from "../components/ui";
import { useAuth } from "../auth";
import { SEARCH_FILTERS, countLabel, saveBrowse, searchFilterParams, sortCandidatePage, type SearchFilter, type SearchList } from "../candidateBrowse";
import { tagsApi, type TagRow } from "../api/tags";
import { TagChips, TagFilter } from "../components/CandidateTags";
import { SavedSearches } from "../components/SavedSearches";
import { BulkBar, type Picked } from "../components/CandidateBulk";
import { candidatesApi, type SavedFilters } from "../api/candidates";
import { formatDateTime } from "../dates";
import { CandidateTable, CandidateViewControls, type CandidateOrder } from "../components/CandidateTable";
import { useDebounced } from "../timing";
import { useWorkspacePreference } from "../workspacePreferences";

const PAGE = 25;
/** How long the keyboard has to be still before the search goes. */
const TYPING_PAUSE = 200;

function relative(iso: string | null): string {
  if (!iso) return "No activity yet";
  const days = Math.floor((Date.now() - new Date(iso).getTime()) / 86_400_000);
  if (days <= 0) return "Active today";
  if (days === 1) return "Active yesterday";
  if (days < 30) return `Active ${days}d ago`;
  return `Active ${Math.floor(days / 30)}mo ago`;
}

const SKILLS_SHOWN = 4;

const STATUSES: [string, string][] = [
  ["active", "In process"], ["on_hold", "On hold"], ["hired", "Hired"], ["rejected", "Not progressing"], ["withdrawn", "Withdrew"],
];

type Filters = NonNullable<SearchList["filters"]>;

/** The filters in the address, the skill aside: it is typed, so it travels with the search box. */
function readFilters(params: URLSearchParams): Filters {
  const found: Filters = {};
  for (const name of Object.keys(SEARCH_FILTERS) as SearchFilter[]) {
    const value = params.get(name);
    if (value && name !== "skill") found[name] = value;
  }
  return found;
}

export function Search() {
  const navigate = useNavigate();
  const { identity } = useAuth();
  const canCreate = identity && ["owner", "admin", "recruiter"].includes(identity.role);
  const administers = !!identity && ["owner", "admin"].includes(identity.role);
  const [params, setParams] = useSearchParams();
  const location = useLocation();
  const navigationType = useNavigationType();
  // Only people new since this moment: from a saved search's "N new" (0093).
  const since = params.get("since");
  const savedId = params.get("saved");
  const allSavedMatches = params.get("show") === "all";
  const offsetValue = Number(params.get("offset"));
  const requestedOffset = Number.isFinite(offsetValue) ? Math.max(0, Math.floor(offsetValue)) : 0;
  const [savedRetry, setSavedRetry] = useState(0);
  const [savedError, setSavedError] = useState<string | null>(null);
  // People ticked for acting on together, kept across pages.
  const [ticked, setTicked] = useState<Map<string, string>>(new Map());
  // The search lives in the address, so "All candidates" on a profile comes back to it.
  const [query, setQuery] = useState(() => params.get("q") ?? "");
  const unreviewedOnly = params.get("review") === "true";
  const tag = params.get("tag") ?? "";
  const [skill, setSkill] = useState(() => params.get("skill") ?? "");
  useEffect(() => {
    // Back/Forward and links can reuse this component. REPLACE is the typing
    // debounce below: do not replace the user's draft with its trimmed URL.
    if (navigationType === "REPLACE") return;
    const address = new URLSearchParams(location.search);
    setQuery(address.get("q") ?? "");
    setSkill(address.get("skill") ?? "");
  }, [location.key, navigationType]);
  const [filtersOpen, setFiltersOpen] = useState(false);
  const picked = readFilters(params);
  const pickedKey = JSON.stringify(picked);
  const filters = (q: string, review: boolean, tagId = tag, chosen: Filters = picked, skillText = skill.trim()) => ({
    ...(q ? { q } : {}), ...(review ? { review: "true" } : {}), ...(tagId ? { tag: tagId } : {}),
    ...Object.fromEntries(Object.entries(chosen).filter(([, value]) => value)),
    ...(skillText ? { skill: skillText } : {}),
    ...(since ? { since } : {}),
  });
  /** Change one filter; a new job clears the stage, which belongs to the old one. */
  const choose = (name: SearchFilter, value: string) => {
    const next: Filters = { ...picked, [name]: value };
    if (name === "job") delete next.stage;
    setParams(filters(query.trim(), unreviewedOnly, tag, next));
  };
  const narrowed = Boolean(query || unreviewedOnly || tag || skill.trim() || Object.keys(picked).length);
  const advancedFilterCount = Object.keys(picked).length + Number(Boolean(skill.trim()));
  const clearAll = () => { setQuery(""); setSkill(""); setParams({}); };
  const [jobs, setJobs] = useState<JobSummary[]>([]);
  const [sources, setSources] = useState<CandidateOptions["sources"]>([]);
  const [stages, setStages] = useState<JobStageRow[]>([]);
  const [tags, setTags] = useState<TagRow[]>([]);
  const [hits, setHits] = useState<SearchHit[]>([]);
  const [view, setView] = useWorkspacePreference<"list" | "table">("candidate-layout", "list", (v): v is "list" | "table" => v === "list" || v === "table");
  const [order, setOrder] = useWorkspacePreference<CandidateOrder>("candidate-order", "relevance", (v): v is CandidateOrder => v === "relevance" || v === "name" || v === "activity");
  const orderedHits = sortCandidatePage(hits, order);
  const [total, setTotal] = useState(0);
  // A blank search counts 1,000 past the page and then says "1,000+".
  const [capped, setCapped] = useState(false);
  const [offset, setOffset] = useState(0);
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [focused, setFocused] = useState(0);
  const inputRef = useRef<HTMLInputElement | null>(null);
  const requestVersion = useRef(0);
  // The search still running. Each new one cancels it, so the server stops
  // working on results nobody will see and the one typed next gets its turn.
  const inFlight = useRef<AbortController | null>(null);

  const run = useCallback(
    async (text: string, from: number, unreviewed: boolean, tagId: string, chosen: Filters, newSince: string | null = null) => {
      const version = ++requestVersion.current;
      inFlight.current?.abort();
      const controller = new AbortController();
      inFlight.current = controller;
      setBusy(true);
      setError(null);
      try {
        const result = await api.searchCandidates({
          q: text,
          offset: from,
          limit: PAGE,
          unreviewed_only: unreviewed,
          tag_id: tagId || undefined,
          ...searchFilterParams(chosen),
          ...(newSince ? { new_since: newSince } : {}),
        }, controller.signal);
        if (version !== requestVersion.current) return;
        setHits(result.hits);
        setTotal(result.total);
        setCapped(result.total_capped);
        setOffset(result.offset);
        setFocused(0);
        // What a profile's Previous and Next step through.
        saveBrowse({ q: text, unreviewed, tag: tagId || undefined, ...(newSince ? { since: newSince } : {}), filters: chosen, total: result.total, capped: result.total_capped, start: result.offset, ids: result.hits.map(hit => hit.candidate_id) });
      } catch (caught) {
        if (version !== requestVersion.current) return;
        setError(errorMessage(caught, "Search failed."));
      } finally {
        if (version === requestVersion.current) setBusy(false);
      }
    },
    [],
  );

  /**
   * Typing writes the address at once and searches after a pause.
   *
   * The two used to happen together, 200ms after the last keystroke, and that
   * put a navigation on a timer. Route components load lazily, so this page
   * stays mounted while the next one's chunk arrives: clicking a candidate
   * within the pause meant the profile opened and the waiting address write
   * then landed on top of it, putting the recruiter back on the list. The
   * address is cheap, so it goes now -- which also makes it right to share or
   * reload mid-typing -- and only the request, which is not cheap, waits for
   * the keyboard to be still.
   *
   * Everything else that narrows the search (a filter, a tag, the page) writes
   * the address from the control that changed it. This effect reads what is
   * there and searches; it is the only reader, and writes nothing.
   */
  const address = (text: string, skillText: string) =>
    setParams(filters(text.trim(), unreviewedOnly, tag, picked, skillText.trim()), { replace: true });
  const text = useDebounced(query, TYPING_PAUSE);
  const skillText = useDebounced(skill.trim(), TYPING_PAUSE);
  // Until the typed search has run, the rows are the previous one's: nothing may
  // open "the first result" from them.
  const searching = busy || query !== text || skill.trim() !== skillText;
  const criteria = JSON.stringify([text, skillText, unreviewedOnly, tag, pickedKey, since]);
  useEffect(() => {
    if (savedId) return;
    void run(text, requestedOffset, unreviewedOnly, tag, { ...picked, ...(skillText ? { skill: skillText } : {}) }, since);
    // A reply arriving after the screen has gone, or after the next search has
    // started, is no longer wanted.
    return () => { requestVersion.current++; };
    // `criteria` stands for the typed text and `pickedKey` for `picked`, which
    // is a new object every render.
  }, [criteria, run, requestedOffset, savedId]);
  const current = { ...picked, ...(skill.trim() ? { skill: skill.trim() } : {}) };
  useEffect(() => {
    if (busy) return;
    saveBrowse({ q: query, unreviewed: unreviewedOnly, tag: tag || undefined, ...(since ? { since } : {}), filters: current,
      total, capped, start: offset, pageOrder: order, ids: orderedHits.map(hit => hit.candidate_id) });
  }, [hits, order, busy, total, capped, offset]);
  // The search on screen, as a saved search keeps it.
  const onScreen: SavedFilters = {
    q: query.trim() || null, review: unreviewedOnly ? "true" : null, tag: tag || null,
    status: (picked.status as SavedFilters["status"]) ?? null, job: picked.job ?? null,
    stage: picked.stage ?? null, source: picked.source ?? null, skill: skill.trim() || null,
  };
  /** Show a saved search, and when it had people new since it was last opened, only them. */
  const openSaved = (saved: SavedFilters, newSince: string | null) => {
    setQuery(saved.q ?? "");
    setSkill(saved.skill ?? "");
    const next: Record<string, string> = {};
    for (const [key, value] of Object.entries(saved)) if (value) next[key] = String(value);
    if (newSince) next.since = newSince;
    setParams(next);
  };
  // From the link in a saved search's email: open it, new people first.
  useEffect(() => {
    const id = savedId;
    if (!id) { setSavedError(null); return; }
    let live = true;
    requestVersion.current++; inFlight.current?.abort();
    setSavedError(null); setBusy(true);
    candidatesApi.openSearch(id)
      .then((opened) => { if (live) openSaved(opened.filters, allSavedMatches ? null : opened.new_since); })
      .catch((caught) => { if (live) { setSavedError(errorMessage(caught, "Could not open this saved search.")); setBusy(false); } });
    return () => { live = false; };
  }, [savedId, savedRetry, allSavedMatches]);
  const tickedPeople: Picked[] = [...ticked].map(([id, name]) => ({ id, name }));
  const allTicked = hits.length > 0 && hits.every((hit) => ticked.has(hit.candidate_id));
  const tick = (people: SearchHit[], on: boolean) => setTicked((current) => {
    const next = new Map(current);
    for (const hit of people) {
      if (on) next.set(hit.candidate_id, hit.name ?? "Unnamed candidate");
      else next.delete(hit.candidate_id);
    }
    return next;
  });

  useEffect(() => {
    // Typing straight away suits a mouse and keyboard; on a touch screen it
    // would throw the on-screen keyboard over the list.
    if (!window.matchMedia?.("(pointer: coarse)").matches) inputRef.current?.focus();
    // Only for the filters; the list works without them.
    tagsApi.list().then(setTags).catch(() => setTags([]));
    api.jobs().then(setJobs).catch(() => setJobs([]));
    api.candidateOptions().then((options) => setSources(options.sources)).catch(() => setSources([]));
  }, []);

  useEffect(() => {
    if (!picked.job) { setStages([]); return; }
    let live = true;
    stagesApi.forJob(picked.job).then((found) => { if (live) setStages(found.stages); }).catch(() => { if (live) setStages([]); });
    return () => { live = false; };
  }, [picked.job]);

  function onKeyDown(event: React.KeyboardEvent) {
    if (event.target !== inputRef.current || searching) return;
    if (event.key === "ArrowDown") {
      event.preventDefault();
      setFocused((i) => Math.min(i + 1, Math.max(hits.length - 1, 0)));
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      setFocused((i) => Math.max(i - 1, 0));
    } else if (event.key === "Enter") {
      const hit = orderedHits[focused];
      if (hit) {
        event.preventDefault();
        navigate(`/candidates/${hit.candidate_id}`);
      }
    }
  }

  const pageSelection = canCreate && hits.length > 0 ? <label className="check inline tick-page">
    <input type="checkbox" checked={allTicked} onChange={(event) => tick(hits, event.target.checked)} />
    <span>Tick everyone on this page</span>
  </label> : null;

  return (
    <div className="jobs" onKeyDown={onKeyDown}>
      <PageHeading eyebrow="YOUR TALENT POOL" title="Candidates" description="Everyone who has applied or been added, searchable by name, skill or employer." actions={canCreate && <>{administers && <Link className="button secondary" to="/candidates/duplicates"><Icon name="people" size={16}/>Possible duplicates</Link>}<Link className="button secondary" to="/candidates/import"><Icon name="upload" size={16}/>Import candidates</Link><Link className="button" to="/candidates/new"><Icon name="plus" size={16}/>Add candidate</Link></>}/>
      <section className="panel candidate-directory">
      <div className="directory-search"><label className="search-field"><Icon name="search"/><span className="sr-only">Search candidates</span>
      <input
        ref={inputRef}
        className="search-box"
        value={query}
        placeholder="Name, email, phone, skill, employer or university…"
        onChange={(event) => { setQuery(event.target.value); address(event.target.value, skill); }}
      />

      </label></div>
      <button type="button" className="directory-filter-toggle secondary" aria-expanded={filtersOpen}
        aria-controls="candidate-advanced-filters" onClick={() => setFiltersOpen(open => !open)}>
        Filters{advancedFilterCount > 0 && <span className="count-pill">{advancedFilterCount}</span>}
        <Icon name="chevron" size={16}/>
      </button>
      <div id="candidate-advanced-filters" className={`directory-filters${filtersOpen ? " is-open" : ""}`} role="group" aria-label="Filters">
        <label>Status
          <select value={picked.status ?? ""} onChange={(event) => choose("status", event.target.value)}>
            <option value="">Any status</option>
            {STATUSES.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </select>
        </label>
        <label>Job
          <select value={picked.job ?? ""} onChange={(event) => choose("job", event.target.value)}>
            <option value="">Any job</option>
            {jobs.map((job) => <option key={job.job_id} value={job.job_id}>{job.title} · {job.reference}</option>)}
          </select>
        </label>
        <label>Stage
          <select value={picked.stage ?? ""} disabled={!picked.job} onChange={(event) => choose("stage", event.target.value)}>
            <option value="">{picked.job ? "Any stage" : "Pick a job first"}</option>
            {stages.map((stage) => <option key={stage.id} value={stage.id}>{stage.name}</option>)}
          </select>
        </label>
        <label>Source
          <select value={picked.source ?? ""} onChange={(event) => choose("source", event.target.value)}>
            <option value="">Any source</option>
            {sources.map((source) => <option key={source.id} value={source.id}>{source.name}</option>)}
          </select>
        </label>
        <label>Skill
          <input value={skill} placeholder="e.g. Python" onChange={(event) => { setSkill(event.target.value); address(query, event.target.value); }} />
        </label>
      </div>
      <div className="search-meta">
        <label className="check inline">
          <input
            type="checkbox"
            checked={unreviewedOnly}
            onChange={(event) => setParams(filters(query.trim(), event.target.checked))}
          />
          <span>Needs profile review</span>
        </label>
        <TagFilter tags={tags} value={tag} onChange={(tagId) => setParams(filters(query.trim(), unreviewedOnly, tagId))} />
        <span className="search-meta-end">
          {narrowed && <button type="button" className="link" onClick={clearAll}>Clear filters</button>}
          <span className="muted">
            {searching ? "Searching…" : `${countLabel(total, capped)} candidate${total === 1 && !capped ? "" : "s"}`}
          </span>
          {!searching && hits.length > 0 && (
            <Link className="button secondary" to={`/candidates/${orderedHits[0]!.candidate_id}?tab=screening${picked.job ? `&job=${encodeURIComponent(picked.job)}` : ""}`}>
              Review one by one <Icon name="arrow" size={16}/>
            </Link>
          )}
        </span>
      </div>

      <SavedSearches current={onScreen} canSave={narrowed} onOpen={openSaved} />
      <CandidateViewControls view={view} onView={setView} order={order} onOrder={setOrder} />
      {since && <p className="since-banner" role="status">
        Showing people added, or who applied, since {formatDateTime(since)}.{" "}
        <button type="button" className="link" onClick={() => {
          const next = new URLSearchParams(params);
          next.delete("since");
          setParams(next);
        }}>Show everyone</button>
      </p>}
      {view !== "table" && pageSelection}
      {canCreate && ticked.size > 0 && <BulkBar picked={tickedPeople} onClear={() => setTicked(new Map())} />}
      {canCreate && ticked.size > 0 && <p className="selection-summary" role="status">{ticked.size} selected across pages. Bulk actions apply to these selected people.</p>}

      {(savedError || error) && <ErrorState message={savedError || error!} onRetry={() => savedId ? setSavedRetry(v => v + 1) : void run(query, offset, unreviewedOnly, tag, current, since)}/>}

      {/* The search records its own list, with paging; see candidateBrowse.ts. */}
      {view === "table" ? <CandidateTable hits={orderedHits} canSelect={!!canCreate} selected={ticked} onSelect={tick} busy={busy} order={order} selection={pageSelection} /> : <ul className="results" aria-label="Candidate results" aria-busy={busy} data-candidate-list="search">
        {orderedHits.map((hit, index) => (
          <li key={hit.candidate_id} className={index === focused ? "focused" : ""}>
            {canCreate && <input type="checkbox" className="result-tick" aria-label={`Tick ${hit.name ?? "this candidate"}`}
              checked={ticked.has(hit.candidate_id)} onChange={(event) => tick([hit], event.target.checked)} />}
            <Avatar name={hit.name ?? "Candidate"}/>
            <div className="result-main">
              <Link to={`/candidates/${hit.candidate_id}`}>
                {hit.name ?? "Unnamed candidate"}
              </Link>
              <span className="muted">
                {[
                  [hit.current_title, hit.current_company].filter(Boolean).join(" at ") ||
                    hit.headline || hit.email,
                  hit.city,
                ].filter(Boolean).join(" · ")}
              </span>
              <TagChips tags={hit.tags} />
            </div>
            <div className="result-skills">
              {hit.skills.slice(0, SKILLS_SHOWN).map((skill) => (
                <span key={skill} className="skill-chip">{skill}</span>
              ))}
              {hit.skills.length > SKILLS_SHOWN && (
                <span className="muted" title={hit.skills.slice(SKILLS_SHOWN).join(", ")}>
                  +{hit.skills.length - SKILLS_SHOWN}
                </span>
              )}
            </div>
            <div className="result-side">
              <span className={hit.active_applications ? "result-apps" : "result-apps muted"}>
                {hit.active_applications
                  ? `${hit.active_applications} active application${hit.active_applications === 1 ? "" : "s"}`
                  : "No active applications"}
              </span>
              <span className="muted">{relative(hit.last_activity_at)}</span>
              {hit.unreviewed > 0 && (
                <span className="unchecked review-pill">{hit.unreviewed} to review</span>
              )}
            </div>
          </li>
        ))}

      </ul>}
      {/* Only when there is nothing on screen yet. A new search keeps the last
          results up, marked aria-busy, rather than replacing a page someone is
          reading with grey blocks. */}
      {busy && hits.length === 0 && !error && <Skeleton label="Searching candidates…" shape="rows" count={6} />}
      {!busy && !error && hits.length === 0 && <EmptyState icon="people" title={narrowed ? "No matching candidates" : "Get to know your next hire"} description={narrowed ? "Try a different search or clear your filters." : "Add someone you’ve met, or import your existing candidate list."}>{narrowed ? <button className="secondary" onClick={clearAll}>Clear filters</button> : canCreate && <Link className="button" to="/candidates/new">Add your first candidate</Link>}</EmptyState>}
      <div className="directory-footer">
        <span>
          {busy ? "Updating results…"
            : total > PAGE ? `${offset + 1}–${Math.min(offset + PAGE, total)} of ${countLabel(total, capped)} candidates`
            : `${countLabel(total, capped)} candidate${total === 1 && !capped ? "" : "s"}`}
          <span className="footer-hint"> · Use ↑ ↓ in search, then Enter to open a profile</span>
        </span>
        {total > PAGE && (
          <span className="pager">
            <button
              type="button"
              className="secondary"
              disabled={offset === 0 || busy}
              onClick={() => setParams({ ...filters(query.trim(), unreviewedOnly), offset: String(Math.max(offset - PAGE, 0)) })}
            >
              Previous
            </button>
            <button
              type="button"
              className="secondary"
              disabled={offset + PAGE >= total || busy}
              onClick={() => setParams({ ...filters(query.trim(), unreviewedOnly), offset: String(offset + PAGE) })}
            >
              Next
            </button>
          </span>
        )}
      </div>
      </section>
    </div>
  );
}

/**
 * Adding someone sourced outside the careers site.
 *
 * The resume is required, so nobody is added without the document the rest of
 * the profile is checked against. It is attached after the record exists,
 * because the parser writes its findings against a candidate; so a failure
 * there costs the file, never the person, and the form says which happened.
 *
 * Everything the person record holds is on this form, so a recruiter with the
 * details in front of them enters them once instead of creating a name and
 * going back to fill in the rest.
 */
export function NewCandidatePage() {
  const navigate = useNavigate();
  const [options, setOptions] = useState<CandidateOptions | null>(null);
  const [firstName, setFirstName] = useState("");
  const [lastName, setLastName] = useState("");
  const [email, setEmail] = useState("");
  const [phone, setPhone] = useState("");
  const [sourceId, setSourceId] = useState("");
  const [preferredName, setPreferredName] = useState("");
  const [headline, setHeadline] = useState("");
  const [currentTitle, setCurrentTitle] = useState("");
  const [currentCompany, setCurrentCompany] = useState("");
  const [city, setCity] = useState("");
  const [region, setRegion] = useState("");
  const [countryCode, setCountryCode] = useState("");
  const [linkedin, setLinkedin] = useState("");
  const [github, setGithub] = useState("");
  const [resume, setResume] = useState<File | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [resumeError, setResumeError] = useState<string | null>(null);
  const [duplicateId, setDuplicateId] = useState<string | null>(null);
  const submitting = useRef(false);
  const [busy, setBusy] = useState(false);
  const [stage, setStage] = useState("");
  // Set once the record exists. From here on the form must not create a second
  // one, so a retry attaches the resume to the person already added.
  const [created, setCreated] = useState<{ id: string; name: string } | null>(null);

  useEffect(() => {
    api.candidateOptions().then(setOptions).catch(() => setOptions(null));
  }, []);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (submitting.current) return;
    submitting.current = true;
    try {
      await saveCandidate();
    } finally {
      submitting.current = false;
    }
  }

  async function saveCandidate() {
    setBusy(true);
    setError(null);
    setResumeError(null);
    setDuplicateId(null);

    if (!resume) {
      // The form error, not the resume one: that sentence goes on to offer the
      // profile and a retry, and at this point there is neither.
      setError("A resume is needed to add a candidate here.");
      setBusy(false);
      return;
    }

    let person = created;
    if (!person) {
      try {
        setStage("Adding them…");
        const result = await api.createCandidate({
          first_name: firstName.trim(),
          last_name: lastName.trim(),
          email: email.trim(),
          phone: phone.trim() || null,
          source_id: sourceId || null,
          preferred_name: preferredName.trim() || null,
          headline: headline.trim() || null,
          current_title: currentTitle.trim() || null,
          current_company: currentCompany.trim() || null,
          city: city.trim() || null,
          region: region.trim() || null,
          country_code: countryCode.trim().toUpperCase() || null,
          linkedin_url: linkedin.trim() || null,
          github_url: github.trim() || null,
        });
        person = { id: result.candidate.id, name: firstName.trim() || "The candidate" };
        setCreated(person);
      } catch (caught) {
        setError(caught instanceof ApiError ? caught.message : "Could not add them.");
        if (caught instanceof ApiError && caught.code === "duplicate_email"
          && typeof caught.details?.candidate_id === "string") {
          setDuplicateId(caught.details.candidate_id);
        }
        setBusy(false);
        setStage("");
        return;
      }
    }

    // The record exists now. A resume that will not attach is worth saying out
    // loud, but it is not a reason to strand the recruiter on this form.
    try {
      setStage("Reading the resume…");
      const result = await api.uploadResume(person.id, resume);
      // succeeded, partial or failed. A partial read still fills rows, and
      // the profile shows what came from the parser, so only failed is a
      // failure. This matches how the careers site reads the same status.
      if (result.status === "failed") {
        setResumeError(
          result.error
            ? `The resume was stored but could not be read: ${result.error}`
            : "The resume was stored but could not be read.",
        );
        setBusy(false);
        setStage("");
        return;
      }
    } catch (caught) {
      setResumeError(
        caught instanceof ApiError ? caught.message : "The resume could not be attached.",
      );
      setBusy(false);
      setStage("");
      return;
    }
    navigate(`/candidates/${person.id}`);
  }

  return (
    <div className="jobs narrow">
      <Link className="back-link" to="/candidates"><Icon name="back" size={16}/>All candidates</Link>
      <PageHeading title="Add a candidate" description="Someone found outside the careers site. Attach their resume and it is read for you; anything can be corrected on their profile later."/>

      <form className="apply form-card" onSubmit={submit}>
        <fieldset disabled={busy}>
          <legend>Resume</legend>
          <label htmlFor="resume">Attach a resume</label>
          <input
            id="resume"
            type="file"
            // Announced as required, but enforced in submit() rather than by the
            // required attribute: the browser would refuse the submit itself and
            // the clearer refusal below would never be reachable.
            aria-required="true"
            accept=".pdf,.docx,.txt,application/pdf,text/plain,application/vnd.openxmlformats-officedocument.wordprocessingml.document"
            onChange={(event) => {
              setResume(event.target.files?.[0] ?? null);
              setResumeError(null);
            }}
          />
          <p className="hint">
            PDF, DOCX or plain text. Work history, education, skills and links are read
            from it and arrive on the profile marked as the parser&apos;s reading, for you
            to check. Nothing is taken as confirmed.
          </p>
        </fieldset>

        <fieldset disabled={busy || !!created}>
          <legend>Who they are</legend>
          <div className="pair">
            <div>
              <label htmlFor="first">First name</label>
              <input
                id="first"
                required
                autoFocus
                value={firstName}
                onChange={(event) => setFirstName(event.target.value)}
              />
            </div>
            <div>
              <label htmlFor="last">Last name</label>
              <input
                id="last"
                required
                value={lastName}
                onChange={(event) => setLastName(event.target.value)}
              />
            </div>
          </div>

          <label htmlFor="preferred">Preferred name (optional)</label>
          <input
            id="preferred"
            value={preferredName}
            onChange={(event) => setPreferredName(event.target.value)}
          />

          <label htmlFor="headline">Headline (optional)</label>
          <input
            id="headline"
            maxLength={300}
            placeholder="How they would describe themselves in a line"
            value={headline}
            onChange={(event) => setHeadline(event.target.value)}
          />
        </fieldset>

        <fieldset disabled={busy || !!created}>
          <legend>How to reach them</legend>
          <label htmlFor="email">Email ID</label>
          <input
            id="email"
            type="email"
            required
            value={email}
            onChange={(event) => setEmail(event.target.value)}
          />

          <label htmlFor="phone">Contact number (optional)</label>
          <input id="phone" value={phone} onChange={(event) => setPhone(event.target.value)} />
        </fieldset>

        <fieldset disabled={busy || !!created}>
          <legend>Where to find them</legend>
          <div className="pair">
            <div>
              <label htmlFor="linkedin">LinkedIn (optional)</label>
              <input
                id="linkedin"
                value={linkedin}
                placeholder="linkedin.com/in/name"
                onChange={(event) => setLinkedin(event.target.value)}
              />
            </div>
            <div>
              <label htmlFor="github">GitHub (optional)</label>
              <input
                id="github"
                value={github}
                placeholder="github.com/name"
                onChange={(event) => setGithub(event.target.value)}
              />
            </div>
          </div>
          <p className="hint">
            Leave either blank and it will be taken from the resume if it is there.
            Anything typed here is kept, even if the resume says otherwise.
          </p>
        </fieldset>

        <fieldset disabled={busy || !!created}>
          <legend>Where they are now</legend>
          <div className="pair">
            <div>
              <label htmlFor="title">Current title (optional)</label>
              <input
                id="title"
                value={currentTitle}
                onChange={(event) => setCurrentTitle(event.target.value)}
              />
            </div>
            <div>
              <label htmlFor="company">Current company (optional)</label>
              <input
                id="company"
                value={currentCompany}
                onChange={(event) => setCurrentCompany(event.target.value)}
              />
            </div>
          </div>

          <div className="pair">
            <div>
              <label htmlFor="city">City (optional)</label>
              <input id="city" value={city} onChange={(event) => setCity(event.target.value)} />
            </div>
            <div>
              <label htmlFor="region">Region (optional)</label>
              <input
                id="region"
                value={region}
                onChange={(event) => setRegion(event.target.value)}
              />
            </div>
          </div>

          <label htmlFor="country">Country (optional)</label>
          <input
            id="country"
            maxLength={2}
            placeholder="GB"
            className="mono country-input"
            value={countryCode}
            onChange={(event) => setCountryCode(event.target.value.toUpperCase())}
          />
          <p className="hint">Two letters, as in GB or IN.</p>
        </fieldset>

        <fieldset disabled={busy || !!created}>
          <legend>Where they came from</legend>
          <label htmlFor="source">Source</label>
          <select id="source" value={sourceId} onChange={(event) => setSourceId(event.target.value)}>
            <option value="">Not set</option>
            {(options?.sources ?? []).map((row) => (
              <option key={row.id} value={row.id}>
                {row.name}
              </option>
            ))}
          </select>
        </fieldset>

        {error && <p className="error" role="alert">{error}</p>}
        {duplicateId && <p><Link to={`/candidates/${encodeURIComponent(duplicateId)}`}>Open the existing candidate</Link></p>}
        {resumeError && (
          <p className="error" role="alert">
            {created ? `${created.name} was added. ` : ""}{resumeError} Try again, or open
            the profile and attach it there. Personal details are already saved; edit them on the profile.
          </p>
        )}

        <div className="form-actions">
          <button type="submit" disabled={busy}>
            {busy
              ? stage || "Adding…"
              : created
                ? "Attach the resume"
                : "Add candidate and read the resume"}
          </button>
          {created && (
            <Link className="button secondary" to={`/candidates/${created.id}`}>
              Open the profile without the resume
            </Link>
          )}
        </div>
      </form>
    </div>
  );
}
