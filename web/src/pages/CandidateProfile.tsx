/**
 * One candidate.
 *
 * The screen exists to make the provenance visible. Every extracted value is
 * marked until a person agrees with it, the count of unreviewed values is the
 * first thing on the page, and accepting them is one action.
 *
 * That is the answer to two of the research findings at once. The candidate did
 * not retype their resume, and nobody downstream is asked to trust a machine's
 * reading of it without being told that is what they are looking at.
 */

import { AgencySubmissionsCard } from "./Agencies";
import { useCallback, useEffect, useState } from "react";
import {
  api,
  errorMessage,
  type EducationRow,
  type ExperienceRow,
  type MessageRow,
  type NoteRow,
  type Profile,
} from "../api/client";
import { InterviewsSection } from "../components/Interviews";
import { ApplicationWorkflows } from "../components/ApplicationWorkflows";
import { ProfileManagement } from "../components/ProfileManagement";
import { Link, useNavigate, useSearchParams } from "react-router";
import { Avatar, ConfirmRemove, ErrorState, Icon, MoreMenu, Skeleton } from "../components/ui";
import { browseBackLabel, browseDetail, browseListUrl, countLabel, useCandidateBrowse } from "../candidateBrowse";
import { Source } from "../components/Source";
import { CandidateActivity } from "../components/CandidateActivity";
import { DuplicateNotice } from "../components/CandidateDuplicates";
import { ConsentPanel } from "../components/ConsentPanel";
import { useAuth } from "../auth";
import { CorrespondenceSection } from "../components/Correspondence";
import { TextMessages } from "../components/TextMessages";
import { ApplicationAnswers } from "../components/ApplicationQuestions";
import { DocumentRequestsCard, PortalLinkButton } from "../components/CandidatePortal";
import { CandidatePoolsCard } from "./TalentPools";
import { CandidateTags } from "../components/CandidateTags";
import { NoteComposer, NoteText } from "../components/Notes";
import { OutreachCard } from "../components/Outreach";
import { DocumentViewer, VIEWABLE } from "../components/DocumentViewer";
import { formatDate, formatDateTime } from "../dates";
import { ScreeningWorkspace } from "../components/ScreeningWorkspace";
import { RevealIdentity, useBlindReview } from "../blind";
import { CustomFieldsCard } from "../components/CustomFields";
import { AiAssist } from "../components/AiAssist";
import { useLiveUpdates } from "../live";
import { safeHref } from "../safeHref";

const PARSE_STATUS: Record<string, string> = {
  succeeded: "Details were read from this resume.",
  partial: "Some details were read from this resume. Check them before relying on them.",
  failed: "This resume could not be read. Add the details by hand.",
};

function period(start: string | null, end: string | null, current: boolean): string {
  const year = (value: string | null) => (value ? value.slice(0, 4) : "?");
  if (!start && !end) return current ? "present" : "dates not stated";
  // A degree is often given with its end year only: "2015", not "? – 2015".
  if (!start) return current ? "present" : year(end);
  if (!end && !current) return `from ${year(start)}`;
  return `${year(start)} – ${current ? "present" : year(end)}`;
}

