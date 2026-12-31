import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useLocation, useNavigate } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { api, type Identity, type JobSummary, type SearchResults } from "../src/api/client";
import { stagesApi } from "../src/api/stages";
import { tagsApi } from "../src/api/tags";
import { AuthProvider } from "../src/auth";
import { browseDetail, browseListUrl } from "../src/candidateBrowse";
import { Search } from "../src/pages/Search";
import { candidatesApi } from "../src/api/candidates";

const me: Identity = {
  user_id: "user", email: "recruiter@example.test", full_name: "Riley Recruiter",
  org_id: "org", role: "recruiter", can_view_eeo: false, expires_at: "2026-10-30T12:00:00Z",
};

const job = (job_id: string, title: string) => ({ job_id, title, reference: job_id.toUpperCase(), status: "open" }) as JobSummary;

const results: SearchResults = { query: "", total: 0, limit: 25, offset: 0, hits: [] };

function Address() {
  return <output data-testid="address">{useLocation().search}</output>;
}

beforeEach(() => {
  vi.spyOn(api, "me").mockResolvedValue(me);
  vi.spyOn(tagsApi, "list").mockResolvedValue([]);
  vi.spyOn(api, "jobs").mockResolvedValue([job("j1", "Backend Engineer"), job("j2", "Designer")]);
  vi.spyOn(api, "candidateOptions").mockResolvedValue({ sources: [{ id: "s1", name: "Referral" }] });
  vi.spyOn(stagesApi, "forJob").mockResolvedValue({
    can_edit: false, reason: null, pipeline_name: null,
    stages: [{ id: "st1", name: "Applied", kind: "applied", current: 1, ever: 1 },
      { id: "st2", name: "Hired", kind: "hired", current: 0, ever: 0 }],
  });
});

