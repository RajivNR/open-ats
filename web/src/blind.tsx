/**
 * Blind review in the browser (migration 0127).
 *
 * Asked once per page load: does the person signed in review blind, and
 * whom have they revealed? Screens then show "Candidate 4F2A" in place of a
 * name, and hide photos, contact details and links, until that person
 * chooses to reveal the candidate. Revealing is kept and audit-logged.
 */

import { useEffect, useState } from "react";
import { request } from "./api/client";

type State = { applies: boolean; revealed: Set<string> };
let state: State | null = null;
let loading: Promise<void> | null = null;
const listeners = new Set<() => void>();
const notify = () => { for (const listener of listeners) listener(); };

function load(): Promise<void> {
  loading ??= request<{ applies: boolean; revealed: string[] }>("/blind-review")
    .then((found) => { state = { applies: !!found?.applies, revealed: new Set(found?.revealed ?? []) }; })
    .catch(() => { state = { applies: false, revealed: new Set() }; })
    .finally(notify);
  return loading;
}

/** For tests and after signing in as someone else. */
export function resetBlindReview() { state = null; loading = null; }

export function aliasFor(candidateId: string): string {
  return `Candidate ${candidateId.replace(/-/g, "").slice(-4).toUpperCase()}`;
}

export function useBlindReview() {
  const [, rerender] = useState(0);
  useEffect(() => {
    const listener = () => rerender((n) => n + 1);
    listeners.add(listener);
    if (!state) void load();
    return () => { listeners.delete(listener); };
  }, []);
  return {
    /** Whether this candidate's identity is hidden from me right now. */
    hidden: (candidateId: string | null | undefined) =>
      !!candidateId && !!state?.applies && !state.revealed.has(candidateId),
    name: (candidateId: string | null | undefined, name: string | null | undefined) =>
      candidateId && state?.applies && !state.revealed.has(candidateId) ? aliasFor(candidateId) : name ?? "Unnamed candidate",
    reveal: async (candidateId: string) => {
      await request(`/candidates/${candidateId}/reveal`, { method: "POST" });
      state?.revealed.add(candidateId);
      notify();
    },
  };
}

export function RevealIdentity({ candidateId }: { candidateId: string }) {
  const blind = useBlindReview();
  const [busy, setBusy] = useState(false);
  if (!blind.hidden(candidateId)) return null;
  return <p className="blind-note" role="note">
    Who this is stays hidden while you review, so the work is judged first.{" "}
    <button type="button" className="link" disabled={busy}
      onClick={() => { setBusy(true); void blind.reveal(candidateId).finally(() => setBusy(false)); }}>
      Show who this is</button>{" "}
    <span className="muted">(recorded)</span>
  </p>;
}
