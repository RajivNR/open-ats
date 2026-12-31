/**
 * Loading something from the API, with the four states it can be in.
 *
 * Nearly every screen needs the same four: nothing yet, loading, loaded, and
 * failed with something to show the person. Written by hand each time it comes
 * out as a `(data, error, busy)` trio plus a counter to retry with, and each
 * copy gets one detail slightly different -- usually forgetting that a reply
 * can arrive after the screen has gone, which sets state on a dead component
 * and, worse, can show one screen's error on another.
 *
 * `useLoad` is that trio, once. It was already written inside Dashboard.tsx;
 * this is the same hook where everything can reach it.
 *
 * Converting a screen is mechanical but not free, so it happens as screens are
 * touched rather than all at once. New screens should start here.
 */

import { useEffect, useState } from "react";
import { errorMessage } from "./api/client";

export type Loaded<T> = {
  /** What came back, or null until it does. */
  data: T | null;
  /** Empty unless the load failed, in which case it is worth showing. */
  error: string;
  /** True while a load is in flight and nothing has been shown yet. */
  loading: boolean;
  /** Load it again, after a failure or a change elsewhere. */
  retry: () => void;
  /** Replace what is held, for a call that already returned the new value. */
  set: (value: T) => void;
};

export function useLoad<T>(
  load: () => Promise<T>,
  fallback: string,
  { enabled = true, deps = [] as unknown[] } = {},
): Loaded<T> {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(enabled);
  const [version, setVersion] = useState(0);

  useEffect(() => {
    if (!enabled) return;
    // Guards against a reply that arrives after this screen has gone: without
    // it, React warns, and a stale error can land on whatever replaced it.
    let live = true;
    setError("");
    setLoading(true);
    load()
      .then((value) => { if (live) { setData(value); setLoading(false); } })
      .catch((caught) => { if (live) { setError(errorMessage(caught, fallback)); setLoading(false); } });
    return () => { live = false; };
    // The loader is rebuilt every render, so it cannot be a dependency; the
    // caller says what it actually depends on.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [version, enabled, ...deps]);

  return { data, error, loading, retry: () => setVersion((value) => value + 1), set: setData };
}
