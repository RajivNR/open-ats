/**
 * Two ways to stop something fast from calling something slow too often, and
 * which to reach for.
 *
 * **Debounce waits for quiet.** Nothing happens until the value has stopped
 * changing for `wait`. It is right when only the finished value matters and
 * the work is expensive: typing into a search box, where every keystroke but
 * the last is a request nobody wanted.
 *
 * **Throttle caps the rate.** The first call goes straight through and the
 * rest collapse into one per `wait`. It is right for a stream with no natural
 * end -- a drag, a scroll, a server pushing events -- where falling behind is
 * worse than skipping: you want to keep up, just not once per event.
 *
 * Both were hand-written in three places before this file (the candidate
 * search's typing delay, live.ts's event gate, MoreMenu's repositioning) and
 * each copy differed. The differences were all the same two bugs: a timer left
 * running after the component had gone, and a callback captured so early that
 * it ran against last render's state.
 */

import { useCallback, useEffect, useRef, useState } from "react";

/**
 * The value, once it has stopped changing for `wait`.
 *
 * Returns the first value straight away -- a screen should render what it has
 * rather than nothing for 200ms -- and then lags behind by `wait`.
 *
 * "Changing" means `!==`, so pass something comparable: a string, a number, or
 * several of them already joined. A fresh object every render never settles.
 */
export function useDebounced<T>(value: T, wait = 200): T {
  const [settled, setSettled] = useState(value);
  useEffect(() => {
    if (value === settled) return;
    const timer = window.setTimeout(() => setSettled(value), wait);
    return () => window.clearTimeout(timer);
    // `settled` is deliberately not a dependency: it changes when the timer
    // fires, and depending on it would start a second timer at that moment.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [value, wait]);
  return settled;
}

/**
 * `fn`, called at most once per `wait`, with the newest arguments.
 *
 * `leading` decides what happens to the first call of a burst. True -- the
 * default -- lets it through at once, which is what a gesture wants: the hand
 * has already moved, so the screen should move with it. False holds it for
 * `wait` instead, which is what a reload wants: an event saying something
 * changed is usually the first of several, and re-reading once they have all
 * arrived costs one request rather than two.
 *
 * The returned function keeps the same identity for the life of the component,
 * so it is safe as a dependency or an event listener. It always calls the
 * newest `fn` it was given, so no stale state is read.
 */
export function useThrottled<A extends unknown[]>(
  fn: (...args: A) => void,
  wait = 200,
  { leading = true }: { leading?: boolean } = {},
): (...args: A) => void {
  const latest = useRef(fn);
  latest.current = fn;
  const timer = useRef<number | undefined>(undefined);
  const pending = useRef<A | null>(null);
  const until = useRef(0);

  // A trailing call fired after unmount would set state on a dead component,
  // which is the bug every hand-written copy of this had.
  useEffect(() => () => { if (timer.current !== undefined) window.clearTimeout(timer.current); }, []);

  return useCallback((...args: A) => {
    const now = Date.now();
    if (leading && now >= until.current) {
      until.current = now + wait;
      latest.current(...args);
      return;
    }
    // Inside the window: remember the newest arguments and let the one timer
    // already running deliver them. Starting another would undo the cap.
    pending.current = args;
    if (timer.current !== undefined) return;
    timer.current = window.setTimeout(() => {
      timer.current = undefined;
      const queued = pending.current;
      pending.current = null;
      if (!queued) return;
      until.current = Date.now() + wait;
      latest.current(...queued);
    }, until.current > now ? until.current - now : wait);
  }, [wait, leading]);
}

/**
 * `fn`, called at most once per animation frame, with the newest arguments.
 *
 * For work that reads or writes layout -- repositioning a menu, following a
 * drag -- where the right rhythm is the browser's own. A `scroll` listener can
 * fire several times per frame and anything it does to the page is thrown away
 * before it is seen; a time-based throttle would either miss frames or waste
 * them.
 */
export function useFrameThrottled<A extends unknown[]>(fn: (...args: A) => void): (...args: A) => void {
  const latest = useRef(fn);
  latest.current = fn;
  const frame = useRef(0);
  const pending = useRef<A | null>(null);

  useEffect(() => () => { if (frame.current) cancelAnimationFrame(frame.current); }, []);

  return useCallback((...args: A) => {
    pending.current = args;
    if (frame.current) return;
    frame.current = requestAnimationFrame(() => {
      frame.current = 0;
      const queued = pending.current;
      pending.current = null;
      if (queued) latest.current(...queued);
    });
  }, []);
}
