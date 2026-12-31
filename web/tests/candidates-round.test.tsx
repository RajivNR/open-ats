import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as client from "../src/api/client";
import { candidatesApi, type ActivityEvent, type DuplicatePair, type SavedSearch } from "../src/api/candidates";
import { outreachApi } from "../src/api/outreach";
import { tagsApi } from "../src/api/tags";
import { CandidateActivity, dayHeading } from "../src/components/CandidateActivity";
import { BulkBar } from "../src/components/CandidateBulk";
import { DuplicatesPage, likelyKeeper } from "../src/components/CandidateDuplicates";
import { JobRediscover } from "../src/components/JobRediscover";
import { SavedSearches } from "../src/components/SavedSearches";

vi.mock("../src/auth", () => ({
  useAuth: () => ({ identity: { user_id: "user", role: "admin", org_id: "org", email: "me@example.test", full_name: "Me" } }),
  useIdentity: () => ({ user_id: "user", role: "admin", org_id: "org", email: "me@example.test", full_name: "Me" }),
}));

afterEach(() => vi.restoreAllMocks());

const event = (over: Partial<ActivityEvent>): ActivityEvent => ({
  kind: "note", at: new Date().toISOString(), title: "Note", detail: null, actor: "Riley",
  job_title: null, application_id: null, tab: "notes", ...over,
});

