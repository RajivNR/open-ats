/**
 * Planning an interview day (migration 0094): several sessions back to back,
 * each with its own panel, found where every panel is free and scheduled in
 * one go. Interviewers are invited to their own session; the candidate gets
 * one invitation for the day with its itinerary.
 */

import { useEffect, useState } from "react";
import { api, errorMessage, type InterviewRow, type OrgMember } from "../api/client";
import { interviewsApi, type DayOption } from "../api/interviews";
import { KINDS, formatKind } from "./interviewShared";

type Kind = (typeof KINDS)[number];
interface SessionDraft {
  title: string;
  kind: Kind;
  duration: number;
  panel: string[];
}

const DURATIONS = [30, 45, 60, 90, 120];
const time = new Intl.DateTimeFormat(undefined, { hour: "numeric", minute: "2-digit" });
const day = new Intl.DateTimeFormat(undefined, { weekday: "short", day: "numeric", month: "short" });

function isoDate(offsetDays: number): string {
  const d = new Date(Date.now() + offsetDays * 86_400_000);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

/** "Tue 3 Nov, 10:00–12:45". */
export function optionLabel(option: DayOption): string {
  const start = new Date(option.start);
  return `${day.format(start)}, ${time.format(start)}–${time.format(new Date(option.end))}`;
}

export function InterviewDayForm({ applicationId, onScheduled }: {
  applicationId: string;
  onScheduled: (rows: InterviewRow[]) => void;
}) {
  const [members, setMembers] = useState<OrgMember[]>([]);
  const [title, setTitle] = useState("Interview day");
  const [from, setFrom] = useState(isoDate(1));
  const [to, setTo] = useState(isoDate(14));
  const [gap, setGap] = useState(15);
  const [sessions, setSessions] = useState<SessionDraft[]>([
    { title: "Technical interview", kind: "technical", duration: 60, panel: [] },
    { title: "Culture and values", kind: "culture", duration: 45, panel: [] },
  ]);
  const [location, setLocation] = useState("");
  const [videoUrl, setVideoUrl] = useState("");
  const [prep, setPrep] = useState("");
  const [sendInvites, setSendInvites] = useState(true);
  const [options, setOptions] = useState<DayOption[] | null>(null);
  const [problems, setProblems] = useState<string[]>([]);
  const [chosen, setChosen] = useState<string>("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const zone = Intl.DateTimeFormat().resolvedOptions().timeZone;

  useEffect(() => { api.members().then(setMembers).catch(() => setMembers([])); }, []);

  const change = (index: number, patch: Partial<SessionDraft>) => {
    setSessions((rows) => rows.map((row, i) => (i === index ? { ...row, ...patch } : row)));
    setOptions(null);
  };
  const toggle = (index: number, userId: string) => {
    const panel = sessions[index]!.panel;
    change(index, { panel: panel.includes(userId) ? panel.filter((id) => id !== userId) : [...panel, userId] });
  };
  const ready = sessions.every((s) => s.title.trim() && s.panel.length) && from && to && title.trim();

  async function find() {
    setBusy(true);
    setError(null);
    setChosen("");
    try {
      const found = await interviewsApi.suggestDay(applicationId, {
        window_start: new Date(`${from}T00:00`).toISOString(),
        window_end: new Date(`${to}T23:59`).toISOString(),
        timezone: zone,
        break_minutes: gap,
        sessions: sessions.map((s) => ({ duration_minutes: s.duration, participant_user_ids: s.panel })),
      });
      setOptions(found.options);
      setChosen(found.options[0]?.start ?? "");
      setProblems([
        ...(found.missing_hours.length ? [`${found.missing_hours.join(", ")} ${found.missing_hours.length === 1 ? "has" : "have"} not set weekly interview hours, so no time can be found round them.`] : []),
        ...(found.unreadable.length ? [`${found.unreadable.join(", ")}: calendar could not be read, so only interviews booked here were checked.`] : []),
      ]);
    } catch (caught) {
      setError(errorMessage(caught, "Could not look for times."));
    } finally {
      setBusy(false);
    }
  }

  async function schedule() {
    if (!chosen) return;
    setBusy(true);
    setError(null);
    try {
      const rows = await interviewsApi.scheduleDay(applicationId, {
        title: title.trim(), start: chosen, timezone: zone, break_minutes: gap,
        location_text: location.trim() || null, video_url: videoUrl.trim() || null,
        prep_notes: prep.trim() || null, send_invites: sendInvites,
        sessions: sessions.map((s) => ({ title: s.title.trim(), kind: s.kind, duration_minutes: s.duration, participant_user_ids: s.panel })),
      });
      onScheduled(rows);
    } catch (caught) {
      setError(errorMessage(caught, "Could not schedule the day."));
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="note-form interview-form interview-day-form" aria-label="Plan an interview day"
      onSubmit={(event) => { event.preventDefault(); void (options && chosen ? schedule() : find()); }}>
      <label htmlFor="day-title">Name</label>
      <input id="day-title" required maxLength={200} value={title} onChange={(event) => setTitle(event.target.value)} />
      <ol className="day-sessions">
        {sessions.map((session, index) => (
          <li key={index} className="day-session">
            <div className="day-session-head">
              <strong>Session {index + 1}</strong>
              {sessions.length > 2 && <button type="button" className="link"
                onClick={() => { setSessions((rows) => rows.filter((_, i) => i !== index)); setOptions(null); }}>Remove</button>}
            </div>
            <div className="pair">
              <div>
                <label htmlFor={`day-${index}-title`}>Title</label>
                <input id={`day-${index}-title`} maxLength={200} value={session.title} onChange={(event) => change(index, { title: event.target.value })} />
              </div>
              <div className="pair">
                <div>
                  <label htmlFor={`day-${index}-kind`}>Kind</label>
                  <select id={`day-${index}-kind`} value={session.kind} onChange={(event) => change(index, { kind: event.target.value as Kind })}>
                    {KINDS.map((kind) => <option key={kind} value={kind}>{formatKind(kind)}</option>)}
                  </select>
                </div>
                <div>
                  <label htmlFor={`day-${index}-length`}>Length</label>
                  <select id={`day-${index}-length`} value={session.duration} onChange={(event) => change(index, { duration: Number(event.target.value) })}>
                    {DURATIONS.map((minutes) => <option key={minutes} value={minutes}>{minutes} minutes</option>)}
                  </select>
                </div>
              </div>
            </div>
            <fieldset className="day-panel">
              <legend>Panel</legend>
              {members.map((member) => (
                <label key={member.user_id} className="check inline">
                  <input type="checkbox" checked={session.panel.includes(member.user_id)} onChange={() => toggle(index, member.user_id)} />
                  <span>{member.full_name ?? member.email}</span>
                </label>
              ))}
            </fieldset>
          </li>
        ))}
      </ol>
      {sessions.length < 8 && <button type="button" className="link" onClick={() => {
        setSessions((rows) => [...rows, { title: `Session ${rows.length + 1}`, kind: "onsite", duration: 45, panel: [] }]);
        setOptions(null);
      }}>Add a session</button>}
      <div className="pair">
        <div className="pair">
          <div>
            <label htmlFor="day-from">From</label>
            <input id="day-from" type="date" value={from} onChange={(event) => { setFrom(event.target.value); setOptions(null); }} />
          </div>
          <div>
            <label htmlFor="day-to">To</label>
            <input id="day-to" type="date" value={to} onChange={(event) => { setTo(event.target.value); setOptions(null); }} />
          </div>
        </div>
        <div>
          <label htmlFor="day-gap">Break between sessions</label>
          <select id="day-gap" value={gap} onChange={(event) => { setGap(Number(event.target.value)); setOptions(null); }}>
            {[0, 10, 15, 30, 45, 60].map((minutes) => <option key={minutes} value={minutes}>{minutes ? `${minutes} minutes` : "None"}</option>)}
          </select>
        </div>
      </div>
      <div className="pair">
        <div>
          <label htmlFor="day-location">Location</label>
          <input id="day-location" maxLength={300} placeholder="Office, room or address" value={location} onChange={(event) => setLocation(event.target.value)} />
        </div>
        <div>
          <label htmlFor="day-video">Video link</label>
          <input id="day-video" type="url" maxLength={500} placeholder="https://" value={videoUrl} onChange={(event) => setVideoUrl(event.target.value)} />
        </div>
      </div>
      <label htmlFor="day-prep">What the candidate should know or prepare (optional)</label>
      <textarea id="day-prep" rows={2} maxLength={4000} value={prep} onChange={(event) => setPrep(event.target.value)}
        placeholder="Ask for Rita at reception. Bring a laptop for the technical session." />
      <label className="check">
        <input type="checkbox" checked={sendInvites} onChange={(event) => setSendInvites(event.target.checked)} />
        Email invitations: each interviewer their own session, the candidate one for the whole day
      </label>

      {problems.map((line) => <p key={line} className="setup-warning">{line}</p>)}
      {options && (options.length ? (
        <fieldset className="day-options">
          <legend>Times when every panel is free ({zone})</legend>
          {options.map((option) => (
            <label key={option.start} className={`outcome-option${chosen === option.start ? " chosen" : ""}`}>
              <input type="radio" name="day-option" checked={chosen === option.start} onChange={() => setChosen(option.start)} />
              <span><strong>{optionLabel(option)}</strong>
                <small>{option.sessions.map((s, i) => `${sessions[i]?.title ?? `Session ${i + 1}`} ${time.format(new Date(s.start))}`).join(" · ")}</small></span>
            </label>
          ))}
        </fieldset>
      ) : !problems.length && <p className="setup-warning">No time between those dates fits every panel. Try more dates, shorter sessions or a different panel.</p>)}
      {error && <p className="error" role="alert">{error}</p>}
      <div className="note-form-actions">
        {options && <button type="button" className="link" disabled={busy || !ready} onClick={() => void find()}>Look again</button>}
        <span />
        <button type="submit" disabled={busy || !ready || (!!options && !chosen)}>
          {busy ? "Working…" : options && chosen ? "Schedule the day" : "Find times"}
        </button>
      </div>
    </form>
  );
}
