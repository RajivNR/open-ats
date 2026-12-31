/**
 * Getting set up: the first things a new organization does before hiring for
 * real, on the Overview of owners and administrators.
 *
 * Each step is read from what exists (GET /api/overview/setup), so it is done
 * however it was done, and the list goes away once every step is. Someone who
 * would rather not see it can hide it; that is remembered on this browser only.
 */

import { useEffect, useState } from "react";
import { Link } from "react-router";
import { request } from "../api/client";
import type { components } from "../api/schema";
import { useAuth } from "../auth";
import { Icon } from "./ui";

export type SetupProgress = components["schemas"]["SetupProgress"];
type SetupKey = components["schemas"]["SetupStep"]["key"];

export const setupApi = { load: () => request<SetupProgress>("/overview/setup") };

const STEPS: Record<SetupKey, { title: string; why: string; to: string; action: string }> = {
  email: {
    title: "Set up email",
    why: "Invitations, interview times and offers reach people by email. Until it is set up they wait in the outbox.",
    to: "/integrations/email", action: "Set up email",
  },
  timezone: {
    title: "Choose your time zone",
    why: "Interview times, due dates and reports follow it. It stays UTC until you choose.",
    to: "/settings/organization", action: "Choose time zone",
  },
  team: {
    title: "Invite your team",
    why: "Recruiters, hiring managers and interviewers each see the jobs and candidates that are theirs.",
    to: "/settings/team", action: "Invite people",
  },
  careers_brand: {
    title: "Make the careers site yours",
    why: "Your logo, color and a few words about working with you, on the page candidates apply from.",
    to: "/settings/careers-site", action: "Edit careers site",
  },
  first_job: {
    title: "Publish your first job",
    why: "Create it, open it, and put it on your careers site so people can apply.",
    to: "/jobs/new", action: "Create a job",
  },
  candidate_emails: {
    title: "Turn on applicant emails",
    why: "Thank people for applying and tell those not going further. Both emails are written and waiting, switched off until you have read them.",
    to: "/settings/automation", action: "Review emails",
  },
};

export function SetupChecklist() {
  const { identity } = useAuth();
  const admin = !!identity && ["owner", "admin"].includes(identity.role);
  const hiddenKey = `ats.setup-hidden.${identity?.org_id ?? ""}.${identity?.user_id ?? ""}`;
  const [hidden, setHidden] = useState(() => { try { return !!localStorage.getItem(hiddenKey); } catch { return false; } });
  const [progress, setProgress] = useState<SetupProgress | null>(null);
  const [expanded, setExpanded] = useState(false);
  useEffect(() => {
    if (!admin || hidden) return;
    let live = true;
    // A checklist is a nudge, not the page: if it cannot load, the Overview goes on without it.
    setupApi.load().then((value) => { if (live) setProgress(value); }).catch(() => undefined);
    return () => { live = false; };
  }, [admin, hidden]);
  if (!admin || hidden || !progress) return null;
  const done = progress.steps.filter((step) => step.done).length;
  if (done === progress.steps.length) return null;
  const next = progress.steps.find((step) => !step.done)?.key;
  const hide = () => {
    try { localStorage.setItem(hiddenKey, "1"); } catch { /* hidden for this visit only */ }
    setHidden(true);
  };
  return <section className="panel setup-checklist" aria-labelledby="setup-title">
    <header className="panel-head">
      <div>
        <h2 id="setup-title">Get set up</h2>
        <p>{done} of {progress.steps.length} done. A few things to do before you hire for real.</p>
      </div>
      <div className="setup-controls"><button type="button" className="link" aria-expanded={expanded} aria-controls="setup-steps" onClick={() => setExpanded(value => !value)}>{expanded ? "Show next step" : "View all steps"}<Icon name="chevron-down" size={16}/></button><button type="button" className="link" onClick={hide}>Hide this list</button></div>
    </header>
    <ol id="setup-steps" className="setup-steps">
      {progress.steps.filter(step => expanded || step.key === next).map((step) => {
        const copy = STEPS[step.key];
        return <li key={step.key} className={step.done ? "done" : step.key === next ? "next" : undefined}>
          <span className="setup-mark" aria-hidden="true">{step.done ? <Icon name="check" size={16} /> : null}</span>
          <div className="setup-copy">
            <strong>{copy.title}</strong>{step.done && <span className="sr-only"> (done)</span>}
            {!step.done && <p>{copy.why}</p>}
          </div>
          {!step.done && <Link className={step.key === next ? "button" : "button secondary"} to={copy.to}>{copy.action}</Link>}
        </li>;
      })}
    </ol>
  </section>;
}