describe("a person's activity", () => {
  it("groups entries by day, filters by kind, opens the tab, and pages back", async () => {
    const yesterday = new Date(Date.now() - 86_400_000).toISOString();
    const load = vi.spyOn(candidatesApi, "activity")
      .mockResolvedValueOnce({
        events: [
          event({ title: "Note", detail: "Strong answers" }),
          event({ kind: "application", title: "Rejected", detail: "Skills gap", job_title: "Engineer", tab: "applications", at: yesterday }),
        ],
        next_before: yesterday, counts: { note: 1, application: 3 },
      })
      .mockResolvedValueOnce({ events: [event({ kind: "application", title: "Applied", tab: "applications", at: "2026-01-02T10:00:00Z" })], next_before: null, counts: {} })
      .mockResolvedValue({ events: [event({ title: "Note" })], next_before: null, counts: { note: 1, application: 3 } });
    const open = vi.fn();
    render(<CandidateActivity candidateId="c1" onOpenTab={open} />);

    expect(await screen.findByRole("heading", { name: "Today" })).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Yesterday" })).toBeTruthy();
    expect(screen.getByText("Engineer · by Riley", { exact: false })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Rejected" }));
    expect(open).toHaveBeenCalledWith("applications");

    fireEvent.click(screen.getByRole("button", { name: "Show older" }));
    expect(await screen.findByRole("button", { name: "Applied" })).toBeTruthy();
    expect(load).toHaveBeenLastCalledWith("c1", { kinds: [], before: yesterday });

    fireEvent.click(screen.getByRole("button", { name: /Notes/ }));
    await waitFor(() => expect(load).toHaveBeenLastCalledWith("c1", { kinds: ["note"] }));
  });

  it("names today and yesterday, and dates the rest", () => {
    const now = new Date(2026, 9, 17, 9);
    expect(dayHeading(new Date(2026, 9, 17, 1).toISOString(), now)).toBe("Today");
    expect(dayHeading(new Date(2026, 9, 16, 23).toISOString(), now)).toBe("Yesterday");
    expect(dayHeading(new Date(2026, 9, 1).toISOString(), now)).not.toMatch(/day/);
  });
});

const side = (id: string, over: Partial<DuplicatePair["first"]> = {}): DuplicatePair["first"] => ({
  candidate_id: id, name: `Ada ${id}`, emails: [`${id}@example.test`], phones: ["07700 900123"],
  current_title: null, current_company: null, city: null, applications: 0, live_applications: 0,
  created_at: "2026-01-01T00:00:00Z", ...over,
});
const pair = (over: Partial<DuplicatePair> = {}): DuplicatePair => ({
  first: side("a"), second: side("b", { applications: 2 }), reasons: ["phone"],
  reason_labels: ["Same phone number"], blocked: false, ...over,
});

describe("possible duplicates", () => {
  it("keeps the record with more history by default and merges the other into it", async () => {
    expect(likelyKeeper(pair()).candidate_id).toBe("b");
    vi.spyOn(candidatesApi, "duplicates").mockResolvedValue([pair()]);
    const merge = vi.spyOn(client.api, "mergeCandidate").mockResolvedValue({} as client.Profile);
    render(<MemoryRouter><DuplicatesPage /></MemoryRouter>);
    expect(await screen.findByText("Same phone number")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Merge into Ada b" }));
    await waitFor(() => expect(merge).toHaveBeenCalledWith("b", "a"));
    expect(await screen.findByText(/Merged Ada a into Ada b/)).toBeTruthy();
    expect(screen.getByText("No likely duplicates")).toBeTruthy();
  });

  it("marks two records as different people, and cannot merge a pair in the same job", async () => {
    vi.spyOn(candidatesApi, "duplicates").mockResolvedValue([pair({ blocked: true })]);
    const dismiss = vi.spyOn(candidatesApi, "notTheSame").mockResolvedValue(undefined);
    render(<MemoryRouter><DuplicatesPage /></MemoryRouter>);
    expect(((await screen.findByRole("button", { name: /Merge into/ })) as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByText(/Close one of those applications before merging/)).toBeTruthy();
    fireEvent.click(screen.getAllByRole("radio")[0]!);
    expect(screen.getByRole("button", { name: "Merge into Ada a" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Not the same person" }));
    await waitFor(() => expect(dismiss).toHaveBeenCalledWith("a", "b"));
  });
});

const saved = (over: Partial<SavedSearch> = {}): SavedSearch => ({
  id: "s1", name: "Engineers", filters: { job: "job-1" }, alert: false, new_count: 3,
  last_viewed_at: "2026-10-10T00:00:00Z", created_at: "2026-10-01T00:00:00Z", ...over,
});

describe("saved searches", () => {
  it("opens one showing who is new, and saves the search on screen", async () => {
    vi.spyOn(candidatesApi, "savedSearches").mockResolvedValue([saved()]);
    vi.spyOn(candidatesApi, "openSearch").mockResolvedValue({ filters: { job: "job-1" }, new_since: "2026-10-10T00:00:00Z" });
    const save = vi.spyOn(candidatesApi, "saveSearch").mockResolvedValue(saved({ id: "s2", name: "Python", new_count: 0, alert: true }));
    const opened = vi.fn();
    render(<SavedSearches current={{ q: "python" }} canSave onOpen={opened} />);
    fireEvent.click(await screen.findByRole("button", { name: /Engineers/ }));
    await waitFor(() => expect(opened).toHaveBeenCalledWith({ job: "job-1" }, "2026-10-10T00:00:00Z"));
    expect(screen.queryByText("3 new")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Save this search" }));
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "Python" } });
    fireEvent.click(screen.getByLabelText("Email me when new people match"));
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(save).toHaveBeenCalledWith({ name: "Python", filters: { q: "python" }, alert: true }));
    expect(await screen.findByText(/at most once a day/)).toBeTruthy();
  });

  it("turns the email on from Manage", async () => {
    vi.spyOn(candidatesApi, "savedSearches").mockResolvedValue([saved({ new_count: 0 })]);
    const change = vi.spyOn(candidatesApi, "changeSearch").mockResolvedValue(saved({ alert: true, new_count: 0 }));
    render(<SavedSearches current={{}} canSave={false} onOpen={vi.fn()} />);
    fireEvent.click(await screen.findByRole("button", { name: "Manage" }));
    fireEvent.click(screen.getByLabelText("Email me about new people"));
    await waitFor(() => expect(change).toHaveBeenCalledWith("s1", { alert: true }));
  });
});

describe("acting on many people", () => {
  beforeEach(() => {
    vi.spyOn(client.api, "jobs").mockResolvedValue([
      { job_id: "job-1", reference: "ENG-1", title: "Engineer", status: "open" } as client.JobSummary,
      { job_id: "job-2", reference: "OLD", title: "Closed one", status: "closed" } as client.JobSummary,
    ]);
  });

  it("adds them to a job and names who could not be added", async () => {
    const bulk = vi.spyOn(candidatesApi, "bulk").mockResolvedValue({
      done: 1, skipped: [{ candidate_id: "b", name: "Ben", reason: "This candidate already has a live application for this job." }],
    });
    render(<BulkBar picked={[{ id: "a", name: "Ana" }, { id: "b", name: "Ben" }]} onClear={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Add to a job" }));
    const job = await screen.findByLabelText("Job");
    await waitFor(() => expect(within(job).queryByText("Closed one · OLD")).toBeNull());
    fireEvent.change(job, { target: { value: "job-1" } });
    fireEvent.click(screen.getByRole("button", { name: "Add them" }));
    await waitFor(() => expect(bulk).toHaveBeenCalledWith({ action: "job", job_id: "job-1", candidate_ids: ["a", "b"] }));
    expect(await screen.findByText("Added 1 person to Engineer, as prospects.")).toBeTruthy();
    expect(screen.getByText(/already has a live application/)).toBeTruthy();
  });

  it("tags them, and asks for the job a sequence is about", async () => {
    vi.spyOn(tagsApi, "list").mockResolvedValue([{ id: "t1", name: "Strong", colour: "green" } as never]);
    const tag = vi.spyOn(tagsApi, "tagMany").mockResolvedValue({ added: 2, already: 0, refused: [] });
    vi.spyOn(outreachApi, "sequences").mockResolvedValue([{ id: "seq", name: "Backend outreach", names_job: true } as never]);
    render(<BulkBar picked={[{ id: "a", name: "Ana" }, { id: "b", name: "Ben" }]} onClear={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Tag" }));
    fireEvent.change(await screen.findByLabelText("Tag"), { target: { value: "t1" } });
    await screen.findByRole("option", { name: "Strong" });
    fireEvent.change(screen.getByLabelText("Tag"), { target: { value: "t1" } });
    fireEvent.click(screen.getByRole("button", { name: "Tag them" }));
    await waitFor(() => expect(tag).toHaveBeenCalledWith("t1", ["a", "b"]));
    expect(await screen.findByText("Tagged 2 people Strong.")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Start outreach" }));
    await screen.findByRole("option", { name: "Backend outreach" });
    fireEvent.change(screen.getByLabelText("Sequence"), { target: { value: "seq" } });
    expect(screen.getByLabelText("The job it is about")).toBeTruthy();
  });
});

describe("rediscovering people for a job", () => {
  it("shows the rule, each person's reasons, and adds one as a prospect", async () => {
    vi.spyOn(candidatesApi, "rediscover").mockResolvedValue({
      job_title: "Backend Engineer",
      looked_for: { skills: ["python"], title_words: ["backend"], places: ["London"] },
      people: [{
        candidate_id: "ana", name: "Ana Walk", headline: "Backend Developer at Stripe", city: "London", score: 13,
        reasons: ["Skills the job asks for: python", "Reached interviews for Platform Engineer"],
        skills: ["python"], kept_on_file: true, pools: [], in_process_for: null, hired_as: null, last_activity_at: null,
      }],
    });
    const post = vi.spyOn(client, "request").mockResolvedValue({});
    const added = vi.fn();
    render(<MemoryRouter><JobRediscover jobId="job-1" onAdded={added} /></MemoryRouter>);
    expect(await screen.findByText("13 points")).toBeTruthy();
    expect(screen.getByText("Reached interviews for Platform Engineer")).toBeTruthy();
    expect(screen.getByText("Agreed to be kept on file")).toBeTruthy();
    expect(screen.getByText("python")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Add to this job" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/candidates/ana/applications",
      { method: "POST", body: JSON.stringify({ job_id: "job-1", is_prospect: true }) }));
    expect(await screen.findByText("Added as a prospect")).toBeTruthy();
    expect(added).toHaveBeenCalled();

    fireEvent.click(screen.getByLabelText("Tick Ana Walk"));
    expect(screen.getByRole("region", { name: "Act on the people ticked" })).toBeTruthy();
  });
});

describe("the duplicates page route", () => {
  it("is reachable", async () => {
    vi.spyOn(candidatesApi, "duplicates").mockResolvedValue([]);
    render(<MemoryRouter initialEntries={["/candidates/duplicates"]}><Routes><Route path="/candidates/duplicates" element={<DuplicatesPage />} /></Routes></MemoryRouter>);
    expect(await screen.findByRole("heading", { name: "Possible duplicates" })).toBeTruthy();
  });
});
