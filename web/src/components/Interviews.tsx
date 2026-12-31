/**
 * Interview scheduling and scorecards, for one candidate's applications.
 *
 * Scheduling needs management rights on the job; submitting a scorecard needs
 * only view rights, so an assigned interviewer with no management rights can
 * still do the one thing their role is for. The server enforces that; this
 * only has to not assume the current user can do both.
 */

import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { Link } from "react-router";
import { useAuth } from "../auth";
import { ApiError, api, errorMessage, type InterviewPatch, type InterviewRow } from "../api/client";
import type { IssuedLink, SchedulingRequestRow } from "../api/scheduling";
import { IssuedLinkPanel, RequestStatus } from "./SelfScheduling";
import { ErrorState, StatusBadge } from "./ui";
import { FeedbackSummary } from "./FeedbackSummary";
import { PanelQuestionList } from "./PanelQuestions";
import { MEETING_NAME, formatKind, interviewTime, toLocalInput, type ApplicationWithStage, type InterviewStatus } from "./interviewShared";
import { ScheduleForm, loadRequests } from "./InterviewScheduleForm";
import { ScorecardAnswers, ScorecardForm } from "./Scorecards";
import { formatDate, formatDateTime } from "../dates";
import { InterviewDayForm } from "./InterviewDay";
import { adjustmentLabel, interviewsApi } from "../api/interviews";
import { PanelCheck } from "./PanelCheck";
import { safeHref } from "../safeHref";

// Kept importable from here, where the profile and its tests have always found it.
export { interviewTime } from "./interviewShared";

/** Sent with an application's id to open its scheduling form from elsewhere on the profile. */
export const SCHEDULE_EVENT = "ats:schedule-interview";

export function InterviewsSection({ applications }: { applications: ApplicationWithStage[] }) {
  return (
    <section className="card notes-card">
      <h2>Interviews</h2>
      {applications.length === 0 && <p className="muted">No applications yet.</p>}
      {applications.map((application) => (
        <ApplicationInterviews key={application.application_id} application={application} />
      ))}
    </section>
  );
}

