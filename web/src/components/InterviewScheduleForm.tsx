/**
 * Scheduling an interview for one application: who, when, which pool, or a
 * self-scheduling link for the candidate to choose a time.
 */

import { useEffect, useRef, useState, type FormEvent } from "react";
import { Link } from "react-router";
import { ApiError, api, request, type InterviewRow, type OrgMember } from "../api/client";
import { scheduling as schedulingApi, type IssuedLink, type SchedulingRequestRow } from "../api/scheduling";
import { STAGE_LABEL, loadLabel, poolsApi, progressLabel, type InterviewerPoolSummary, type InterviewerSuggestion, type InterviewerSuggestions } from "../api/pools";
import { ChoiceFields, choiceOptions, defaultChoice } from "./SelfScheduling";
import { KINDS, formatKind } from "./interviewShared";
import { interviewsApi } from "../api/interviews";
import { PanelCheck } from "./PanelCheck";

/** Scheduling links are readable by anyone who can view the job; an older server has none. */
export function loadRequests(applicationId: string): Promise<SchedulingRequestRow[]> {
  return schedulingApi.requests(applicationId).catch(() => []);
}

function meetingHint(meeting: "google_meet" | "teams" | "zoom" | "jitsi"): string {
  if (meeting === "jitsi") return "A private room is made at once. Nobody needs an account to join.";
  if (meeting === "zoom") return "Made in your organization's Zoom account, with a waiting room. Invitations wait a moment for the link.";
  return `Made through the calendar of someone on the panel who connected ${meeting === "google_meet" ? "Google" : "Microsoft 365"} under Integrations → Calendar. Invitations wait a moment for the link.`;
}