export function CandidateProfile({ candidateId }: { candidateId: string }) {
  const blind = useBlindReview();
  const [params, setParams] = useSearchParams();
  const tab = params.get("tab") ?? "overview";
  // Everyday workflows are tabs; editing and privacy open from the header.
  const sections = [["overview", "Overview"], ["screening", "Screening"], ["activity", "Activity"], ["applications", "Applications & offers"], ["interviews", "Interviews"], ["messages", "Messages"], ["notes", "Notes"]];
  const activeTab = [...sections.map(([key]) => key), "privacy", "edit"].includes(tab) ? tab : "overview";
  const openTab = (key: string) => setParams(previous => { const next = new URLSearchParams(previous); if (key === "overview") next.delete("tab"); else next.set("tab", key); return next; });
  const [notesError, setNotesError] = useState("");
  const [messagesError, setMessagesError] = useState("");
  const [profile, setProfile] = useState<Profile | null>(null);
  const [notes, setNotes] = useState<NoteRow[] | null>(null);
  const [messages, setMessages] = useState<MessageRow[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [editing, setEditing] = useState<string | null>(null);
  const [viewing, setViewing] = useState<Profile["documents"][number] | null>(null);
  const [busy, setBusy] = useState(false);
  const { identity } = useAuth();
  // Candidate-specific capabilities include the caller's job assignments.
  const canEdit = profile?.can_edit === true && !!identity && ["owner", "admin", "recruiter", "hiring_manager"].includes(identity.role);
  const navigate = useNavigate();
  const browse = useCandidateBrowse(candidateId);
  const [stepping, setStepping] = useState(false);
  // Stay on the same tab while moving between people, so a reviewer reading
  // resumes (or messages) reads the next person's straight away.
  const go = useCallback(async (direction: "previous" | "next") => {
    if (stepping) return;
    setStepping(true);
    try {
      const id = await browse[direction]();
      if (id) { const next = new URLSearchParams(); if (tab !== "overview") next.set("tab", tab); if (params.get("job")) next.set("job", params.get("job")!); navigate(`/candidates/${id}${next.size ? `?${next}` : ""}`); }
    } catch (caught) {
      setError(errorMessage(caught, "Could not load the next candidate. Try again."));
    } finally {
      setStepping(false);
    }
  }, [browse, navigate, stepping, tab, params]);

  useEffect(() => {
    function shortcut(event: KeyboardEvent) {
      const target = event.target as HTMLElement | null;
      if (event.defaultPrevented || event.metaKey || event.ctrlKey || event.altKey || document.querySelector('[role="dialog"], [aria-modal="true"]') || target?.closest("input, textarea, select, [contenteditable], .more-menu[open]")) return;
      if (event.key === "j") void go("next");
      if (event.key === "k") void go("previous");
    }
    window.addEventListener("keydown", shortcut);
    return () => window.removeEventListener("keydown", shortcut);
  }, [go]);

  const load = useCallback(async () => {
    try {
      setError(null);
      setProfile(await api.profile(candidateId));
    } catch (caught) {
      setError(errorMessage(caught, "Could not load the profile."));
    }
  }, [candidateId]);
  useLiveUpdates((event) => event.candidate === candidateId, () => void load());

  const loadNotes = useCallback(async () => {
    try {
      setNotesError("");
      setNotes(await api.notes(candidateId));
    } catch {
      setNotesError("Could not load candidate notes.");
    }
  }, [candidateId]);

  const loadMessages = useCallback(async () => {
    try {
      setMessagesError("");
      setMessages(await api.messages(candidateId));
    } catch {
      setMessagesError("Could not load candidate messages.");
    }
  }, [candidateId]);

  useEffect(() => {
    void load();
    void loadNotes();
    void loadMessages();
  }, [load, loadNotes, loadMessages]);

  async function act(work: () => Promise<Profile>) {
    setBusy(true);
    setError(null);
    try {
      setProfile(await work());
      setEditing(null);
    } catch (caught) {
      setError(errorMessage(caught, "That did not save."));
    } finally {
      setBusy(false);
    }
  }

  if (error && !profile) return <div className="page"><ErrorState message={error} onRetry={() => void load()}/></div>;
  if (!profile) return <Skeleton label="Loading candidate profile…" shape="rows" count={3}/>;

  const person = profile.candidate;
  const name =
    [person.preferred_name ?? person.first_name, person.last_name].filter(Boolean).join(" ") ||
    "Unnamed candidate";

  const linkLabel = (kind: string) => ({ linkedin: "LinkedIn", github: "GitHub", portfolio: "Portfolio", website: "Website" } as Record<string, string>)[kind.toLowerCase()] ?? kind;
  const nothingOnResume = !profile.work_experience.length && !profile.education.length && !profile.skills.length;

  return (
    <div className={`profile${activeTab === "screening" ? " screening-profile" : ""}`}>
      <nav className="browse-bar" aria-label="Move between candidates">
        <Link className="back-link" to={browseListUrl(browse.list, browse.position)}><Icon name="back" size={16}/>{browseBackLabel(browse.list)}</Link>
        {browse.position !== null && browse.list && (
          <div className="browse-steps">
            <button type="button" className="secondary" disabled={stepping || browse.position <= 1} onClick={() => void go("previous")}
              title="Previous candidate (K)"><Icon name="back" size={16}/>Previous</button>
            <span className="browse-count">{browse.position} of {countLabel(browse.list.total, browse.list.kind !== "fixed" && browse.list.capped)}
              {browseDetail(browse.list) && <span className="muted"> · {browseDetail(browse.list)}</span>}</span>
            <button type="button" className="secondary" disabled={stepping || browse.position >= browse.list.total} onClick={() => void go("next")}
              title="Next candidate (J)">Next<Icon name="arrow" size={16}/></button>
          </div>
        )}
      </nav>

      {/* Who this is, how to reach them, and where they are in hiring: the same on every tab. */}
      <section className="profile-card">
        <header className="profile-head">
          <Avatar name={blind.hidden(candidateId) ? "?" : name} large/>
          <div className="grow">
            <h1>{blind.name(candidateId, name)}</h1>
            {/* Nothing to say is said by saying nothing. */}
            {!blind.hidden(candidateId) && (person.current_title || person.current_company || person.city) && <p className="muted">
              {[[person.current_title, person.current_company].filter(Boolean).join(" at "), person.city].filter(Boolean).join(" · ")}
            </p>}
            <RevealIdentity candidateId={candidateId} />
            {!blind.hidden(candidateId) && (!!profile.emails.length || !!profile.phones.length || !!profile.links.length) && (
              <ul className="contact-chips" aria-label="Contact">
                {profile.emails.map((row) => (
                  <li key={row.email}>
                    <Icon name="mail" size={16}/>{row.email}
                    {row.verified_at && (
                      <span className="muted" title={`Verified ${formatDate(row.verified_at)}`}>
                        {" "}· verified
                      </span>
                    )}
                  </li>
                ))}
                {profile.phones.map((row) => <li key={row.phone}>{row.phone}</li>)}
                {profile.links.map((row) => (
                  <li key={row.url}>
                    <Icon name="globe" size={16}/>
                    <a href={safeHref(row.url)} target="_blank" rel="noreferrer noopener">{linkLabel(row.kind)}</a>
                  </li>
                ))}
              </ul>
            )}
            <CandidateTags candidateId={candidateId} canEdit={canEdit && !person.redacted_at} />
          </div>
          <div className="profile-actions">
            {canEdit && profile.applications.some(row => row.status === "active") && activeTab !== "screening" && <button type="button" onClick={() => openTab("screening")}>Review application</button>}
            {profile.can_message && profile.emails.length > 0 && activeTab !== "messages" && <button type="button" className="secondary" onClick={() => openTab("messages")}>Message</button>}
            {/* Interviewers read a profile; they do not change it. */}
            {canEdit && <button type="button" className="secondary" aria-pressed={activeTab === "edit"} onClick={() => openTab("edit")}>Edit profile</button>}
            <MoreMenu>
              <button type="button" data-closes-menu onClick={() => openTab("privacy")}>Privacy and consent</button>
              {canEdit && !person.redacted_at && <PortalLinkButton candidateId={candidateId} />}
            </MoreMenu>
          </div>
        </header>

        {!!profile.applications.length && (
          <div className="profile-stages">
            <span className="profile-stages-label">Applied to</span>
            {profile.applications.map((row) => (
              <Link key={row.application_id} className="stage-pill" to={`/jobs/${row.job_id}`}
                title={`${row.job_reference} · applied ${formatDate(row.applied_at)}`}>
                <strong>{row.job_title}</strong>
                <span>{row.status === "active" ? row.stage_name ?? "Active" : standing(row)}</span>
              </Link>
            ))}
          </div>
        )}

        {profile.unconfirmed > 0 && (
          <div className="review-banner">
            <span>
              <strong>{profile.unconfirmed}</strong> value
              {profile.unconfirmed === 1 ? "" : "s"} extracted from the resume that nobody
              has checked. Review the details below before confirming.
            </span>
            {canEdit && <button type="button" disabled={busy} onClick={() => act(() => api.confirmAll(candidateId))}>
              Confirm reviewed details
            </button>}
          </div>
        )}
      </section>

      {error && <p className="error" role="alert">{error}</p>}
      {/* Merging is administrators' work, so only they are told of a likely twin. */}
      {(identity?.role === "owner" || identity?.role === "admin") && !person.redacted_at && <DuplicateNotice candidateId={candidateId} />}
      {person.redacted_at && <p role="status" className="error">This person's personal data was erased on {formatDate(person.redacted_at)}. The record that remains shows only what happened, not who it happened to.</p>}

      <div className="profile-layout">
      <div className="profile-main">
      <nav className="profile-tabs filter-tabs" aria-label="Candidate sections">{sections.map(([key, label]) => <button key={key} aria-pressed={activeTab === key} className={activeTab === key ? "active" : ""} onClick={() => openTab(key!)}>{label}</button>)}</nav>
      {(activeTab === "edit" || activeTab === "privacy") && (
        <button type="button" className="link profile-back" onClick={() => openTab("overview")}><Icon name="back" size={16}/>Back to overview</button>
      )}

      <div hidden={activeTab !== "overview"} className="profile-panel">
        {nothingOnResume && <section className="card">
          <h2>Background</h2>
          <p className="muted">No experience, education or skills recorded yet.</p>
          <button type="button" className="secondary" onClick={() => openTab("edit")}>Add details</button>
        </section>}

        {!!profile.work_experience.length && <section className="card">
          <h2>Experience</h2>
          {profile.work_experience.map((row) =>
            editing === row.id ? (
              <ExperienceEditor
                key={row.id}
                row={row}
                busy={busy}
                onCancel={() => setEditing(null)}
                onSave={(patch) =>
                  act(() => api.amendExperience(candidateId, row.id, patch))
                }
              />
            ) : (
              <article key={row.id} className="entry">
                <div className="entry-head">
                  <strong>{row.title ?? "Role not stated"}</strong>
                  <Source source={row.source} confirmedAt={row.confirmed_at} />
                </div>
                <span className="muted">
                  {row.company} · {period(row.start_date, row.end_date, row.is_current)}
                </span>
                {row.description && <p className="description">{row.description}</p>}
                {canEdit && <div className="entry-actions">
                  <button type="button" className="link" onClick={() => setEditing(row.id)}>
                    Correct
                  </button>
                  {row.source === "parsed" && !row.confirmed_at && (
                    <button
                      type="button"
                      className="link"
                      disabled={busy}
                      onClick={() => act(() => api.amendExperience(candidateId, row.id, {}))}
                    >
                      Looks right
                    </button>
                  )}
                  <ConfirmRemove what={`experience at ${row.company}`} busy={busy}
                    onConfirm={() => void act(() => api.deleteProfileRow(candidateId, "experience", row.id))} />
                </div>}
              </article>
            ),
          )}
        </section>}

        {!!profile.education.length && <section className="card">
          <h2>Education</h2>
          {profile.education.map((row) =>
            editing === row.id ? (
              <EducationEditor
                key={row.id}
                row={row}
                busy={busy}
                onCancel={() => setEditing(null)}
                onSave={(patch) => act(() => api.amendEducation(candidateId, row.id, patch))}
              />
            ) : (
              <article key={row.id} className="entry">
                <div className="entry-head">
                  <strong>{row.institution}</strong>
                  <Source source={row.source} confirmedAt={row.confirmed_at} />
                </div>
                <span className="muted">
                  {[row.degree, row.field_of_study].filter(Boolean).join(", ") || "—"} ·{" "}
                  {period(row.start_date, row.end_date, false)}
                </span>
                {canEdit && <div className="entry-actions">
                  <button type="button" className="link" onClick={() => setEditing(row.id)}>
                    Correct
                  </button>
                  {row.source === "parsed" && !row.confirmed_at && (
                    <button
                      type="button"
                      className="link"
                      disabled={busy}
                      onClick={() => act(() => api.amendEducation(candidateId, row.id, {}))}
                    >
                      Looks right
                    </button>
                  )}
                  <ConfirmRemove what={`education at ${row.institution}`} busy={busy}
                    onConfirm={() => void act(() => api.deleteProfileRow(candidateId, "education", row.id))} />
                </div>}
              </article>
            ),
          )}
        </section>}

        {!!profile.skills.length && <section className="card">
          <h2>Skills</h2>
          <ul className="skills">
            {profile.skills.map((row) =>
              editing === row.id ? (
                <li key={row.id} className="skill-editing">
                  <SkillEditor
                    name={row.name}
                    busy={busy}
                    onCancel={() => setEditing(null)}
                    onSave={(name) => act(() => api.amendSkill(candidateId, row.id, { name }))}
                    onRemove={() => act(() => api.deleteProfileRow(candidateId, "skills", row.id))}
                  />
                </li>
              ) : (
                <li key={row.id} className={row.confirmed_at ? "" : "unreviewed-chip"}>
                  {canEdit ? (
                    <button type="button" className="skill-name" title="Correct this skill"
                      onClick={() => setEditing(row.id)}>{row.name}</button>
                  ) : row.name}
                  {canEdit && row.source === "parsed" && !row.confirmed_at && (
                    <button type="button" className="skill-confirm" disabled={busy}
                      aria-label={`${row.name} looks right`} title="Looks right"
                      onClick={() => act(() => api.amendSkill(candidateId, row.id, {}))}><Icon name="check" size={16}/></button>
                  )}
                </li>
              ),
            )}
          </ul>
          {canEdit && profile.skills.some((row) => row.source === "parsed" && !row.confirmed_at) && (
            <p className="hint">Highlighted skills came from the resume. Tick the ones that are right, or select one to correct or remove it.</p>
          )}
        </section>}
      </div>
      {activeTab === "screening" && <ScreeningWorkspace key={candidateId} profile={profile} initialJob={params.get("job") ?? undefined} onChanged={async () => { await Promise.all([load(), loadMessages()]); }} />}
      <div hidden={activeTab !== "edit"}><ProfileManagement key={candidateId} profile={profile} onChanged={load} /></div>
      {activeTab === "applications" && <CustomFieldsCard key={`fields-${candidateId}`} entity="candidate" id={candidateId} canEdit={canEdit} />}
      {activeTab !== "screening" && <div hidden={activeTab !== "applications"}><ApplicationWorkflows key={`applications-${candidateId}`} profile={profile} onChanged={async () => { await Promise.all([load(), loadMessages()]); }} /></div>}
      {activeTab === "activity" && <CandidateActivity key={`activity-${candidateId}`} candidateId={candidateId} onOpenTab={openTab} />}
      <div hidden={activeTab !== "interviews"}><InterviewsSection applications={profile.applications} /></div>
      <div hidden={activeTab !== "messages"}>
      {messagesError && <ErrorState message={messagesError} onRetry={() => void loadMessages()}/>}

      <CorrespondenceSection
        candidateId={candidateId}
        messages={messages ?? (messagesError ? [] : null)}
        defaultTo={profile.emails.find((e) => e.is_primary)?.email ?? profile.emails[0]?.email ?? ""}
        onSent={loadMessages}
        about={{
          candidate_first_name: person.preferred_name || person.first_name || "there",
          candidate_name: [person.preferred_name || person.first_name, person.last_name].filter(Boolean).join(" "),
          job_title: (profile.applications.find((row) => ["active", "on_hold"].includes(row.status)) ?? profile.applications[0])?.job_title ?? "",
        }}
        stageKind={profile.applications.find((row) => ["active", "on_hold"].includes(row.status))?.stage_kind ?? null}
        canSend={profile.can_message}
      />
      <TextMessages key={`texts-${candidateId}`} candidateId={candidateId} />
      {profile.can_message && <AiAssist ask={{ purpose: "candidate_email", candidate_id: candidateId, email_purpose: "follow_up" }} />}

      </div><div hidden={activeTab !== "notes"}>
      {notesError && <ErrorState message={notesError} onRetry={() => void loadNotes()}/>}
      <NotesSection candidateId={candidateId} notes={notes ?? (notesError ? [] : null)} onAdded={loadNotes} />
      </div>
      {activeTab === "privacy" && <ConsentPanel key={`consent-${candidateId}`} candidateId={candidateId}
        canEdit={canEdit} />}
      </div>

      {/* Reference details that stay put while the tabs change. */}
      {activeTab !== "screening" && <aside className="profile-side" aria-label="Candidate details">
        {/* Where they applied is already in the header and the Applications tab;
            what they answered when applying is only here. */}
        {profile.applications.some((row) => (row.answers ?? []).length > 0) && (
          <section className="card side-card">
            <h2>Answers</h2>
            <ul className="side-list">
              {profile.applications.filter((row) => (row.answers ?? []).length > 0).map((row) => (
                <li key={row.application_id}>
                  <Link to={`/jobs/${row.job_id}`}>{row.job_title}</Link>
                  <ApplicationAnswers answers={row.answers ?? []} />
                </li>
              ))}
            </ul>
          </section>
        )}

        <section className="card side-card">
          <h2>Documents</h2>
          {!profile.documents.length && <p className="muted">No documents yet.</p>}
          <ul className="side-list">
            {profile.documents.map((row) => (
              <li key={row.id}>
                {VIEWABLE.has(row.mime_type)
                  ? <span className="document-line">
                      <button type="button" className="link" onClick={() => setViewing(row)}>{row.filename}</button>
                      <a className="muted" href={api.documentDownloadUrl(candidateId, row.id)} aria-label={`Download ${row.filename}`}>Download</a>
                    </span>
                  : <a href={api.documentDownloadUrl(candidateId, row.id)}>{row.filename}</a>}
                <span className="muted">{capitalise(row.kind.replace(/_/g, " "))} · {formatDate(row.uploaded_at)}{row.from_candidate ? " · sent by the candidate" : ""}</span>
                {/* A referral's resume arrives unread (0047): reading it fills in the profile. */}
                {canEdit && row.kind === "resume" && !row.is_read && !person.redacted_at && <span className="document-read">
                  <span className="muted">Not read into the profile yet.</span>
                  <button type="button" className="link" disabled={busy}
                    onClick={() => void act(async () => (await api.readStoredResume(candidateId, row.id)).profile)}>
                    Read into profile
                  </button>
                </span>}
              </li>
            ))}
          </ul>
          {viewing && <DocumentViewer url={api.documentDownloadUrl(candidateId, viewing.id)} filename={viewing.filename}
            mimeType={viewing.mime_type} onClose={() => setViewing(null)} />}
          {profile.latest_parse && (
            // In plain words; which reader did it, and its version, is on hover for whoever audits it.
            <p className="muted parse-note"
              title={`${profile.latest_parse.parser_name}@${profile.latest_parse.parser_version}${profile.latest_parse.from_model ? ", a registered AI system" : ", read locally"}`}>
              {PARSE_STATUS[profile.latest_parse.status] ?? profile.latest_parse.status}
            </p>
          )}
          <DocumentRequestsCard candidateId={candidateId} embedded canAsk={canEdit} />
        </section>

        {/* Pools are for the roles that can manage them; asking as anyone else is a 403. */}
        {!!identity && ["owner", "admin", "recruiter"].includes(identity.role) && <CandidatePoolsCard candidateId={candidateId} />}
        {!person.redacted_at && <OutreachCard candidateId={candidateId} />}

        {!person.redacted_at && <AgencySubmissionsCard candidateId={candidateId} />}
        {!!profile.referrals?.length && <section className="card side-card">
          <h2>Referred by</h2>
          <ul className="side-list referrals">
            {profile.referrals.map((row) => (
              <li key={row.id}>
                <strong>{row.referred_by_name ?? "A former member"}</strong>
                <span className="muted">
                  {row.job_title ?? "a role you cannot view"}
                  {row.relationship ? ` · ${row.relationship}` : ""}
                  {" "}· {formatDate(row.submitted_at)}
                </span>
                {row.note && <p className="description">“{row.note}”</p>}
                {!row.candidate_agreed && <p className="hint">Recorded before referrers confirmed the person agreed.</p>}
              </li>
            ))}
          </ul>
        </section>}
      </aside>}
      </div>
    </div>
  );
}

const capitalise = (text: string) => text.charAt(0).toUpperCase() + text.slice(1);

/** Where an application stands, as a person would say it: "In Interview", "Hired". */
export function standing(row: { status: string; stage_name: string | null }): string {
  switch (row.status) {
    case "active": return row.stage_name ? `In ${row.stage_name}` : "Active";
    case "on_hold": return row.stage_name ? `On hold in ${row.stage_name}` : "On hold";
    case "hired": return "Hired";
    case "rejected": return row.stage_name ? `Rejected at ${row.stage_name}` : "Rejected";
    case "withdrawn": return "Withdrew";
    default: return capitalise(row.status.replace(/_/g, " "));
  }
}

/** "just now", "3 hours ago", "yesterday"; past a week, the date itself. */
export function timeAgo(iso: string, now = new Date()): string {
  const minutes = Math.floor((now.getTime() - new Date(iso).getTime()) / 60_000);
  if (minutes < 1) return "just now";
  if (minutes < 60) return `${minutes} minute${minutes === 1 ? "" : "s"} ago`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours} hour${hours === 1 ? "" : "s"} ago`;
  const days = Math.floor(hours / 24);
  if (days === 1) return "yesterday";
  if (days < 7) return `${days} days ago`;
  return formatDate(iso);
}

function NotesSection({
  candidateId,
  notes,
  onAdded,
}: {
  candidateId: string;
  notes: NoteRow[] | null;
  onAdded: () => Promise<void>;
}) {
  return (
    <section className="card notes-card">
      <h2>Notes</h2>
      <AiAssist ask={{ purpose: "notes_summary", candidate_id: candidateId }} />

      <NoteComposer candidateId={candidateId} onAdded={onAdded} />

      {notes === null && <Skeleton label="Loading notes…" shape="text" count={3} />}
      {notes !== null && notes.length === 0 && <p className="muted">No notes yet.</p>}
      <ul className="note-list">
        {(notes ?? []).map((note) => (
          <li key={note.id} className="note">
            <Avatar name={note.author_name ?? "Someone"} />
            <div className="note-body">
              <div className="note-meta">
                <strong>{note.author_name ?? "Someone"}</strong>
                <time dateTime={note.created_at} title={formatDateTime(note.created_at)}>
                  {timeAgo(note.created_at)}
                </time>
                {/* RLS only ever returns a private note to its own author, so
                    seeing one here means it is mine. */}
                {note.visibility === "private" && <span className="note-private" title="Only you can see this note">Private</span>}
                {note.visibility === "restricted" && <span className="note-private"
                  title="Only its author and the people it mentions can see this note">Only those mentioned</span>}
                {note.edited_at && <span className="muted">edited</span>}
              </div>
              <NoteText note={note} />
            </div>
          </li>
        ))}
      </ul>
    </section>
  );
}

function ExperienceEditor({
  row,
  busy,
  onSave,
  onCancel,
}: {
  row: ExperienceRow;
  busy: boolean;
  onSave: (patch: Record<string, unknown>) => void;
  onCancel: () => void;
}) {
  const [company, setCompany] = useState(row.company);
  const [title, setTitle] = useState(row.title ?? "");

  return (
    <article className="entry editing">
      <label htmlFor={`company-${row.id}`}>Employer</label>
      <input
        id={`company-${row.id}`}
        value={company}
        autoFocus
        onChange={(event) => setCompany(event.target.value)}
      />
      <label htmlFor={`title-${row.id}`}>Title</label>
      <input
        id={`title-${row.id}`}
        value={title}
        onChange={(event) => setTitle(event.target.value)}
      />
      <div className="entry-actions">
        <button type="button" className="link" onClick={onCancel}>
          Cancel
        </button>
        <button
          type="button"
          disabled={busy || !company.trim()}
          onClick={() => onSave({ company: company.trim(), title: title.trim() || null })}
        >
          Save correction
        </button>
      </div>
    </article>
  );
}

function EducationEditor({
  row,
  busy,
  onSave,
  onCancel,
}: {
  row: EducationRow;
  busy: boolean;
  onSave: (patch: Record<string, unknown>) => void;
  onCancel: () => void;
}) {
  const [institution, setInstitution] = useState(row.institution);
  const [degree, setDegree] = useState(row.degree ?? "");
  const [field, setField] = useState(row.field_of_study ?? "");

  return (
    <article className="entry editing">
      <label htmlFor={`institution-${row.id}`}>Institution</label>
      <input id={`institution-${row.id}`} value={institution} autoFocus
        onChange={(event) => setInstitution(event.target.value)} />
      <label htmlFor={`degree-${row.id}`}>Degree</label>
      <input id={`degree-${row.id}`} value={degree} onChange={(event) => setDegree(event.target.value)} />
      <label htmlFor={`field-${row.id}`}>Field of study</label>
      <input id={`field-${row.id}`} value={field} onChange={(event) => setField(event.target.value)} />
      <div className="entry-actions">
        <button type="button" className="link" onClick={onCancel}>Cancel</button>
        <button
          type="button"
          disabled={busy || !institution.trim()}
          onClick={() => onSave({
            institution: institution.trim(),
            degree: degree.trim() || null,
            field_of_study: field.trim() || null,
          })}
        >
          Save correction
        </button>
      </div>
    </article>
  );
}

function SkillEditor({ name, busy, onSave, onCancel, onRemove }: {
  name: string;
  busy: boolean;
  onSave: (name: string) => void;
  onCancel: () => void;
  onRemove: () => void;
}) {
  const [value, setValue] = useState(name);
  return (
    <form className="skill-editor" onSubmit={(event) => {
      event.preventDefault();
      if (value.trim()) onSave(value.trim());
    }}>
      <input aria-label="Skill" value={value} autoFocus maxLength={200}
        onChange={(event) => setValue(event.target.value)}
        onKeyDown={(event) => { if (event.key === "Escape") onCancel(); }} />
      <button type="submit" disabled={busy || !value.trim()}>Save</button>
      <button type="button" className="link" onClick={onCancel}>Cancel</button>
      <ConfirmRemove what={`skill ${name}`} busy={busy} onConfirm={onRemove} />
    </form>
  );
}