function ApplicationInterviews({ application }: { application: ApplicationWithStage }) {
  const { identity } = useAuth();
  const [interviews, setInterviews] = useState<InterviewRow[] | null>(null);
  const [requests, setRequests] = useState<SchedulingRequestRow[]>([]);
  // "Schedule interview" on the application card arrives with ?schedule=<application>,
  // read from the address so this works without a router in tests, as ?interview= does.
  const [scheduling, setScheduling] = useState(
    () => new URLSearchParams(window.location.search).get("schedule") === application.application_id);
  const [planningDay, setPlanningDay] = useState(false);
  // The tab is already mounted when that button is pressed, so it also says so directly.
  useEffect(() => {
    const open = (event: Event) => {
      if ((event as CustomEvent<string>).detail !== application.application_id) return;
      setScheduling(true); setPlanningDay(false);
    };
    window.addEventListener(SCHEDULE_EVENT, open);
    return () => window.removeEventListener(SCHEDULE_EVENT, open);
  }, [application.application_id]);
  const [issued, setIssued] = useState<IssuedLink | null>(null);
  const [interviewError, setInterviewError] = useState("");

  // Every change to the list bumps this, so a list request that answers after
  // a newer change cannot overwrite it. Without it, a slow first load (sent
  // twice under StrictMode) could erase an interview scheduled in the meantime.
  const generation = useRef(0);

  const load = useCallback(async () => {
    const mine = ++generation.current;
    const [rows, links] = await Promise.allSettled([
      api.interviews(application.application_id),
      loadRequests(application.application_id),
    ]);
    if (mine !== generation.current) return;
    if (rows.status === "fulfilled") {
      setInterviews(rows.value);
      setInterviewError("");
    } else {
      setInterviewError(errorMessage(rows.reason, "Could not load interviews."));
    }
    setRequests(links.status === "fulfilled" ? links.value : []);
  }, [application.application_id]);

  useEffect(() => {
    void load();
  }, [load]);
  const open = application.status === "active" || application.status === "on_hold";

  return (
    <div className="interview-app-group">
      <div className="interview-app-head">
        <strong>{application.job_title}</strong>
        <span className="interview-app-actions">
          {/* Once anyone has written, there is something to debrief. */}
          {(interviews ?? []).some((row) => row.scorecards.some((card) => card.submitted_at)) && (
            <Link className="link" to={`/applications/${application.application_id}/debrief`}>Debrief</Link>
          )}
          {/* A closed application's interviews closed with it (0100). */}
          {application.can_manage && open && (
            <button type="button" className="link" onClick={() => { setPlanningDay((v) => !v); setScheduling(false); }}>
              {planningDay ? "Cancel" : "Plan an interview day"}
            </button>
          )}
          {application.can_manage && open && (
            <button type="button" className="link" onClick={() => { setScheduling((v) => !v); setPlanningDay(false); }}>
              {scheduling ? "Cancel" : "Schedule interview"}
            </button>
          )}
        </span>
      </div>

      {planningDay && (
        <InterviewDayForm applicationId={application.application_id} onScheduled={(rows) => {
          generation.current++;
          setInterviews(rows);
          setPlanningDay(false);
        }} />
      )}

      {scheduling && (
        <ScheduleForm
          applicationId={application.application_id}
          currentStageId={application.current_stage_id ?? null}
          currentStageName={application.stage_name}
          onScheduled={(rows) => {
            generation.current++;
            setInterviews(rows);
            setScheduling(false);
          }}
          onIssued={async (link) => {
            setScheduling(false);
            setIssued(link);
            await load();
          }}
        />
      )}
      {issued && <IssuedLinkPanel issued={issued} onClose={() => setIssued(null)} />}

      {interviews === null && !interviewError && <p className="muted">Loading…</p>}
      {interviewError && <ErrorState message={interviewError} onRetry={() => void load()} />}
      {interviews !== null && interviews.length === 0 && !scheduling && !interviewError && (
        <p className="muted">No interviews scheduled yet.</p>
      )}
      {/* Nothing to summarise until someone has handed in a scorecard. */}
      {interviews !== null && interviews.some((row) => row.scorecards.some((card) => card.submitted_at)) && (
        <FeedbackSummary
          applicationId={application.application_id}
          canManage={application.can_manage}
        />
      )}
      {(interviews ?? []).map((interview, index, all) => (
        <div key={interview.id} className={interview.loop_id ? "interview-day-session" : undefined}>
        {/* A day's sessions sit under its name, which shows once, before the first. */}
        {interview.loop_id && all.findIndex((row) => row.loop_id === interview.loop_id) === index && (
          <h3 className="interview-day-heading">{interview.loop_title ?? "Interview day"}</h3>
        )}
        <InterviewCard
          interview={interview}
          applicationId={application.application_id}
          canManage={application.can_manage}
          myUserId={identity?.user_id}
          schedulingRequest={requests.find((row) => row.interview_id === interview.id)}
          onChanged={load}
        />
        </div>
      ))}
    </div>
  );
}


