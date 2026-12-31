/**
 * Demo mode (src/ats/demo.py): who to sign in as on the sign-in page, and a
 * banner saying the workspace is read-only and resets nightly.
 */

import { useEffect, useState } from "react";
import { request } from "./api/client";
import type { components } from "./api/schema";

export type DemoInfo = components["schemas"]["DemoInfo"];

let cached: Promise<DemoInfo> | null = null;

/** Asked once per page load; any failure means "not a demo". */
export function loadDemo(): Promise<DemoInfo> {
  cached ??= request<DemoInfo>("/demo").catch(() => ({ enabled: false, password: null, personas: [], reset_hour_utc: null }));
  return cached;
}

/** For tests. */
export function resetDemoCache() { cached = null; }

export function useDemo(): DemoInfo | null {
  const [info, setInfo] = useState<DemoInfo | null>(null);
  useEffect(() => {
    let live = true;
    void loadDemo().then(result => { if (live) setInfo(result); });
    return () => { live = false; };
  }, []);
  return info;
}

const roleLabels: Record<string, string> = {
  recruiter: "Recruiter", hiring_manager: "Hiring manager", interviewer: "Interviewer", admin: "Administrator", owner: "Owner",
};

function resetTime(hour: number | null | undefined): string {
  return hour == null ? "every night" : `every night at ${String(hour).padStart(2, "0")}:00 UTC`;
}

export function DemoSignIn({ busy, onPick }: { busy: boolean; onPick: (email: string, password: string) => void }) {
  const demo = useDemo();
  if (!demo?.enabled || !demo.password) return null;
  const password = demo.password;
  return <section className="demo-sign-in" aria-labelledby="demo-sign-in-title">
    <h2 id="demo-sign-in-title">Try the demo</h2>
    <p>Sign in as one of the demo team. It is read-only and resets {resetTime(demo.reset_hour_utc)}.</p>
    <ul>{demo.personas.map(persona => <li key={persona.email}>
      <button type="button" className="secondary" disabled={busy} onClick={() => onPick(persona.email, password)}>
        Sign in as {persona.name}
      </button>
      <span className="muted">{roleLabels[persona.role] ?? persona.role}. {persona.description}</span>
    </li>)}</ul>
  </section>;
}

export function DemoBanner() {
  const demo = useDemo();
  if (!demo?.enabled) return null;
  return <p className="demo-banner" role="note">
    <strong>Demo.</strong> Everything here is made up. Changes are switched off, and it resets {resetTime(demo.reset_hour_utc)}.
  </p>;
}
