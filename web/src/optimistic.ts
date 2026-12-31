/**
 * Changing something on screen before the server has agreed, and putting it
 * back if it refuses.
 *
 * A recruiter marking a thread handled, ticking a tag or moving a card is
 * saying what they have already decided. Waiting out a round trip before the
 * screen reflects it makes a decided thing feel undecided, and on a slow link
 * invites a second click on the same button. So the screen changes at once,
 * the request follows, and the only case that needs explaining is the one
 * where the server says no -- which is when the change is rolled back and the
 * reason is shown.
 *
 * That shape was proved on the board (`Board.tsx`), where a stage move applies
 * locally, keeps its own undo, and rolls back on refusal. This is that shape
 * where everything can reach it, with the two details it is easy to forget:
 *
 * - **One request per thing.** A second click on the same row while its first
 *   request is in flight is ignored, rather than sending the change twice.
 * - **The undo belongs to the change.** It is built while the old value is
 *   still in hand, not reconstructed afterwards from state that has moved on.
 *
 * Use it for a change the server will almost certainly accept and that is
 * cheap to undo. Not for anything that leaves the app -- sending an email,
 * extending an offer -- where showing it as done before it is, is a lie.
 */

import { useCallback, useRef, useState } from "react";
import type { Dispatch, SetStateAction } from "react";
import { errorMessage } from "./api/client";

/** How to put back what an optimistic change altered. */
export type Undo = () => void;

export type Optimistic = {
  /**
   * Apply a change at once, send it, and roll it back if the server refuses.
   * Resolves with what the server returned, or undefined if it refused or the
   * same `key` was already in flight.
   */
  run: <R>(options: {
    /** What is changing: a row id, or the name of the action for a lone control. */
    key: string;
    /** Change local state now; return how to put it back. */
    apply: () => Undo;
    /** The request. */
    send: () => Promise<R>;
    /** Shown if the failure carries no message of its own. */
    fallback: string;
    /** Given what the server returned, for replacing the guess with the truth. */
    then?: (result: R) => void;
  }) => Promise<R | undefined>;
  /** True while this key's request is in flight: for disabling its own control. */
  working: (key: string) => boolean;
  /** True while any request is in flight. */
  busy: boolean;
  /** The last refusal, already rolled back. */
  error: string | null;
  dismiss: () => void;
};

export function useOptimistic(): Optimistic {
  const [working, setWorking] = useState<readonly string[]>([]);
  const [error, setError] = useState<string | null>(null);
  // Checked and set in the same tick, so it cannot be state: two clicks in one
  // frame would both read the old value and both send.
  const inFlight = useRef(new Set<string>());

  const run = useCallback(
    async <R,>({ key, apply, send, fallback, then }: {
      key: string;
      apply: () => Undo;
      send: () => Promise<R>;
      fallback: string;
      then?: (result: R) => void;
    }): Promise<R | undefined> => {
      if (inFlight.current.has(key)) return undefined;
      inFlight.current.add(key);
      setWorking((keys) => [...keys, key]);
      setError(null);
      const undo = apply();
      try {
        const result = await send();
        then?.(result);
        return result;
      } catch (caught) {
        undo();
        setError(errorMessage(caught, fallback));
        return undefined;
      } finally {
        inFlight.current.delete(key);
        setWorking((keys) => keys.filter((other) => other !== key));
      }
    },
    [],
  );

  return {
    run,
    working: useCallback((key: string) => working.includes(key), [working]),
    busy: working.length > 0,
    error,
    dismiss: useCallback(() => setError(null), []),
  };
}

/**
 * Change one row of a list in place, returning how to put the old one back.
 *
 * `matches` has to find the row by something the change does not touch -- an
 * id -- because the undo uses it again to find the row it altered.
 */
export function patchRow<T>(
  set: Dispatch<SetStateAction<T[] | null>>,
  matches: (row: T) => boolean,
  change: (row: T) => T,
): Undo {
  let original: T | undefined;
  set((rows) => rows?.map((row) => {
    if (!matches(row)) return row;
    original = row;
    return change(row);
  }) ?? rows);
  return () => set((rows) => rows?.map((row) => (original !== undefined && matches(row) ? original : row)) ?? rows);
}

/**
 * Take one row off a list, returning how to put it back where it was.
 *
 * Restoring at the original index matters: a row that reappears at the bottom
 * of a list it was ninth in reads as a different row.
 */
export function dropRow<T>(
  set: Dispatch<SetStateAction<T[] | null>>,
  matches: (row: T) => boolean,
): Undo {
  let original: T | undefined;
  let at = -1;
  set((rows) => {
    if (!rows) return rows;
    const index = rows.findIndex(matches);
    if (index < 0) return rows;
    at = index;
    original = rows[index];
    return [...rows.slice(0, index), ...rows.slice(index + 1)];
  });
  return () => set((rows) => {
    if (!rows || original === undefined || at < 0) return rows;
    return [...rows.slice(0, at), original, ...rows.slice(at)];
  });
}

/** Put a row at the top of a list, returning how to take it off again. */
export function addRow<T>(set: Dispatch<SetStateAction<T[] | null>>, row: T): Undo {
  set((rows) => [row, ...(rows ?? [])]);
  return () => set((rows) => rows?.filter((other) => other !== row) ?? rows);
}