function InterviewCard({
  interview,
  applicationId,
  canManage,
  myUserId,
  schedulingRequest,
  onChanged,
}: {
  interview: InterviewRow;
  applicationId: string;
  canManage: boolean;
  myUserId: string | undefined;
  schedulingRequest?: SchedulingRequestRow;
  onChanged: () => Promise<void>;
}) {
  const [scoring, setScoring] = useState(false);
  const [rescheduling, setRescheduling] = useState(false);
  const [viewing, setViewing] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [now, setNow] = useState(Date.now());

  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 30_000);
    return () => window.clearInterval(timer);
  }, []);

  // Nothing more happens to an interview in these states, so it offers no actions.
  const finished = interview.status === "cancelled" || interview.status === "completed" || interview.status === "no_show";
  const mine = myUserId ? interview.scorecards.some((s) => s.submitted_by === myUserId) : false;
  const started = interview.status === "completed"
    || (!!interview.scheduled_start && new Date(interview.scheduled_start).getTime() <= now);
  // With no end time, an hour is assumed, as the feedback reminder does.
  const endsAt = interview.scheduled_end ? new Date(interview.scheduled_end).getTime()
    : interview.scheduled_start ? new Date(interview.scheduled_start).getTime() + 3_600_000 : null;
  // Past its time but not yet marked completed. The server marks it on its
  // next pass (0140); this covers the minutes in between, by the same rule.
  const held = (interview.status === "scheduled" || interview.status === "rescheduled")
    && endsAt !== null && endsAt < now;
  const inProgress = (interview.status === "scheduled" || interview.status === "rescheduled")
    && started && !held;
  // Feedback is for an interview that took place: not before it starts, and never
  // for one cancelled or missed.
  const canScore = interview.can_submit_feedback === true && !mine && started && interview.status !== "cancelled" && interview.status !== "no_show";
  const card = useRef<HTMLElement>(null);

  // "Give feedback" elsewhere links here with ?interview=<id>: open that
  // interview's scorecard and bring it into view, so nobody has to find it.
  useEffect(() => {
    if (new URLSearchParams(window.location.search).get("interview") !== interview.id) return;
    if (canScore) setScoring(true);
    card.current?.scrollIntoView?.({ block: "start", behavior: "smooth" });
    // Only on arrival; a later change to canScore must not reopen it.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [interview.id]);

  async function sendInvitesNow() {
    setBusy(true);
    setError(null);
    try {
      await api.amendInterview(applicationId, interview.id, { send_invites: true });
      await onChanged();
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : "Could not send invitations.");
    } finally {
      setBusy(false);
    }
  }

  async function setStatus(status: InterviewStatus, cancelledReason?: string) {
    setBusy(true);
    setError(null);
    try {
      await api.amendInterview(applicationId, interview.id, {
        status,
        cancelled_reason: cancelledReason ?? null,
      });
      await onChanged();
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : "That did not save.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <article className="entry interview-card" ref={card}>
      <div className="entry-head interview-head">
        <strong>{interview.title}</strong>
        <StatusBadge value={held ? "held" : inProgress ? "in_progress" : interview.status} />
      </div>
      <span className="interview-when">
        <span className="interview-kind">{formatKind(interview.kind)}</span>
        {interview.scheduled_start ? ` · ${interviewTime(interview.scheduled_start, interview.scheduled_end)}` : " · not scheduled yet"}
      </span>
      {interview.location_text && <span className="muted">{interview.location_text}</span>}
      {/* A call that has happened, or will not, has nothing left to join. */}
      {!finished && !held && interview.video_url && /^https?:\/\//i.test(interview.video_url) && (
        <a className="button secondary join-call" href={safeHref(interview.video_url)} target="_blank" rel="noreferrer noopener">Join video call</a>
      )}
      {!finished && interview.meeting_provider && !interview.video_url && (
        interview.meeting_error
          ? <span className="error" role="status">The {MEETING_NAME[interview.meeting_provider] ?? "meeting"} link could not be made: {interview.meeting_error}</span>
          : interview.scheduled_start && <span className="hint" role="status">Making the {MEETING_NAME[interview.meeting_provider] ?? "meeting"} link…</span>
      )}
      {schedulingRequest && (
        <RequestStatus applicationId={applicationId} request={schedulingRequest} canManage={canManage} onChanged={onChanged} />
      )}
      {interview.reschedule_asked_at && (
        <span className="hint" role="status">
          The candidate asked for a different time on{" "}
          {formatDate(interview.reschedule_asked_at)}
          {interview.reschedule_note ? `: ${interview.reschedule_note}` : "."}
        </span>
      )}
      {interview.cancelled_reason && (
        <span className="muted">Cancelled: {interview.cancelled_reason}</span>
      )}
      {interview.prep_notes && <span className="muted interview-prep">For the candidate: {interview.prep_notes}</span>}
      {(interview.adjustments ?? []).map((adjustment) => (
        <Adjustment key={adjustment.id} adjustment={adjustment} applicationId={applicationId} interviewId={interview.id}
          canManage={canManage} onChanged={onChanged} />
      ))}
      {interview.participants.length > 0 && (
        <span className="muted">
          {interview.participants.map((p) => `${p.full_name ?? "Someone"}${
            p.training_stage === "shadow" ? " (shadowing)" : p.training_stage === "reverse_shadow" ? " (leading, in training)" : ""}`).join(", ")}
          {interview.pool_name && <span className="muted"> · from the {interview.pool_name} pool</span>}
        </span>
      )}
      {interview.invites.length > 0 && (
        <ul className="invite-list" aria-label="Calendar invitations">
          {interview.invites.map((invite) => (
            <li key={`${invite.recipient}-${invite.name}`} className="muted">
              {invite.name}{invite.recipient === "candidate" ? " (candidate)" : ""}:{" "}
              {invite.method === "cancel" ? "cancellation" : invite.sequence > 1 ? "updated invitation" : "invitation"}{" "}
              {invite.status === "sent"
                ? `sent${invite.sent_at ? ` ${formatDateTime(invite.sent_at)}` : ""}`
                : invite.status === "failed" ? `not sent (${invite.failed_reason ?? "delivery failed"})` : "queued"}
            </li>
          ))}
        </ul>
      )}
      {(interview.calendar_events ?? []).length > 0 && (
        <ul className="invite-list" aria-label="Connected calendar event sync">
          {(interview.calendar_events ?? []).map((event) => (
            <li key={`${event.user_id}-${event.provider}`} className={event.status === "failed" ? "error" : "muted"}>
              {event.full_name ?? "Interviewer"}&apos;s {event.provider === "google" ? "Google Calendar" : "Outlook"}: {" "}
              {event.action === "delete"
                ? event.status === "failed" ? `could not remove event (${event.last_error ?? "sync failed"})` : "removing event"
                : event.status === "synced" ? `event synced${event.synced_at ? ` ${new Date(event.synced_at).toLocaleString(undefined, { day: "numeric", month: "short", hour: "numeric", minute: "2-digit" })}` : ""}`
                  : event.status === "failed" ? `event not synced (${event.last_error ?? "sync failed"})` : "event waiting to sync"}
            </li>
          ))}
        </ul>
      )}
      {canManage && !interview.send_invites && interview.scheduled_start && !finished && (
        <button type="button" className="link" disabled={busy} onClick={() => void sendInvitesNow()}>
          Send calendar invitations
        </button>
      )}

      {/* A cancelled interview has no questions left to ask. */}
      {interview.status !== "cancelled" && <PanelQuestionList interviewId={interview.id} canPlan={canManage && !finished} />}

      {interview.scorecards.length > 0 && (
        <ul className="scorecard-list">
          {interview.scorecards.map((s) => s.hidden ? (
            <li key={s.id} className="muted">
              {s.submitted_by_name ?? "Someone"} sent feedback
              {s.submitted_at && <> · {formatDate(s.submitted_at)}</>}. You will see it once yours is in.
            </li>
          ) : (
            <li key={s.id}>
              {s.submitted_by_name ?? "Someone"}: <strong>{s.overall ? formatKind(s.overall) : "no recommendation"}</strong>
              {s.summary ? ` — ${s.summary}` : ""}
              {s.submitted_at && <span className="muted"> · {formatDate(s.submitted_at)}</span>}{" "}
              <button type="button" className="link" aria-expanded={viewing === s.id}
                onClick={() => setViewing((current) => (current === s.id ? null : s.id))}>
                {viewing === s.id ? "Hide answers" : "View answers"}
              </button>
              {viewing === s.id && (
                <ScorecardAnswers applicationId={applicationId} interviewId={interview.id} scorecardId={s.id} />
              )}
            </li>
          ))}
        </ul>
      )}

      <div className="entry-actions">
        {myUserId && interview.participants.some((person) => person.user_id === myUserId)
          && interview.scheduled_start && ["scheduled", "rescheduled", "completed"].includes(interview.status) && (
          <Link className="button secondary" to={`/interviews/${interview.id}/notes`}>Take notes</Link>
        )}
        {canScore && (
          <button type="button" className={scoring ? "secondary" : undefined} onClick={() => setScoring((v) => !v)}>
            {scoring ? "Close scorecard" : "Submit scorecard"}
          </button>
        )}
        {!mine && !started && interview.status !== "cancelled" && interview.scheduled_start && (
          <span className="muted">Feedback opens when the interview starts.</span>
        )}
        {interview.scheduled_start && (
          <a href={`/api/applications/${applicationId}/interviews/${interview.id}/calendar`} download>
            Download calendar event
          </a>
        )}
        {canManage && !finished && (
          <>
            <button type="button" className="link" disabled={busy} onClick={() => setRescheduling((v) => !v)}>
              {rescheduling ? "Close rescheduling" : "Reschedule or edit"}
            </button>
            {/* Not before it starts, nor while the candidate is still choosing a time. */}
            {(started || (!interview.scheduled_start && interview.status !== "unscheduled")) && (
              <button
                type="button"
                className="link"
                disabled={busy}
                onClick={() => void setStatus("completed")}
              >
                Mark completed
              </button>
            )}
            {interview.scheduled_start && new Date(interview.scheduled_start) < new Date() && (
              <button type="button" className="link" disabled={busy} onClick={() => void setStatus("no_show")}>
                Candidate did not attend
              </button>
            )}
            <button
              type="button"
              className="link"
              disabled={busy}
              onClick={() => void setStatus("cancelled", "Cancelled by recruiter.")}
            >
              Cancel
            </button>
          </>
        )}
      </div>
      {error && <p className="error">{error}</p>}

      {rescheduling && (
        <RescheduleForm
          interview={interview}
          applicationId={applicationId}
          onSaved={async () => {
            setRescheduling(false);
            await onChanged();
          }}
        />
      )}

      {scoring && (
        <ScorecardForm
          applicationId={applicationId}
          interviewId={interview.id}
          onSubmitted={async () => {
            setScoring(false);
            await onChanged();
          }}
        />
      )}
    </article>
  );
}