describe("filtering candidates", () => {
  it("restores query and skill on browser Back and Forward without overwriting the address", async () => {
    const search = vi.spyOn(api, "searchCandidates").mockResolvedValue(results);
    function History() {
      const navigate = useNavigate();
      return <><button onClick={() => navigate(-1)}>Go back</button><button onClick={() => navigate(1)}>Go forward</button><Address /></>;
    }
    render(<MemoryRouter initialEntries={["/candidates?q=Ada&skill=SQL", "/candidates?q=Grace&skill=Python"]} initialIndex={1}>
      <AuthProvider><Search /><History /></AuthProvider>
    </MemoryRouter>);
    await waitFor(() => expect(search).toHaveBeenLastCalledWith(expect.objectContaining({ q: "Grace", skill: "Python" }), expect.any(AbortSignal)));
    fireEvent.click(screen.getByRole("button", { name: "Go back" }));
    await waitFor(() => expect((screen.getByLabelText("Search candidates") as HTMLInputElement).value).toBe("Ada"));
    await waitFor(() => expect(search).toHaveBeenLastCalledWith(expect.objectContaining({ q: "Ada", skill: "SQL" }), expect.any(AbortSignal)));
    expect(screen.getByTestId("address").textContent).toBe("?q=Ada&skill=SQL");
    fireEvent.click(screen.getByRole("button", { name: "Go forward" }));
    await waitFor(() => expect((screen.getByLabelText("Search candidates") as HTMLInputElement).value).toBe("Grace"));
    await waitFor(() => expect(search).toHaveBeenLastCalledWith(expect.objectContaining({ q: "Grace", skill: "Python" }), expect.any(AbortSignal)));
  });

  it("preserves a space the reviewer is typing while updating the search address", async () => {
    const search = vi.spyOn(api, "searchCandidates").mockResolvedValue(results);
    render(<MemoryRouter><AuthProvider><Search /><Address /></AuthProvider></MemoryRouter>);
    const input = await screen.findByLabelText("Search candidates") as HTMLInputElement;
    fireEvent.change(input, { target: { value: "Senior " } });
    await waitFor(() => expect(search).toHaveBeenLastCalledWith(expect.objectContaining({ q: "Senior " }), expect.any(AbortSignal)));
    expect(input.value).toBe("Senior ");
    await waitFor(() => expect(screen.getByTestId("address").textContent).toBe("?q=Senior"));
    expect(input.value).toBe("Senior ");
  });
  it("opens advanced filters and shows how many are active", async () => {
    vi.spyOn(api, "searchCandidates").mockResolvedValue(results);
    render(<MemoryRouter initialEntries={["/candidates"]}><AuthProvider><Search /></AuthProvider></MemoryRouter>);

    const toggle = await screen.findByRole("button", { name: "Filters" });
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(toggle);
    expect(toggle.getAttribute("aria-expanded")).toBe("true");
    fireEvent.change(screen.getByLabelText("Status"), { target: { value: "active" } });
    await waitFor(() => expect(toggle.textContent).toContain("1"));
    fireEvent.click(toggle);
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
  });

  it("reads filters from the address, sends them to search and keeps changes in the address", async () => {
    const search = vi.spyOn(api, "searchCandidates").mockResolvedValue(results);
    render(<MemoryRouter initialEntries={["/candidates?status=rejected&job=j1"]}><AuthProvider>
      <Routes><Route path="/candidates" element={<><Search /><Address /></>} /></Routes>
    </AuthProvider></MemoryRouter>);

    await waitFor(() => expect(search).toHaveBeenCalledWith(expect.objectContaining({ status_filter: "rejected", job_id: "j1" }), expect.any(AbortSignal)));
    const stage = screen.getByLabelText("Stage") as HTMLSelectElement;
    await waitFor(() => expect(stagesApi.forJob).toHaveBeenCalledWith("j1"));
    await screen.findByRole("option", { name: "Applied" });
    fireEvent.change(stage, { target: { value: "st1" } });
    await waitFor(() => expect(search).toHaveBeenLastCalledWith(expect.objectContaining({ stage_id: "st1", job_id: "j1" }), expect.any(AbortSignal)));

    // Another job's stages are not this one's: picking a job clears the stage.
    await screen.findByRole("option", { name: "Designer · J2" });
    fireEvent.change(screen.getByLabelText("Job"), { target: { value: "j2" } });
    await waitFor(() => expect(screen.getByTestId("address").textContent).toBe("?status=rejected&job=j2"));

    fireEvent.change(screen.getByLabelText("Source"), { target: { value: "s1" } });
    fireEvent.change(screen.getByLabelText("Skill"), { target: { value: "Python" } });
    await waitFor(() => expect(search).toHaveBeenLastCalledWith(expect.objectContaining({
      status_filter: "rejected", job_id: "j2", source_id: "s1", skill: "Python",
    }), expect.any(AbortSignal)));
    expect(search.mock.lastCall?.[0]).not.toHaveProperty("stage_id");
    await waitFor(() => expect(screen.getByTestId("address").textContent).toBe("?status=rejected&job=j2&source=s1&skill=Python"));

    fireEvent.click(screen.getAllByRole("button", { name: "Clear filters" })[0]!);
    await waitFor(() => expect(screen.getByTestId("address").textContent).toBe(""));
    expect((screen.getByLabelText("Skill") as HTMLInputElement).value).toBe("");
  });

  it("asks for a job before a stage", async () => {
    vi.spyOn(api, "searchCandidates").mockResolvedValue(results);
    render(<MemoryRouter initialEntries={["/candidates"]}><AuthProvider><Search /></AuthProvider></MemoryRouter>);
    const stage = await screen.findByLabelText("Stage") as HTMLSelectElement;
    expect(stage.disabled).toBe(true);
    expect(screen.getByRole("option", { name: "Pick a job first" })).toBeTruthy();
  });

  it("restores the result page from the address and resets it when filters change", async () => {
    const search = vi.spyOn(api, "searchCandidates").mockImplementation(async options => ({ ...results, total: 60, offset: options.offset ?? 0 }));
    render(<MemoryRouter initialEntries={["/candidates?q=Python&offset=25"]}><AuthProvider><Search /><Address /></AuthProvider></MemoryRouter>);
    await waitFor(() => expect(search).toHaveBeenLastCalledWith(expect.objectContaining({ q: "Python", offset: 25 }), expect.any(AbortSignal)));
    fireEvent.change(screen.getByLabelText("Search candidates"), { target: { value: "SQL" } });
    // The address is written by the keystroke, so the page it was on is
    // dropped at once; the search follows after the typing pause.
    expect(screen.getByTestId("address").textContent).not.toContain("offset");
    await waitFor(() => expect(search).toHaveBeenLastCalledWith(expect.objectContaining({ q: "SQL", offset: 0 }), expect.any(AbortSignal)));
  });

  it("writes the address as the recruiter types, rather than after the pause", async () => {
    // Regression: the address used to be written by the same delayed effect as
    // the search. Route components load lazily, so this page stays mounted
    // while the next one loads -- and opening a candidate during the pause let
    // the waiting address write land afterwards and put the recruiter back on
    // the list, losing the profile they had just opened.
    vi.spyOn(api, "searchCandidates").mockResolvedValue(results);
    render(<MemoryRouter initialEntries={["/candidates"]}><AuthProvider><Search /><Address /></AuthProvider></MemoryRouter>);
    await screen.findByLabelText("Search candidates");
    fireEvent.change(screen.getByLabelText("Search candidates"), { target: { value: "Ada" } });
    // No waiting: in the same tick as the keystroke.
    expect(screen.getByTestId("address").textContent).toBe("?q=Ada");
  });

  it("opens slow pinned searches and another pin without remounting, showing all saved matches", async () => {
    vi.spyOn(candidatesApi, "savedSearches").mockResolvedValue([]);
    const open = vi.spyOn(candidatesApi, "openSearch").mockImplementation(async id => {
      await new Promise(resolve => setTimeout(resolve, 350));
      return { filters: { q: id === "one" ? "Python" : "SQL" }, new_since: "2026-10-30T00:00:00Z" };
    });
    const search = vi.spyOn(api, "searchCandidates").mockResolvedValue(results);
    function SwitchPin() { const navigate = useNavigate(); return <button onClick={() => navigate("/candidates?saved=two&show=all")}>Another pin</button>; }
    render(<MemoryRouter initialEntries={["/candidates?saved=one&show=all"]}><AuthProvider><Search /><Address /><SwitchPin /></AuthProvider></MemoryRouter>);
    await waitFor(() => expect(search).toHaveBeenLastCalledWith(expect.objectContaining({ q: "Python" }), expect.any(AbortSignal)));
    expect(search.mock.calls.some(([options]) => options.new_since)).toBe(false);
    fireEvent.click(screen.getByRole("button", { name: "Another pin" }));
    await waitFor(() => expect(search).toHaveBeenLastCalledWith(expect.objectContaining({ q: "SQL" }), expect.any(AbortSignal)));
    expect(open).toHaveBeenCalledWith("two");
  });

  it("returns a profile's back link to the filtered list", () => {
    const list = { q: "", unreviewed: false, filters: { status: "hired", job: "j1" }, total: 3, start: 0, ids: ["a", "b", "c"] };
    expect(browseListUrl(list)).toBe("/candidates?status=hired&job=j1");
    expect(browseDetail(list)).toBe("filtered");
  });
});
