/**
 * Everything that happened to one person, newest first: applications and
 * their moves, emails, notes, interviews, feedback, documents, offers,
 * consent, tags, pools, referrals and outreach. Each entry opens the tab that
 * holds the whole of it. What the caller may not see never arrives here; the
 * server leaves it out.
 */

import { useEffect, useState } from "react";
import { ACTIVITY_KINDS, candidatesApi, type Activity, type ActivityEvent, type ActivityKind } from "../api/candidates";
import { errorMessage } from "../api/client";
import { formatDate } from "../dates";
import { ErrorState, Icon, Skeleton, type IconName } from "./ui";

const ICON: Record<ActivityKind, IconName> = {
  application: "jobs", email: "mail", note: "file", interview: "calendar", feedback: "check",
  document: "file", offer: "bookmark", consent: "shield", tag: "bookmark", pool: "people",
  referral: "referral", outreach: "mail", merge: "people",
};

const time = new Intl.DateTimeFormat(undefined, { timeStyle: "short" });

/** "Today", "Yesterday", or the date, for the heading over a day's entries. */
export function dayHeading(iso: string, now = new Date()): string {
  const day = new Date(iso);
  const start = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
  const days = Math.round((start(now) - start(day)) / 86_400_000);
  if (days === 0) return "Today";
  if (days === 1) return "Yesterday";
  return formatDate(iso);
}

export function CandidateActivity({ candidateId, onOpenTab }: {
  candidateId: string;
  onOpenTab: (tab: string) => void;
}) {
  const [kinds, setKinds] = useState<ActivityKind[]>([]);
  const [events, setEvents] = useState<ActivityEvent[] | null>(null);
  const [counts, setCounts] = useState<Activity["counts"]>({});
  const [next, setNext] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loadingMore, setLoadingMore] = useState(false);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let live = true;
    setError(null);
    setEvents(null);
    candidatesApi.activity(candidateId, { kinds })
      .then((found) => {
        if (!live) return;
        setEvents(found.events);
        setNext(found.next_before ?? null);
        setCounts(found.counts);
      })
      .catch((caught) => { if (live) setError(errorMessage(caught, "Could not load the activity.")); });
    return () => { live = false; };
  }, [candidateId, kinds, attempt]);

  async function older() {
    if (!next) return;
    setLoadingMore(true);
    try {
      const found = await candidatesApi.activity(candidateId, { kinds, before: next });
      setEvents((shown) => [...(shown ?? []), ...found.events]);
      setNext(found.next_before ?? null);
    } catch (caught) {
      setError(errorMessage(caught, "Could not load older activity."));
    } finally {
      setLoadingMore(false);
    }
  }

  const offered = ACTIVITY_KINDS.filter((item) => counts[item.kind]);
  const toggle = (kind: ActivityKind) =>
    setKinds((chosen) => (chosen.includes(kind) ? chosen.filter((item) => item !== kind) : [...chosen, kind]));

  // Entries grouped under the day they happened.
  const days: { heading: string; items: ActivityEvent[] }[] = [];
  for (const event of events ?? []) {
    const heading = dayHeading(event.at);
    const last = days[days.length - 1];
    if (last?.heading === heading) last.items.push(event);
    else days.push({ heading, items: [event] });
  }

  return (
    <section className="card activity-card" aria-labelledby="activity-heading">
      <h2 id="activity-heading">Activity</h2>
      {offered.length > 1 && (
        <div className="activity-filter" role="group" aria-label="Show only">
          {offered.map((item) => (
            <button key={item.kind} type="button" aria-pressed={kinds.includes(item.kind)}
              className={kinds.includes(item.kind) ? "active" : ""} onClick={() => toggle(item.kind)}>
              {item.label}<span className="seg-count">{counts[item.kind]}</span>
            </button>
          ))}
          {kinds.length > 0 && <button type="button" className="link" onClick={() => setKinds([])}>Show everything</button>}
        </div>
      )}
      {error && <ErrorState message={error} onRetry={() => setAttempt((n) => n + 1)} />}
      {!events && !error && <Skeleton label="Loading activity…" shape="text" count={5} />}
      {events && !events.length && <p className="muted">Nothing has happened yet that you can see.</p>}
      {days.map((day) => (
        <div key={day.heading} className="activity-day">
          <h3>{day.heading}</h3>
          <ol className="activity-list">
            {day.items.map((event, index) => (
              <li key={`${event.kind}-${event.at}-${index}`} className={`activity-${event.kind}`}>
                <span className="activity-icon" aria-hidden="true"><Icon name={ICON[event.kind]} size={16} /></span>
                <div className="activity-body">
                  <button type="button" className="link activity-title" onClick={() => onOpenTab(event.tab)}
                    title="Open where this is">
                    {event.title}
                  </button>
                  {event.detail && <p className="activity-detail">{event.detail}</p>}
                  <p className="muted activity-meta">
                    {[event.job_title, event.actor ? `by ${event.actor}` : null, time.format(new Date(event.at))]
                      .filter(Boolean).join(" · ")}
                  </p>
                </div>
              </li>
            ))}
          </ol>
        </div>
      ))}
      {next && <button type="button" className="secondary" disabled={loadingMore} onClick={() => void older()}>
        {loadingMore ? "Loading…" : "Show older"}
      </button>}
    </section>
  );
}