/**
 * Change when and where an interview happens. The server marks a moved
 * interview as rescheduled and sends updated invitations to everyone holding one.
 */
function RescheduleForm({
  interview,
  applicationId,
  onSaved,
}: {
  interview: InterviewRow;
  applicationId: string;
  onSaved: () => Promise<void>;
}) {
  const [start, setStart] = useState(toLocalInput(interview.scheduled_start));
  const [end, setEnd] = useState(toLocalInput(interview.scheduled_end));
  const [location, setLocation] = useState(interview.location_text ?? "");
  const [videoUrl, setVideoUrl] = useState(interview.video_url ?? "");
  const [prep, setPrep] = useState(interview.prep_notes ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(event: FormEvent) {
    event.preventDefault();
    const patch: InterviewPatch = {};
    // Only what changed, so an untouched time does not count as a reschedule.
    if (start !== toLocalInput(interview.scheduled_start)) patch.scheduled_start = start ? new Date(start).toISOString() : null;
    if (end !== toLocalInput(interview.scheduled_end)) patch.scheduled_end = end ? new Date(end).toISOString() : null;
    if (patch.scheduled_start !== undefined || patch.scheduled_end !== undefined) {
      patch.timezone = Intl.DateTimeFormat().resolvedOptions().timeZone;
    }
    if (location.trim() !== (interview.location_text ?? "")) patch.location_text = location.trim() || null;
    if (videoUrl.trim() !== (interview.video_url ?? "")) patch.video_url = videoUrl.trim() || null;
    if (prep.trim() !== (interview.prep_notes ?? "")) patch.prep_notes = prep.trim() || null;
    if (Object.keys(patch).length === 0) {
      await onSaved();
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await api.amendInterview(applicationId, interview.id, patch);
      await onSaved();
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : "Could not save those changes.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="note-form interview-form" onSubmit={submit}>
      <div className="pair">
        <div>
          <label htmlFor={`resched-start-${interview.id}`}>Start</label>
          <input id={`resched-start-${interview.id}`} type="datetime-local" value={start} onChange={(event) => setStart(event.target.value)} />
        </div>
        <div>
          <label htmlFor={`resched-end-${interview.id}`}>End</label>
          <input id={`resched-end-${interview.id}`} type="datetime-local" value={end} onChange={(event) => setEnd(event.target.value)} />
        </div>
      </div>
      <div className="pair">
        <div>
          <label htmlFor={`resched-location-${interview.id}`}>Location</label>
          <input id={`resched-location-${interview.id}`} maxLength={300} value={location} onChange={(event) => setLocation(event.target.value)} />
        </div>
        <div>
          <label htmlFor={`resched-video-${interview.id}`}>Video link</label>
          <input id={`resched-video-${interview.id}`} type="url" maxLength={500} placeholder="https://" value={videoUrl}
            onChange={(event) => setVideoUrl(event.target.value)} />
        </div>
      </div>
      <label htmlFor={`resched-prep-${interview.id}`}>What the candidate should know or prepare</label>
      <textarea id={`resched-prep-${interview.id}`} rows={2} maxLength={4000} value={prep} onChange={(event) => setPrep(event.target.value)} />
      {(start !== toLocalInput(interview.scheduled_start) || end !== toLocalInput(interview.scheduled_end)) &&
        <PanelCheck panel={interview.participants.map((person) => person.user_id)} start={start} end={end} ignoreInterview={interview.id} />}
      {interview.send_invites && <p className="muted">Everyone invited gets the updated details.</p>}
      {error && <p className="error">{error}</p>}
      <div className="note-form-actions">
        <span />
        <button type="submit" disabled={busy}>{busy ? "Saving…" : "Save changes"}</button>
      </div>
    </form>
  );
}


/** Something the candidate asked for, and the team's answer (0094). */
function Adjustment({ adjustment, applicationId, interviewId, canManage, onChanged }: {
  adjustment: NonNullable<InterviewRow["adjustments"]>[number];
  applicationId: string;
  interviewId: string;
  canManage: boolean;
  onChanged: () => Promise<void>;
}) {
  const [answer, setAnswer] = useState("");
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const asked = adjustment.kinds.map(adjustmentLabel).join(", ");
  if (adjustment.acknowledged_at) {
    return (
      <p className="adjustment done">
        <strong>Adjustment:</strong> {asked}{adjustment.note ? ` ("${adjustment.note}")` : ""}. Acknowledged by{" "}
        {adjustment.acknowledged_by_name ?? "the team"}{adjustment.response_note ? `: ${adjustment.response_note}` : "."}
      </p>
    );
  }
  return (
    <div className="adjustment waiting" role="status">
      <p><strong>The candidate asked for:</strong> {asked}{adjustment.note ? ` ("${adjustment.note}")` : ""}. Acknowledge it before the interview.</p>
      {canManage && !open && <button type="button" className="secondary" onClick={() => setOpen(true)}>Acknowledge</button>}
      {canManage && open && (
        <form onSubmit={(event) => {
          event.preventDefault();
          setBusy(true);
          setError(null);
          interviewsApi.acknowledge(applicationId, interviewId, adjustment.id, answer.trim() || null)
            .then(() => onChanged())
            .catch((caught) => setError(errorMessage(caught, "Could not save that.")))
            .finally(() => setBusy(false));
        }}>
          <label htmlFor={`adjust-${adjustment.id}`}>What will be done (the candidate sees this)</label>
          <input id={`adjust-${adjustment.id}`} maxLength={2000} value={answer} placeholder="Ground floor room booked, and 30 extra minutes."
            onChange={(event) => setAnswer(event.target.value)} />
          {error && <p className="error">{error}</p>}
          <button type="submit" disabled={busy}>Acknowledge</button>
        </form>
      )}
    </div>
  );
}
