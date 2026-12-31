/**
 * Moving through candidates one at a time.
 *
 * Wherever a reviewer opens a profile from a list (a board column, a job's
 * applications, a talent pool, the Overview, a report), the profile offers the
 * previous and next person in that same list and a way back to it. Two kinds:
 *
 * - The Candidates search records its query, and the profile fetches further
 *   pages in the same order as the reviewer reaches the end of what is loaded.
 * - Any other list is recorded when one of its candidate links is clicked:
 *   the people listed alongside, in the order shown (rememberListAround).
 *
 * Someone who opens a profile directly gets the whole talent pool in its
 * default order. Kept in sessionStorage: it belongs to this tab's review
 * session, and a reload should not lose the reviewer's place.
 */

import { useCallback, useEffect, useState } from "react";
import { api, type SearchHit } from "./api/client";

export type CandidateOrder = "relevance" | "name" | "activity";
export function sortCandidatePage(hits: SearchHit[], order: CandidateOrder = "relevance"): SearchHit[] {
  return [...hits].sort((a, b) => order === "name" ? (a.name ?? "").localeCompare(b.name ?? "")
    : order === "activity" ? (b.last_activity_at ?? "").localeCompare(a.last_activity_at ?? "") : 0);
}

const KEY = "ats.candidate-browse";
const PAGE = 25;

/** Filters on the Candidates page beyond the search box, tag and review: address name → API name. */
export const SEARCH_FILTERS = {
  status: "status_filter", job: "job_id", stage: "stage_id", source: "source_id", skill: "skill",
} as const;
export type SearchFilter = keyof typeof SEARCH_FILTERS;

export type SearchList = {
  kind?: "search";
  q: string;
  unreviewed: boolean;
  /** The tag the list was narrowed to, if any. */
  tag?: string;
  /** Candidates added/applied after this cutoff, including saved-search alerts. */
  since?: string;
  /** The other filters, under their address names: status, job, stage, source, skill. */
  filters?: Partial<Record<SearchFilter, string>>;
  pageOrder?: CandidateOrder;
  total: number;
  /** `total` is a floor: a blank search stops counting 1,000 ahead. */
  capped?: boolean;
  /** Offset of ids[0] within the full result list. */
  start: number;
  ids: string[];
};

/** The candidates listed on some page, as they were shown when one was opened. */
export type FixedList = {
  kind: "fixed";
  /** What the list was called on its page: "Screen", "Waiting longest", a pool's name. */
  label: string;
  /** The page it was on, to go back to. */
  back: string;
  total: number;
  start: 0;
  ids: string[];
};

export type BrowseList = SearchList | FixedList;

export function saveBrowse(list: BrowseList) {
  try { sessionStorage.setItem(KEY, JSON.stringify(list)); } catch { /* private mode: browsing still works per page */ }
}

function readBrowse(): BrowseList | null {
  try {
    const raw = sessionStorage.getItem(KEY);
    return raw ? JSON.parse(raw) as BrowseList : null;
  } catch {
    return null;
  }
}

/** Where the back link goes: the list the reviewer came from. */
export function browseListUrl(list: BrowseList | null, position?: number | null): string {
  if (!list) return "/candidates";
  if (list.kind === "fixed") return list.back;
  const params = new URLSearchParams();
  if (list.q) params.set("q", list.q);
  if (list.unreviewed) params.set("review", "true");
  if (list.tag) params.set("tag", list.tag);
  if (list.since) params.set("since", list.since);
  for (const [name, value] of Object.entries(list.filters ?? {})) if (value) params.set(name, value);
  const offset = position ? Math.floor((position - 1) / PAGE) * PAGE : list.start;
  if (offset > 0) params.set("offset", String(offset));
  const text = params.toString();
  return text ? `/candidates?${text}` : "/candidates";
}

/** The back link's words: "All candidates", or the list the reviewer came from. */
export function browseBackLabel(list: BrowseList | null): string {
  return list?.kind === "fixed" ? `Back to ${list.label}` : "All candidates";
}

/** What the count beside "3 of 14" adds about the list, if anything. */
export function browseDetail(list: BrowseList): string | null {
  // The back link already names a page's list.
  if (list.kind === "fixed") return null;
  if (list.q) return `“${list.q}”`;
  if (Object.values(list.filters ?? {}).some(Boolean) || list.tag || list.since) return "filtered";
  return list.unreviewed ? "needs review" : null;
}

