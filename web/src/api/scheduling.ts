/**
 * Candidate self-scheduling: links a candidate books from, and the weekly hours
 * those links can offer times from.
 */

import { request } from "./client";
import type { components } from "./schema";

export type SchedulingOptions = components["schemas"]["SchedulingOptions"];
export type SchedulingPreview = components["schemas"]["SchedulingPreview"];
export type NewSchedulingRequest = components["schemas"]["NewSchedulingRequest"];
export type SchedulingRequestRow = components["schemas"]["SchedulingRequestRow"];
export type IssuedLink = components["schemas"]["IssuedLink"];
export type MyAvailability = components["schemas"]["MyAvailability"];
export type WeeklyHoursRow = components["schemas"]["WeeklyHoursRow"];
export type PublicScheduling = components["schemas"]["PublicScheduling"];
export type Slot = components["schemas"]["Slot"];

function post<T>(path: string, body: unknown): Promise<T> {
  return request<T>(path, { method: "POST", body: JSON.stringify(body) });
}

/** The server answers with a path when the site address is not set; this page's origin is the same site. */
export function absoluteLink(link: string): string {
  return link.startsWith("/") ? window.location.origin + link : link;
}

export const scheduling = {
  requests: (applicationId: string) =>
    request<SchedulingRequestRow[]>(`/applications/${applicationId}/scheduling-requests`),
  preview: (applicationId: string, body: SchedulingOptions) =>
    post<SchedulingPreview>(`/applications/${applicationId}/scheduling-requests/preview`, body),
  create: (applicationId: string, body: NewSchedulingRequest) =>
    post<IssuedLink>(`/applications/${applicationId}/scheduling-requests`, body),
  reissue: (applicationId: string, requestId: string, emailCandidate: boolean) =>
    post<IssuedLink>(`/applications/${applicationId}/scheduling-requests/${requestId}/link`, {
      email_candidate: emailCandidate,
    }),
  cancel: (applicationId: string, requestId: string) =>
    post<SchedulingRequestRow[]>(`/applications/${applicationId}/scheduling-requests/${requestId}/cancel`, {}),
  myAvailability: () => request<MyAvailability>("/availability/me"),
  setMyAvailability: (body: MyAvailability) =>
    request<MyAvailability>("/availability/me", { method: "PUT", body: JSON.stringify(body) }),
  open: (token: string) => request<PublicScheduling>(`/scheduling/${encodeURIComponent(token)}`),
  book: (token: string, start: string) =>
    post<PublicScheduling>(`/scheduling/${encodeURIComponent(token)}/book`, { start }),
  candidateCancel: (token: string, reason: string | null) =>
    post<PublicScheduling>(`/scheduling/${encodeURIComponent(token)}/cancel`, { reason }),
};

/** The zone this browser is in, which is where a person reads times. */
export function browserTimeZone(): string {
  return Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
}

// Chrome lists some zones only under names since retired (Asia/Calcutta), so
// the names people look for today are added; PostgreSQL knows both.
const CURRENT_NAMES = ["Asia/Kolkata", "Asia/Kathmandu", "Asia/Ho_Chi_Minh", "Asia/Yangon", "Europe/Kyiv",
  "America/Argentina/Buenos_Aires", "America/Nuuk", "Atlantic/Faroe", "Pacific/Kanton"];
const RETIRED_NAMES = new Set(["Asia/Calcutta", "Asia/Katmandu", "Asia/Saigon", "Asia/Rangoon", "Europe/Kiev",
  "America/Buenos_Aires", "America/Godthab", "Atlantic/Faeroe", "Pacific/Enderbury"]);

const NOW_CALLED = new Map([...RETIRED_NAMES].map((old, i) => [old, CURRENT_NAMES[i]!]));

/** A zone's city and its everyday name: Kolkata, India Standard Time. */
function zoneParts(zone: string): { city: string; long: string } {
  const current = NOW_CALLED.get(zone) ?? zone;
  const city = current.split("/").pop()!.replace(/_/g, " ");
  let long = "";
  try {
    long = new Intl.DateTimeFormat("en-US", { timeZone: zone, timeZoneName: "long" })
      .formatToParts(new Date()).find(part => part.type === "timeZoneName")?.value ?? "";
  } catch {
    // A name this browser does not know: the city alone still reads.
  }
  return { city, long };
}

/** How a zone is named beside a time: India Standard Time, or Dubai time (GMT+04:00). */
export function zoneName(zone: string): string {
  if (zone === "UTC" || zone === "Etc/UTC") return "UTC";
  const { city, long } = zoneParts(zone);
  if (!long) return `${city} time`;
  return long.startsWith("GMT") ? `${city} time (${long})` : long;
}

/** How a zone is named in a list to choose from: Kolkata · India Standard Time. */
export function zoneOption(zone: string): string {
  if (zone === "UTC" || zone === "Etc/UTC") return "UTC";
  const { city, long } = zoneParts(zone);
  if (!long) return city;
  return long.startsWith("GMT") ? `${city} (${long})` : `${city} · ${long}`;
}

/** Every zone the browser knows, with the ones that matter to this person first. */
export function timeZones(...first: string[]): string[] {
  const intl = Intl as typeof Intl & { supportedValuesOf?: (key: string) => string[] };
  // Listing both names reads as two places; the retired one stays only when
  // it is already someone's setting or the browser's own (Chrome in India).
  const known = [...new Set([...(intl.supportedValuesOf?.("timeZone") ?? []), ...CURRENT_NAMES])]
    .filter(zone => !RETIRED_NAMES.has(zone)).sort();
  return [...new Set([...first, browserTimeZone(), "UTC", ...known])];
}

export function formatDay(value: string, timeZone?: string): string {
  return new Date(value).toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "long", timeZone });
}

export function formatTime(value: string, timeZone?: string): string {
  return new Date(value).toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit", timeZone });
}

/** Slots grouped under the day they fall on where they are read. */
export function byDay<T extends Slot>(slots: T[], timeZone?: string): [string, T[]][] {
  const days = new Map<string, T[]>();
  for (const slot of slots) {
    const day = formatDay(slot.start, timeZone);
    days.set(day, [...(days.get(day) ?? []), slot]);
  }
  return [...days.entries()];
}