export function ScheduleForm({
  applicationId,
  currentStageId,
  currentStageName = null,
  onScheduled,
  onIssued,
}: {
  applicationId: string;
  currentStageId: string | null;
  /** Used when the id is not known: the profile carries only the stage's name. */
  currentStageName?: string | null;
  onScheduled: (rows: InterviewRow[]) => void;
  onIssued: (link: IssuedLink) => Promise<void>;
}) {
  const [when, setWhen] = useState<"now" | "candidate">("now");
  const [choice, setChoice] = useState(defaultChoice);
  const [members, setMembers] = useState<OrgMember[]>([]);
  const [stages, setStages] = useState<{ id: string; name: string; kind?: string | null }[]>([]);
  const [stageId, setStageId] = useState(currentStageId ?? "");
  const [stageError, setStageError] = useState("");
  const [kind, setKind] = useState<(typeof KINDS)[number]>(KINDS[0]);
  // Suggested from the candidate's stage until someone picks a kind.
  const kindPicked = useRef(false);
  const [title, setTitle] = useState("");
  // Left blank, the kind names it: "Technical interview", "Phone screen".
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const [location, setLocation] = useState("");
  const [videoUrl, setVideoUrl] = useState("");
  // Paste a link, or have one made through a panel member's calendar (0107).
  const [meeting, setMeeting] = useState<"link" | "google_meet" | "teams" | "zoom" | "jitsi">("link");
  const [zoomReady, setZoomReady] = useState(false);
  const [participants, setParticipants] = useState<string[]>([]);
  // An interviewer pool to draw the panel from, and its suggestions for that week.
  const [pools, setPools] = useState<InterviewerPoolSummary[]>([]);
  const [poolId, setPoolId] = useState("");
  const [suggested, setSuggested] = useState<InterviewerSuggestions | null>(null);
  const [sendInvites, setSendInvites] = useState(true);
  const [prep, setPrep] = useState("");
  const [busy, setBusy] = useState(false);
  // Each attempt clears the last time check, so a problem is said once: here.
  const [attempt, setAttempt] = useState(0);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api.members().then(setMembers).catch(() => setMembers([]));
    poolsApi.list().then((found) => setPools(found.filter((pool) => pool.is_active))).catch(() => setPools([]));
    interviewsApi.meetingOptions().then((options) => setZoomReady(options.zoom)).catch(() => setZoomReady(false));
  }, []);

  // Asked again when the pool or the day changes, since load is per week.
  const startsAt = when === "now" && start ? new Date(start).toISOString() : null;
  useEffect(() => {
    if (!poolId) { setSuggested(null); return; }
    let live = true;
    poolsApi.suggestions(poolId, startsAt).then((found) => {
      if (!live) return;
      setSuggested(found);
      // Lightest week first: the first qualified member under their limit leads,
      // unless someone from this pool is already picked.
      const lead = found.people.find((person) => person.stage === "qualified" && !person.at_limit);
      setParticipants((rows) => !lead || found.people.some((person) => rows.includes(person.user_id)) ? rows : [...rows, lead.user_id]);
    }).catch(() => { if (live) setSuggested(null); });
    return () => { live = false; };
  }, [poolId, startsAt]);

  const fromPool = new Map((suggested?.people ?? []).map((person) => [person.user_id, person]));
  const chosen = participants.map((id) => fromPool.get(id)).filter((person): person is InterviewerSuggestion => !!person);
  const traineeAlone = chosen.some((person) => person.stage !== "qualified") && !chosen.some((person) => person.stage === "qualified");
  const overLimit = chosen.filter((person) => person.at_limit);

  useEffect(() => {
    let live = true;
    request<{ id: string; name: string; kind?: string | null }[]>(`/applications/${applicationId}/interview-stages`)
      .then(rows => {
        if (!live) return;
        setStages(rows); setStageError("");
        // Default to the stage the candidate is in, so its scorecard is the one used.
        const here = currentStageName ? rows.find(row => row.name === currentStageName) : undefined;
        if (here) setStageId((picked) => picked || here.id);
        const suggested = here?.kind ? KIND_FOR_STAGE[here.kind] : undefined;
        if (suggested && !kindPicked.current) setKind(suggested);
      })
      .catch(() => { if (live) setStageError("Could not load job stages. Reopen the scheduling form to retry."); });
    return () => { live = false; };
  }, [applicationId, currentStageName]);

  function toggle(userId: string) {
    setParticipants((rows) =>
      rows.includes(userId) ? rows.filter((id) => id !== userId) : [...rows, userId],
    );
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    const named = title.trim() || defaultTitle(kind);
    setBusy(true);
    setError(null);
    setAttempt(n => n + 1);
    try {
      if (when === "candidate") {
        await onIssued(await schedulingApi.create(applicationId, {
          ...choiceOptions(choice, participants),
          job_stage_id: stageId || null,
          kind,
          title: named,
          location_text: location.trim() || null,
          video_url: meeting === "link" ? videoUrl.trim() || null : null,
          meeting: meeting === "link" ? null : meeting,
          send_invites: sendInvites,
          expires_in_days: choice.expires,
          email_candidate: choice.email,
          note: choice.note.trim() || null,
        }));
        return;
      }
      const rows = await api.scheduleInterview(applicationId, {
        job_stage_id: stageId || null,
        kind,
        title: named,
        scheduled_start: start ? new Date(start).toISOString() : null,
        scheduled_end: end ? new Date(end).toISOString() : null,
        timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
        location_text: location.trim() || null,
        video_url: meeting === "link" ? videoUrl.trim() || null : null,
        meeting: meeting === "link" ? null : meeting,
        participant_user_ids: participants,
        send_invites: sendInvites,
        pool_id: poolId || null,
        prep_notes: prep.trim() || null,
      });
      onScheduled(rows);
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : "Could not schedule that.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="note-form interview-form" onSubmit={submit}>
      <label>Job stage<select value={stageId} onChange={e => setStageId(e.target.value)}>
        <option value="">No stage (uses the default scorecard)</option>
        {!!stageId && !stages.some(s => s.id === stageId) && <option value={stageId}>Current stage</option>}
        {stages.map(stage => <option key={stage.id} value={stage.id}>{stage.name}</option>)}
      </select></label>
      {stageError && <p role="alert" className="error">{stageError}</p>}
      <div className="pair">
        <div>
          <label htmlFor="int-kind">Kind</label>
          <select
            id="int-kind"
            value={kind}
            onChange={(event) => { kindPicked.current = true; setKind(event.target.value as (typeof KINDS)[number]); }}
          >
            {KINDS.map((value) => (
              <option key={value} value={value}>
                {formatKind(value)}
              </option>
            ))}
          </select>
        </div>
        <div>
          <label htmlFor="int-title">Title</label>
          <input
            id="int-title"
            placeholder={defaultTitle(kind)}
            value={title}
            onChange={(event) => setTitle(event.target.value)}
          />
        </div>
      </div>
      <div className="when-choice" role="radiogroup" aria-label="When">
        <label className="check inline"><input type="radio" name={`when-${applicationId}`} checked={when === "now"}
          onChange={() => setWhen("now")} />Set the time now</label>
        <label className="check inline"><input type="radio" name={`when-${applicationId}`} checked={when === "candidate"}
          onChange={() => setWhen("candidate")} />Let the candidate choose</label>
      </div>
      {when === "now" && <div className="pair">
        <div>
          <label htmlFor="int-start">Start</label>
          <input
            id="int-start"
            type="datetime-local"
            value={start}
            onChange={(event) => {
              const value = event.target.value;
              setStart(value);
              // An hour unless said otherwise; an end before the start is never wanted.
              if (value && (!end || end <= value)) setEnd(plusMinutes(value, 60));
            }}
          />
        </div>
        <div>
          <label htmlFor="int-end">End</label>
          <input
            id="int-end"
            type="datetime-local"
            value={end}
            onChange={(event) => setEnd(event.target.value)}
          />
        </div>
      </div>}

      <div className="pair">
        <div>
          <label htmlFor="int-location">Location</label>
          <input id="int-location" maxLength={300} placeholder="Office, room or address" value={location}
            onChange={(event) => setLocation(event.target.value)} />
        </div>
        <div>
          <label htmlFor="int-meeting">Video call</label>
          <select id="int-meeting" value={meeting} onChange={(event) => setMeeting(event.target.value as typeof meeting)}>
            <option value="link">A link I paste</option>
            <option value="google_meet">Make a Google Meet link</option>
            <option value="teams">Make a Microsoft Teams link</option>
            {zoomReady && <option value="zoom">Make a Zoom link</option>}
            <option value="jitsi">Make a Jitsi link</option>
          </select>
          {meeting === "link"
            ? <input id="int-video" aria-label="Video link" type="url" maxLength={500} placeholder="https://" value={videoUrl}
                onChange={(event) => setVideoUrl(event.target.value)} />
            : <p className="hint">{meetingHint(meeting)}</p>}
        </div>
      </div>

      {pools.length > 0 && when === "now" && (
        <label>Interviewer pool<select value={poolId} onChange={(event) => setPoolId(event.target.value)}>
          <option value="">None</option>
          {pools.map((pool) => <option key={pool.id} value={pool.id}>{pool.name}</option>)}
        </select></label>
      )}
      {suggested && when === "now" && (
        <fieldset className="pool-picker">
          <legend>From the pool, lightest week first</legend>
          {suggested.people.length === 0 && <p className="muted">Nobody is in this pool yet.</p>}
          {suggested.people.map((person) => (
            <label className="check pool-person" key={person.user_id}>
              <input type="checkbox" checked={participants.includes(person.user_id)} onChange={() => toggle(person.user_id)} />
              <span className="grow"><strong>{person.full_name ?? "Someone"}</strong>
                <span className="muted"> · {person.stage === "qualified" ? STAGE_LABEL.qualified
                  : `${STAGE_LABEL[person.stage]}, ${progressLabel(person, suggested).toLowerCase()}`}</span></span>
              <span className={person.at_limit ? "load at-limit" : "load"}>{loadLabel(person)}{person.at_limit ? " · at limit" : ""}</span>
            </label>
          ))}
          {traineeAlone && <p className="error">Add a qualified interviewer from the pool for the trainee to shadow or be watched by.</p>}
          {overLimit.length > 0 && <p className="requirement-note">
            {overLimit.map((person) => person.full_name ?? "Someone").join(", ")} {overLimit.length === 1 ? "is" : "are"} at
            their weekly limit. You can still schedule them.</p>}
        </fieldset>
      )}
      {members.length > 0 && (
        <>
          <span className="muted">{suggested && when === "now" ? "Everyone else" : "Interviewers"}</span>
          <div className="member-picker">
            {members.filter((member) => !(suggested && when === "now" && fromPool.has(member.user_id))).map((member) => (
              <label className="check inline" key={member.user_id}>
                <input
                  type="checkbox"
                  checked={participants.includes(member.user_id)}
                  onChange={() => toggle(member.user_id)}
                />
                <span>{member.full_name ?? member.email}</span>
              </label>
            ))}
          </div>
          <p className="hint">Anyone you pick who is not on this job's hiring team joins it as an interviewer, so they can open the interview and hand in a scorecard.</p>
          {participants.length === 0 && <p className="requirement-note">Nobody is on the panel yet, so no one is invited or asked for feedback.</p>}
        </>
      )}

      <label htmlFor="int-prep">What the candidate should know or prepare (optional)</label>
      <textarea id="int-prep" rows={2} maxLength={4000} value={prep} onChange={(event) => setPrep(event.target.value)}
        placeholder="The format, who they will meet, what to bring." />
      {/* A pool's own list already says who is at their limit. */}
      {when === "now" && <PanelCheck panel={participants} start={start} end={end} limits={!poolId} />}

      <label className="check">
        <input type="checkbox" checked={sendInvites} onChange={(event) => setSendInvites(event.target.checked)} />
        Email calendar invitations to the candidate and interviewers{when === "candidate" ? " once a time is chosen" : ""}
      </label>
      <p className="muted">
        Changes and cancellations update everyone's calendar. The candidate's invitation names whom they will meet and what to prepare, never anyone's email address.
      </p>

      {when === "candidate" && (
        <ChoiceFields key={attempt} applicationId={applicationId} value={choice} onChange={setChoice} participants={participants} />
      )}

      {error && <p className="error">{error}
        {error.includes("set their weekly hours") && <> Each person sets theirs in <Link to="/account?tab=availability">Account → Interview availability</Link>.</>}</p>}
      <div className="note-form-actions">
        <span />
        <button type="submit" disabled={busy}>
          {when === "candidate" ? (busy ? "Creating link…" : "Create scheduling link") : busy ? "Scheduling…" : "Schedule"}
        </button>
      </div>
    </form>
  );
}

/** A datetime-local value moved on by some minutes, kept in the same local form. */
function plusMinutes(local: string, minutes: number): string {
  const moved = new Date(new Date(local).getTime() + minutes * 60_000);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${moved.getFullYear()}-${pad(moved.getMonth() + 1)}-${pad(moved.getDate())}T${pad(moved.getHours())}:${pad(moved.getMinutes())}`;
}

/** What an interview is called when nobody names it. */
function defaultTitle(kind: string): string {
  const label = formatKind(kind);
  return /interview|screen|call|panel/i.test(label) ? label : `${label} interview`;
}

/** The interview a stage usually holds, as a first suggestion. */
const KIND_FOR_STAGE: Record<string, (typeof KINDS)[number]> = {
  screen: "phone_screen", assessment: "take_home", interview: "technical", offer: "final",
};