const PROFILE = /^\/candidates\/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})(?:[?#]|$)/i;

/** The candidate a link opens, or null when it does not open a profile. */
export function profileIdOf(href: string | null): string | null {
  return href ? PROFILE.exec(href)?.[1]?.toLowerCase() ?? null : null;
}

function listLabel(container: Element): string {
  const named = (container as HTMLElement).dataset?.candidateList;
  if (named) return named;
  const heading = container.closest("section, article, .card, [role=region]")?.querySelector("h1, h2, h3");
  const text = heading?.textContent?.replace(/\s+/g, " ").trim();
  return text || "the list";
}

/**
 * Record the list a candidate link sits in, so the profile it opens can step
 * through the rest. The list is the nearest container marked
 * data-candidate-list, else the nearest list or table. A link alone in its
 * list leaves the previous list in place; a search list records itself.
 */
export function rememberListAround(link: Element, back: string): void {
  const container = link.closest("[data-candidate-list]") ?? link.closest("ul, ol, tbody, table");
  if (!container || (container as HTMLElement).dataset?.candidateList === "search") return;
  const ids: string[] = [];
  container.querySelectorAll("a[href]").forEach((anchor) => {
    const id = profileIdOf(anchor.getAttribute("href"));
    if (id && !ids.includes(id)) ids.push(id);
  });
  if (ids.length < 2) return;
  saveBrowse({ kind: "fixed", label: listLabel(container), back, total: ids.length, start: 0, ids });
}

/**
 * Record a whole list a page holds, beyond the rows on screen: a list paged in
 * the browser passes every row that matches its filters. Runs after the click
 * capture in the app shell, so it replaces what that recorded.
 */
export function rememberList(label: string, ids: string[]): void {
  const unique = ids.filter((id, index) => ids.indexOf(id) === index);
  if (unique.length < 2) return;
  saveBrowse({ kind: "fixed", label, back: window.location.pathname + window.location.search,
    total: unique.length, start: 0, ids: unique });
}

/** The API's parameters for the filters a list was made with. */
export function searchFilterParams(filters: SearchList["filters"]): Record<string, string> {
  const params: Record<string, string> = {};
  for (const [name, value] of Object.entries(filters ?? {})) {
    if (value) params[SEARCH_FILTERS[name as SearchFilter]] = value;
  }
  return params;
}

async function fetchPage(list: Pick<SearchList, "q" | "unreviewed" | "tag" | "filters" | "since" | "pageOrder">, offset: number) {
  const result = await api.searchCandidates({
    q: list.q, offset, limit: PAGE, unreviewed_only: list.unreviewed, tag_id: list.tag,
    ...searchFilterParams(list.filters),
    ...(list.since ? { new_since: list.since } : {}),
  });
  return { total: result.total, capped: result.total_capped, ids: sortCandidatePage(result.hits, list.pageOrder).map(hit => hit.candidate_id) };
}

/** A list's size as shown: "1,000+" when the count stopped early. */
export function countLabel(total: number, capped?: boolean) {
  return `${total.toLocaleString()}${capped ? "+" : ""}`;
}

export type Browse = {
  list: BrowseList | null;
  /** 1-based position in the full list, or null when this candidate is not in it. */
  position: number | null;
  previous: () => Promise<string | null>;
  next: () => Promise<string | null>;
};

export function useCandidateBrowse(candidateId: string): Browse {
  const [list, setList] = useState<BrowseList | null>(() => readBrowse());

  // Opened directly (a link, a bookmark): fall back to everyone, first page.
  useEffect(() => {
    if (list?.ids.includes(candidateId)) return;
    let live = true;
    const fallback = { q: "", unreviewed: false };
    fetchPage(fallback, 0).then(page => {
      if (!live || !page.ids.includes(candidateId)) return;
      const next = { ...fallback, total: page.total, capped: page.capped, start: 0, ids: page.ids };
      saveBrowse(next);
      setList(next);
    }).catch(() => { /* no neighbours to offer; the profile still works */ });
    return () => { live = false; };
  }, [candidateId, list]);

  const index = list ? list.ids.indexOf(candidateId) : -1;
  const position = list && index >= 0 ? list.start + index + 1 : null;

  const step = useCallback(async (direction: 1 | -1): Promise<string | null> => {
    if (!list || index < 0) return null;
    const target = index + direction;
    if (target >= 0 && target < list.ids.length) return list.ids[target]!;
    // A page's list is whole as it was shown; only a search has more to fetch.
    if (list.kind === "fixed") return null;
    // Past the loaded page: fetch the neighbouring one in the same order.
    const offset = direction > 0 ? list.start + list.ids.length : Math.max(list.start - PAGE, 0);
    if ((direction > 0 && offset >= list.total) || (direction < 0 && list.start === 0)) return null;
    const page = await fetchPage(list, offset);
    if (!page.ids.length) return null;
    const merged: SearchList = direction > 0
      ? { ...list, total: page.total, capped: page.capped, ids: [...list.ids, ...page.ids] }
      : { ...list, total: page.total, capped: page.capped, start: offset, ids: [...page.ids.slice(0, list.start - offset), ...list.ids] };
    saveBrowse(merged);
    setList(merged);
    return direction > 0 ? page.ids[0]! : merged.ids[merged.ids.indexOf(candidateId) - 1] ?? null;
  }, [list, index, candidateId]);

  return { list, position, previous: () => step(-1), next: () => step(1) };
}
