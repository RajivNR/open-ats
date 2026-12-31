/**
 * Live updates (migration 0130): one event stream per tab, shared by every
 * page that wants it. Events carry what changed (kind, job, candidate,
 * application), never the data; a page re-reads through its normal endpoint.
 */

import { useEffect, useRef } from "react";
import { useThrottled } from "./timing";

export type LiveEvent = { kind: string; job: string | null; candidate: string | null; application: string | null };
type Listener = (event: LiveEvent) => void;

const listeners = new Set<Listener>();
let source: EventSource | null = null;

function connect() {
  if (source || typeof EventSource === "undefined") return;
  source = new EventSource("/api/live", { withCredentials: true });
  source.onmessage = (message) => {
    let event: LiveEvent;
    try { event = JSON.parse(message.data) as LiveEvent; } catch { return; }
    for (const listener of listeners) listener(event);
  };
  // EventSource reconnects by itself; a 401 or 403 closes it, which is right.
}

function disconnect() {
  if (listeners.size || !source) return;
  source.close();
  source = null;
}

/**
 * Call `onChange` (at most once per `wait` ms) when an event matching
 * `matches` arrives. Pages pass their own reload function.
 */
export function useLiveUpdates(matches: (event: LiveEvent) => boolean, onChange: () => void, wait = 1500) {
  const latest = useRef({ matches, onChange });
  latest.current = { matches, onChange };
  // One change usually arrives as several events -- moving a card writes the
  // application, the decision and the stage counts -- so the reload waits out
  // `wait` and then happens once, rather than on the first event and again on
  // the rest. A hidden tab re-reads when it is looked at instead.
  const reload = useThrottled(() => {
    if (document.visibilityState !== "hidden") latest.current.onChange();
  }, wait, { leading: false });
  useEffect(() => {
    const listener: Listener = (event) => { if (latest.current.matches(event)) reload(); };
    listeners.add(listener);
    connect();
    return () => { listeners.delete(listener); disconnect(); };
  }, [reload]);
}

/** For tests: hand an event to every page listening. */
export function emitLiveEvent(event: LiveEvent) { for (const listener of listeners) listener(event); }
