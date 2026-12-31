import { useCallback, useSyncExternalStore } from "react";
import { useAuth } from "./auth";

const EVENT = "ats.workspace-preferences";
const temporary = new Map<string, string>();
function subscribe(callback: () => void) {
  window.addEventListener(EVENT, callback);
  window.addEventListener("storage", callback);
  return () => { window.removeEventListener(EVENT, callback); window.removeEventListener("storage", callback); };
}

/** Browser preferences belong to one user in one organization, never to a device-wide account. */
export function useWorkspacePreference<T>(name: string, fallback: T, valid: (value: unknown) => value is T): [T, (value: T) => void] {
  const { identity } = useAuth();
  const key = `ats.ui.${identity?.org_id ?? "anonymous"}.${identity?.user_id ?? "anonymous"}.${name}`;
  const snapshot = useCallback(() => {
    if (temporary.has(key)) return temporary.get(key)!;
    try { return localStorage.getItem(key); } catch { return null; }
  }, [key]);
  const raw = useSyncExternalStore(subscribe, snapshot, () => null);
  let value = fallback;
  try { const parsed: unknown = raw ? JSON.parse(raw) : null; if (valid(parsed)) value = parsed; } catch { /* obsolete preferences use the defaults */ }
  const set = (next: T) => {
    const encoded = JSON.stringify(next);
    try { localStorage.setItem(key, encoded); temporary.delete(key); } catch { temporary.set(key, encoded); }
    window.dispatchEvent(new Event(EVENT));
  };
  return [value, set];
}
