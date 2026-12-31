import { act, renderHook, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { api, type SearchResults } from "../src/api/client";
import { browseBackLabel, browseDetail, browseListUrl, profileIdOf, rememberList, rememberListAround, saveBrowse, useCandidateBrowse } from "../src/candidateBrowse";

const page = (ids: string[], total: number, offset = 0) =>
  ({ hits: ids.map(candidate_id => ({ candidate_id })), total, offset, limit: 25 }) as unknown as SearchResults;

beforeEach(() => {
  vi.restoreAllMocks();
  sessionStorage.clear();
});

describe("moving between candidates", () => {
  it("keeps the new-since cutoff when paging through profiles and returning to search", async () => {
    const since = "2026-10-23T10:00:00Z";
    saveBrowse({ q: "Python", unreviewed: false, since, total: 30, start: 0, ids: ["a", "b"] });
    const search = vi.spyOn(api, "searchCandidates").mockResolvedValue(page(["c"], 30, 2));
    const { result } = renderHook(() => useCandidateBrowse("b"));
    expect(new URL(browseListUrl(result.current.list), "http://ats.test").searchParams.get("since")).toBe(since);
    await act(async () => { expect(await result.current.next()).toBe("c"); });
    expect(search).toHaveBeenCalledWith(expect.objectContaining({ new_since: since, offset: 2 }));
  });
  it("steps through the list the reviewer came from", async () => {
    saveBrowse({ q: "python", unreviewed: false, total: 3, start: 0, ids: ["a", "b", "c"] });
    const search = vi.spyOn(api, "searchCandidates");
    const { result } = renderHook(() => useCandidateBrowse("b"));
    expect(result.current.position).toBe(2);
    expect(await result.current.next()).toBe("c");
    expect(await result.current.previous()).toBe("a");
    expect(search).not.toHaveBeenCalled();
  });

  it("loads the next page when the reviewer reaches the end of this one", async () => {
    saveBrowse({ q: "", unreviewed: true, total: 30, start: 0, ids: ["a", "b"] });
    const search = vi.spyOn(api, "searchCandidates").mockResolvedValue(page(["c", "d"], 30, 2));
    const { result } = renderHook(() => useCandidateBrowse("b"));
    let next: string | null = null;
    await act(async () => { next = await result.current.next(); });
    expect(next).toBe("c");
    expect(search).toHaveBeenCalledWith({ q: "", offset: 2, limit: 25, unreviewed_only: true });
    expect(JSON.parse(sessionStorage.getItem("ats.candidate-browse")!).ids).toEqual(["a", "b", "c", "d"]);
  });

  it("offers nothing past the last candidate", async () => {
    saveBrowse({ q: "", unreviewed: false, total: 2, start: 0, ids: ["a", "b"] });
    const search = vi.spyOn(api, "searchCandidates");
    const { result } = renderHook(() => useCandidateBrowse("b"));
    expect(await result.current.next()).toBeNull();
    expect(search).not.toHaveBeenCalled();
  });

  it("falls back to the whole talent pool when a profile is opened directly", async () => {
    vi.spyOn(api, "searchCandidates").mockResolvedValue(page(["x", "y", "z"], 3));
    const { result } = renderHook(() => useCandidateBrowse("y"));
    await waitFor(() => expect(result.current.position).toBe(2));
    expect(result.current.list?.total).toBe(3);
  });

  it("returns to the same search", () => {
    expect(browseListUrl({ q: "rust", unreviewed: true, total: 1, start: 0, ids: ["a"] })).toBe("/candidates?q=rust&review=true");
    expect(browseListUrl(null)).toBe("/candidates");
  });
});

const A = "01a0d3e4-0000-7000-8000-00000000000a";
const B = "01a0d3e4-0000-7000-8000-00000000000b";
const C = "01a0d3e4-0000-7000-8000-00000000000c";
const saved = () => JSON.parse(sessionStorage.getItem("ats.candidate-browse")!);

function mount(html: string) {
  document.body.innerHTML = html;
  return (selector: string) => document.querySelector(selector)!;
}

describe("reviewing one by one from any list", () => {
  it("records the candidates listed beside the one opened, in the order shown", () => {
    const find = mount(`<section><h2>Screen</h2><ul>
      <li><a id="open" href="/candidates/${A}">Ana</a> <a href="/candidates/${A}?tab=notes">notes</a></li>
      <li><a href="/candidates/${B}?tab=interviews">Ben</a> <a href="/jobs/x">a job, not a person</a></li>
      <li><a href="/candidates/${C}">Cat</a></li></ul></section>`);
    rememberListAround(find("#open"), "/jobs/x?view=board");
    expect(saved()).toEqual({ kind: "fixed", label: "Screen", back: "/jobs/x?view=board", total: 3, start: 0, ids: [A, B, C] });
    expect(browseBackLabel(saved())).toBe("Back to Screen");
    expect(browseListUrl(saved())).toBe("/jobs/x?view=board");
    expect(browseDetail(saved())).toBeNull();
  });

  it("prefers a list's own name, and leaves search and lone links alone", () => {
    const find = mount(`<table data-candidate-list="Design and product talent"><tbody>
        <tr><td><a id="pool" href="/candidates/${A}">Ana</a></td></tr><tr><td><a href="/candidates/${B}">Ben</a></td></tr></tbody></table>
      <ul data-candidate-list="search"><li><a id="search" href="/candidates/${A}">Ana</a></li><li><a href="/candidates/${C}">Cat</a></li></ul>
      <ul><li><a id="alone" href="/candidates/${C}">Cat</a></li></ul>`);
    rememberListAround(find("#pool"), "/talent-pools/p");
    expect(saved().label).toBe("Design and product talent");
    rememberListAround(find("#search"), "/candidates");
    rememberListAround(find("#alone"), "/");
    expect(saved().ids).toEqual([A, B]);
    expect(profileIdOf(`/candidates/${A}?tab=notes`)).toBe(A);
    expect(profileIdOf("/candidates/new")).toBeNull();
  });

  it("records a whole list paged in the browser, and steps only within it", async () => {
    window.history.replaceState(null, "", "/jobs/j/applications?page=2");
    rememberList("Applications", [A, B, B, C]);
    expect(saved()).toMatchObject({ kind: "fixed", label: "Applications", back: "/jobs/j/applications?page=2", total: 3, ids: [A, B, C] });
    const search = vi.spyOn(api, "searchCandidates");
    const { result } = renderHook(() => useCandidateBrowse(C));
    expect(result.current.position).toBe(3);
    expect(await result.current.previous()).toBe(B);
    expect(await result.current.next()).toBeNull();
    expect(search).not.toHaveBeenCalled();
  });
});
