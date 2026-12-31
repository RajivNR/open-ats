import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useParams } from "react-router";
import { interviewNotesApi, type InterviewNote } from "../api/interviewNotes";
import { ApiError, errorMessage } from "../api/client";
import { useAuth } from "../auth";
import { InterviewRecorder } from "../components/InterviewRecorder";
import { fetchPanelQuestions, mine, type PanelQuestion } from "../components/PanelQuestions";
import { Icon, EmptyState, ErrorState, PageHeading } from "../components/ui";
import { useBlindReview } from "../blind";
import { AiAssist } from "../components/AiAssist";
import { safeHref } from "../safeHref";

type SaveState = "saved" | "unsaved" | "saving" | "error";

export function InterviewNotesPage() {
  const blind = useBlindReview();
  const { interviewId } = useParams();
  const { identity } = useAuth();
  const [interview, setInterview] = useState<InterviewNote | null>(null);
  const [content, setContent] = useState("");
  const [questions, setQuestions] = useState<PanelQuestion[]>([]);
  const [loadError, setLoadError] = useState("");
  const [loadStatus, setLoadStatus] = useState(0);
  const [questionError, setQuestionError] = useState(false);
  const [saveState, setSaveState] = useState<SaveState>("saved");
  const [saveError, setSaveError] = useState("");
  const latest = useRef("");
  const saved = useRef("");
  const saving = useRef<Promise<void> | null>(null);
  const activeId = useRef(interviewId);
  const loadedId = useRef<string | undefined>(undefined);
  const editor = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    if (!interviewId) return;
    activeId.current = interviewId;
    loadedId.current = undefined;
    let live = true;
    setInterview(null);
    setLoadError("");
    setLoadStatus(0);
    setQuestionError(false);
    interviewNotesApi.get(interviewId).then((row) => {
      if (!live) return;
      setInterview(row);
      setContent(row.content);
      latest.current = row.content;
      saved.current = row.content;
      loadedId.current = interviewId;
      setSaveState("saved");
    }).catch((caught) => {
      if (!live) return;
      setLoadStatus(caught instanceof ApiError ? caught.status : 0);
      setLoadError(errorMessage(caught, "Could not load your note."));
    });
    return () => { live = false; };
  }, [interviewId]);

  useEffect(() => {
    if (!interviewId || !identity?.user_id) return;
    let live = true;
    fetchPanelQuestions(interviewId).then((plan) => {
      if (live) setQuestions((plan.assigned ?? []).filter((q) => mine(q, identity.user_id)));
    }).catch(() => { if (live) setQuestionError(true); });
    return () => { live = false; };
  }, [interviewId, identity?.user_id]);

  const save = useCallback(async () => {
    if (!interviewId || !interview || latest.current === saved.current) return;
    if (saving.current) return saving.current;
    const id = interviewId;
    const task = (async () => {
      while (latest.current !== saved.current && activeId.current === id) {
        const value = latest.current;
        setSaveState("saving");
        try {
          const row = await interviewNotesApi.save(id, value);
          if (activeId.current !== id) return;
          saved.current = row.content;
          setInterview((current) => current ? { ...current, updated_at: row.updated_at } : current);
          setSaveError("");
        } catch (caught) {
          if (activeId.current !== id) return;
          setSaveState("error");
          setSaveError(errorMessage(caught, "Could not save your note."));
          return;
        }
      }
      if (activeId.current === id) setSaveState("saved");
    })();
    saving.current = task;
    try { await task; } finally { if (saving.current === task) saving.current = null; }
  }, [interviewId, interview]);

  // A moment marked while recording starts a new line, with the cursor after
  // its time, so the note about it is typed right there.
  const mark = useCallback((text: string) => {
    const value = latest.current;
    const next = value + (value && !value.endsWith("\n") ? "\n" : "") + text;
    if (next.length > 20000) return;
    latest.current = next;
    setContent(next);
    setSaveState("unsaved");
    // Focus moves at once, not after the next render: typing straight away
    // would otherwise reach the Mark button, where a space marks again.
    const element = editor.current;
    if (!element) return;
    element.value = next;
    element.focus();
    element.setSelectionRange(next.length, next.length);
    element.scrollTop = element.scrollHeight;
  }, []);

  useEffect(() => {
    if (!interview || saveState !== "unsaved" || content === saved.current) return;
    const timer = window.setTimeout(() => { void save(); }, 800);
    return () => window.clearTimeout(timer);
  }, [content, interview, save, saveState]);

  useEffect(() => {
    if (!interviewId) return;
    const warnBeforeLeaving = (event: BeforeUnloadEvent) => {
      if (loadedId.current !== interviewId || latest.current === saved.current) return;
      event.preventDefault();
      event.returnValue = "";
    };
    window.addEventListener("beforeunload", warnBeforeLeaving);
    return () => {
      window.removeEventListener("beforeunload", warnBeforeLeaving);
      if (loadedId.current !== interviewId) return;
      const value = latest.current;
      if (value === saved.current) return;
      const pending = saving.current;
      void (async () => {
        if (pending) await pending;
        if (value !== saved.current) await interviewNotesApi.save(interviewId, value);
      })().catch(() => { /* A closed page cannot display a failed exit save. */ });
    };
  }, [interviewId]);

  if (!interviewId) return <div className="page"><ErrorState message="No interview was selected." /></div>;
  // Not on the panel, or not scheduled yet: trying again will not change that, so point back.
  if (loadStatus === 404 || loadStatus === 409) return <div className="page"><EmptyState icon="calendar"
    title={loadStatus === 404 ? "This interview isn’t on your panel" : "Notes open once the interview is scheduled"}
    description={loadStatus === 404 ? "You can take notes for interviews you are on. Ask the organizer to add you if you should be." : loadError}>
    <Link className="button secondary" to="/interviews">Go to your interviews</Link></EmptyState></div>;
  if (loadError) return <div className="page"><ErrorState message={loadError} onRetry={() => window.location.reload()} /></div>;
  if (!interview) return <div className="page"><p className="muted">Loading interview notes…</p></div>;

  const profile = `/candidates/${interview.candidate_id}?tab=interviews`;
  const time = new Date(interview.starts_at).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
  return <div className="page interview-notes-page">
    <Link className="text-link" to="/interviews"><Icon name="back" size={16}/>All interviews</Link>
    <PageHeading eyebrow="INTERVIEW NOTES" title={blind.name(interview.candidate_id, interview.candidate_name)}
      description={`${interview.title} · ${interview.job_title} · ${time}`} />
    <AiAssist ask={{ purpose: "interview_brief", candidate_id: interview.candidate_id, interview_id: interview.interview_id }} />
    <div className="interview-notes-layout">
      <section className="panel interview-notes-editor" aria-label="Your interview notes">
        <div className="interview-notes-head">
          <div><h2>Your notes</h2><p className="muted">Private to you. Your scorecard is submitted separately.</p></div>
          <span role="status" className={saveState === "error" ? "error" : "muted"}>
            {saveState === "saving" ? "Saving…" : saveState === "saved" ? "Saved" : saveState === "error" ? "Not saved" : "Unsaved changes"}
          </span>
        </div>
        <label htmlFor="interview-note-content" className="sr-only">Interview notes</label>
        <textarea id="interview-note-content" ref={editor} value={content} maxLength={20000}
          placeholder="Capture answers, examples and follow-up points as the conversation happens…"
          onChange={(event) => {
            latest.current = event.target.value;
            setContent(event.target.value);
            setSaveState("unsaved");
          }} onBlur={() => { void save(); }} />
        <div className="interview-notes-footer">
          <span className="muted">{content.length.toLocaleString()} / 20,000 characters</span>
          <button type="button" className="secondary" disabled={saveState === "saved" || saveState === "saving"}
            onClick={() => { void save(); }}>Save now</button>
        </div>
        {saveError && <p role="alert" className="error">{saveError} Your text is still here. Try Save now.</p>}
      </section>
      <aside className="interview-notes-aside">
        {interview.video_url && /^https?:\/\//i.test(interview.video_url) &&
          <a className="button secondary" href={safeHref(interview.video_url)} target="_blank" rel="noreferrer noopener">Join video call</a>}
        <Link className="button secondary" to={`${profile}&interview=${interview.interview_id}`} onClick={() => { void save(); }}>Open scorecard</Link>
        <InterviewRecorder key={interview.interview_id} interviewId={interview.interview_id} candidateName={blind.name(interview.candidate_id, interview.candidate_name)} onMark={mark} />
        <section className="panel interview-notes-questions">
          <h2>Questions to ask</h2>
          {questionError ? <p className="muted">Questions could not load.</p>
            : questions.length === 0 ? <p className="muted">No questions are assigned to you.</p>
            : <ol>{questions.map((question) => <li key={question.id}>
                <strong>{question.prompt}</strong>
                {question.guidance && <p className="muted">{question.guidance}</p>}
              </li>)}</ol>}
        </section>
      </aside>
    </div>
  </div>;
}
