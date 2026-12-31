import { careersSiteApi, type SiteStep } from "./api/careersSite";
import { sourcesApi, type Arrival } from "./api/sources";

/*
 * How a visitor reached the careers site (migration 0082): a tracking link's
 * code (?src=), campaign tags (utm_*), and the host of the page that linked
 * here. Noted on arrival and kept for the visit, so it survives the step from
 * the job list to a job page, then sent with the application.
 *
 * Only the referring host is kept, never the full address, and nothing leaves
 * the browser until the person applies, except counts: one against a tracking
 * link they followed, and one for each step of the visit (countStep).
 */

const TAGS = ["utm_source", "utm_medium", "utm_campaign", "utm_content", "utm_term"] as const;
const CODE = /^[A-Za-z0-9]{8,16}$/;
const HOST = /^[a-z0-9.-]{1,253}$/;

const arrivalKey = (slug: string) => `ats.arrival.${slug}`;
const visitKey = (slug: string, code: string) => `ats.visited.${slug}.${code}`;

/** What an address and a referring page say about an arrival, or null when they say nothing. */
export function arrivalFrom(search: string, referrer: string, ownHost: string): Arrival | null {
  const params = new URLSearchParams(search);
  const arrival: Arrival = {};
  const code = params.get("src")?.trim();
  if (code && CODE.test(code)) arrival.link = code;
  for (const tag of TAGS) {
    const value = params.get(tag)?.trim();
    if (value) arrival[tag] = value.slice(0, 100);
  }
  if (referrer) {
    try {
      const host = new URL(referrer).hostname.toLowerCase();
      if (host && host !== ownHost.toLowerCase() && HOST.test(host)) arrival.referrer_host = host;
    } catch {
      // Not an address; nothing to learn from it.
    }
  }
  return Object.keys(arrival).length ? arrival : null;
}

function read(slug: string): Arrival | null {
  try {
    const raw = window.sessionStorage.getItem(arrivalKey(slug));
    return raw ? (JSON.parse(raw) as Arrival) : null;
  } catch {
    return null;
  }
}

function write(slug: string, arrival: Arrival): void {
  try {
    window.sessionStorage.setItem(arrivalKey(slug), JSON.stringify(arrival));
  } catch {
    // Storage blocked: the arrival is still sent if they apply from this page.
  }
}

function firstVisit(slug: string, code: string): boolean {
  try {
    if (window.sessionStorage.getItem(visitKey(slug, code))) return false;
    window.sessionStorage.setItem(visitKey(slug, code), "1");
  } catch {
    // Without storage, count it; a refresh may count twice.
  }
  return true;
}

// Kept in memory too, for a browser that refuses session storage.
const lastSeen = new Map<string, Arrival | null>();

/**
 * Note how this visit arrived, and count a followed tracking link once.
 *
 * The first answer is kept for the visit, except that an address carrying its
 * own link or tags replaces it: that is the newest thing the person clicked.
 */
export function noteArrival(slug: string): void {
  const seen = arrivalFrom(window.location.search, document.referrer, window.location.hostname);
  const stored = read(slug);
  const fromAddress = !!seen && (!!seen.link || TAGS.some((tag) => !!seen[tag]));
  if (seen && (fromAddress || !stored)) {
    write(slug, seen);
    lastSeen.set(slug, seen);
  } else if (!lastSeen.get(slug)) {
    lastSeen.set(slug, stored);
  }
  if (seen?.link && firstVisit(slug, seen.link)) {
    void sourcesApi.visit(slug, seen.link).catch(() => undefined);
  }
}

/** The arrival to send with an application, if anything was noted. */
export function arrivalFor(slug: string): Arrival | undefined {
  return read(slug) ?? lastSeen.get(slug) ?? undefined;
}

const stepKey = (slug: string, event: SiteStep, jobId: string | null) => `ats.step.${slug}.${event}.${jobId ?? "site"}`;

/**
 * Count one step of this visit for careers site analytics (migration 0096):
 * the list, a job, starting to apply, each step of the form. Once per visit,
 * with where the visit came from. No cookie, and nothing about the person.
 */
export function countStep(slug: string, event: SiteStep, jobId: string | null = null): void {
  try {
    const key = stepKey(slug, event, jobId);
    if (window.sessionStorage.getItem(key)) return;
    window.sessionStorage.setItem(key, "1");
  } catch {
    // Without storage, count it; a refresh may count twice.
  }
  void careersSiteApi.step(slug, event, jobId, arrivalFor(slug)).catch(() => undefined);
}
