/**
 * The candidate's booking page, reached from a scheduling link.
 *
 * No session and no recruiter chrome, like the careers site. Times are shown
 * where the candidate is, with the recruiter's zone one choice away, because a
 * time zone mistake is the one scheduling error nobody notices until the day.
 */

import { useCallback, useEffect, useState, type FormEvent } from "react";
import { useParams } from "react-router";
import { ApiError } from "../api/client";
import { BrandedPage } from "../components/CareersSite";
import {
  browserTimeZone,
  byDay,
  formatDay,
  formatTime,
  scheduling,
  timeZones,
  zoneName,
  zoneOption,
  type PublicScheduling,
  type Slot,
} from "../api/scheduling";
import { safeHref } from "../safeHref";

export function SchedulePage() {
  const { token = "" } = useParams();
  const [view, setView] = useState<PublicScheduling | null>(null);
  const [loadError, setLoadError] = useState("");
  const [timeZone, setTimeZone] = useState(browserTimeZone());
  const [chosen, setChosen] = useState<Slot | null>(null);
  const [changing, setChanging] = useState(false);
  const [cancelling, setCancelling] = useState(false);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");

  const load = useCallback(async () => {
    try {
      setView(await scheduling.open(token));
      setLoadError("");
    } catch (caught) {
      setLoadError(caught instanceof ApiError && caught.status !== 404
        ? caught.message
        : "This scheduling link does not exist. Check the address in your email.");
    }
  }, [token]);

  useEffect(() => { document.title = "Choose an interview time"; void load(); }, [load]);

  async function act(action: () => Promise<PublicScheduling>, done: string) {
    setBusy(true);
    setNotice("");
    try {
      setView(await action());
      setChosen(null); setChanging(false); setCancelling(false); setReason("");
      setNotice(done);
    } catch (caught) {
      setNotice(caught instanceof ApiError ? caught.message : "That did not go through. Please try again.");
      // A time taken by someone else meanwhile should disappear from the list.
      if (caught instanceof ApiError && caught.status === 409) { setChosen(null); await load(); }
      if (caught instanceof ApiError && caught.status === 410) await load();
    } finally {
      setBusy(false);
    }
  }

  if (loadError) return <div className="careers schedule-page"><h1>Interview scheduling</h1><p role="alert">{loadError}</p></div>;
  if (!view) return <p className="centred muted">Loading…</p>;

  const zones = timeZones(timeZone, view.organizer_timezone);
  const heading = view.state === "booked" ? "Your interview is booked" : view.state === "open" ? "Choose a time for your interview" : "Interview scheduling";
  const picking = view.state === "open" || changing;

  return (
    <BrandedPage brand={view.brand} className="schedule-page">
      {!view.brand && <p className="muted">{view.organization}</p>}
      <h1>{heading}</h1>
      <p>
        {view.candidate_first_name ? `${view.candidate_first_name}, this` : "This"} is your interview for the {view.job_title} role:{" "}
        <strong>{view.interview_title}</strong>. It lasts {view.duration_minutes} minutes.
        {view.location_text ? ` Location: ${view.location_text}.` : ""}
      </p>
      {notice && <p role="status" className="schedule-notice">{notice}</p>}

      {view.state === "cancelled" && <p>This interview is no longer planned. If that is unexpected, reply to the email you received.</p>}
      {view.state === "expired" && <p>This link has expired without a time being chosen. Reply to the email you received to ask for a new one.</p>}

      {view.state === "booked" && view.scheduled_start && (
        <section className="form-card schedule-booked" aria-label="Your booking">
          <p className="schedule-when">
            <strong>{formatDay(view.scheduled_start, timeZone)}</strong>
            <span>{formatTime(view.scheduled_start, timeZone)}{view.scheduled_end ? `–${formatTime(view.scheduled_end, timeZone)}` : ""} ({zoneName(timeZone)})</span>
          </p>
          {view.video_url && /^https?:\/\//i.test(view.video_url) && (
            <p><a href={safeHref(view.video_url)} target="_blank" rel="noreferrer noopener">Join the video call</a></p>
          )}
          {view.calendar_invitation && <p className="muted">A calendar invitation is on its way to your email address, and follows any change you make here.</p>}
          {view.can_change && view.change_deadline && (
            <p className="muted">You can change or cancel this here until {formatDay(view.change_deadline, timeZone)}, {formatTime(view.change_deadline, timeZone)}.</p>
          )}
          {!view.can_change && <p className="muted">To change this now, reply to the email you received.</p>}
          {view.can_change && !changing && !cancelling && (
            <div className="schedule-actions">
              <button type="button" className="secondary" onClick={() => setChanging(true)}>Choose a different time</button>
              <button type="button" className="secondary" onClick={() => setCancelling(true)}>Cancel the interview</button>
            </div>
          )}
        </section>
      )}

      {picking && (
        <section aria-label="Available times">
          <div className="schedule-zone">
            <label htmlFor="schedule-zone">Show times in</label>
            <select id="schedule-zone" value={timeZone} onChange={e => setTimeZone(e.target.value)}>
              {zones.map(zone => <option key={zone} value={zone}>{zone === browserTimeZone() ? `${zoneOption(zone)} (your time zone)` : zoneOption(zone)}</option>)}
            </select>
          </div>
          {view.slots.length === 0
            ? <p>There are no times left to choose from. Reply to the email you received and the team will find another.</p>
            : byDay(view.slots, timeZone).map(([day, slots]) => (
              <fieldset key={day} className="schedule-day">
                <legend>{day}</legend>
                <div className="schedule-slots">
                  {slots.map(slot => (
                    <button key={slot.start} type="button" aria-pressed={chosen?.start === slot.start}
                      className={chosen?.start === slot.start ? "" : "secondary"} onClick={() => setChosen(slot)}>
                      {formatTime(slot.start, timeZone)}
                    </button>
                  ))}
                </div>
              </fieldset>
            ))}
          {chosen && (
            <div className="form-card schedule-confirm">
              <p><strong>{formatDay(chosen.start, timeZone)}, {formatTime(chosen.start, timeZone)}–{formatTime(chosen.end, timeZone)}</strong> ({zoneName(timeZone)})</p>
              <button type="button" disabled={busy} onClick={() => void act(() => scheduling.book(token, chosen.start), "Booked. You can close this page.")}>
                {busy ? "Booking…" : changing ? "Move my interview to this time" : "Book this time"}
              </button>
            </div>
          )}
          <div className="schedule-actions">
            {changing && <button type="button" className="link" onClick={() => { setChanging(false); setChosen(null); }}>Keep my current time</button>}
            {view.state === "open" && !cancelling && (
              <button type="button" className="link" onClick={() => setCancelling(true)}>None of these times work for me</button>
            )}
          </div>
        </section>
      )}

      {cancelling && (
        <form className="form-card apply" onSubmit={(event: FormEvent) => {
          event.preventDefault();
          void act(() => scheduling.candidateCancel(token, reason.trim() || null),
            view.state === "booked" ? "Your interview is cancelled. The team has been told." : "Thank you. The team has been told and will be in touch.");
        }}>
          <label htmlFor="schedule-reason">{view.state === "booked" ? "Why are you cancelling? (optional)" : "Anything the team should know? (optional)"}</label>
          <textarea id="schedule-reason" maxLength={500} value={reason} onChange={e => setReason(e.target.value)} />
          <div className="schedule-actions">
            <button type="submit" disabled={busy}>{view.state === "booked" ? "Cancel the interview" : "Let the team know"}</button>
            <button type="button" className="link" onClick={() => setCancelling(false)}>Go back</button>
          </div>
        </form>
      )}
    </BrandedPage>
  );
}
