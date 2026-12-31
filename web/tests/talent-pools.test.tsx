import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { CandidatePoolsCard, TalentPoolsPage, poolsApi, type PoolSummary } from "../src/pages/TalentPools";
import type { components } from "../src/api/schema";

type PoolDetail = components["schemas"]["PoolDetail"];

const summary = (over: Partial<PoolSummary> = {}): PoolSummary => ({
  id: "pool", name: "Future leads", description: "Strong, not now", members: 2,
  updated_at: "2026-09-19T10:00:00Z", ...over,
});

const detail = (over: Partial<PoolDetail> = {}): PoolDetail => ({
  id: "pool", name: "Future leads", description: "Strong, not now",
  members: [{
    candidate_id: "c1", name: "Ada Lovelace", headline: "Engineer at Analytical", city: "London",
    skills: ["Rust", "Postgres"], active_applications: 1, note: "Great final interview",
    added_at: "2026-09-18T10:00:00Z", added_by: "Dev Recruiter",
  }],
  ...over,
});

beforeEach(() => vi.restoreAllMocks());

function open(path: string) {
  render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path="/talent-pools" element={<TalentPoolsPage />} />
        <Route path="/talent-pools/:poolId" element={<TalentPoolsPage />} />
      </Routes>
    </MemoryRouter>,
  );
}

describe("talent pools", () => {
  it("lists the pools with how many people are in each", async () => {
    vi.spyOn(poolsApi, "list").mockResolvedValue([summary(), summary({ id: "two", name: "Designers", members: 1, description: null })]);
    open("/talent-pools");
    expect((await screen.findByText("Future leads")).textContent).toBe("Future leads");
    expect(screen.getByText(/2 people · Strong, not now/)).toBeTruthy();
    expect(screen.getByText("1 person")).toBeTruthy();
  });

  it("offers to create the first pool when there are none", async () => {
    vi.spyOn(poolsApi, "list").mockResolvedValue([]);
    const create = vi.spyOn(poolsApi, "create").mockResolvedValue(summary({ id: "new" }));
    vi.spyOn(poolsApi, "read").mockResolvedValue(detail({ id: "new" }));
    open("/talent-pools");
    fireEvent.click(await screen.findByRole("button", { name: "Create your first pool" }));
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "Future leads" } });
    fireEvent.change(screen.getByLabelText("What it’s for (optional)"), { target: { value: "Strong, not now" } });
    fireEvent.click(screen.getByRole("button", { name: "Create pool" }));
    await waitFor(() => expect(create).toHaveBeenCalledWith("Future leads", "Strong, not now"));
  });

  it("shows a member with why they are there and what they are doing now", async () => {
    vi.spyOn(poolsApi, "read").mockResolvedValue(detail());
    open("/talent-pools/pool");
    expect(await screen.findByText("Ada Lovelace")).toBeTruthy();
    expect(screen.getByText("“Great final interview”")).toBeTruthy();
    expect(screen.getByText("1 application")).toBeTruthy();
    expect(screen.getByText("Rust, Postgres")).toBeTruthy();
  });

  it("adds only people who agreed, and names anyone refused", async () => {
    vi.spyOn(poolsApi, "read").mockResolvedValue(detail());
    vi.spyOn(poolsApi, "candidates").mockResolvedValue([
      { candidate_id: "c2", name: "Grace Hopper", headline: "Compilers", in_pool: false },
      { candidate_id: "c1", name: "Ada Lovelace", headline: null, in_pool: true },
    ]);
    const add = vi.spyOn(poolsApi, "add").mockResolvedValue({
      added: 1, already: 1,
      refused: [{ candidate_id: "c3", reason: "Has not agreed to be kept on file for other roles." }],
    });
    open("/talent-pools/pool");
    fireEvent.click(await screen.findByRole("button", { name: "Add people" }));
    const grace = await screen.findByRole("checkbox", { name: /Grace Hopper/ });
    expect((await screen.findByRole("checkbox", { name: /Ada Lovelace/ })).hasAttribute("disabled")).toBe(true);
    fireEvent.click(grace);
    fireEvent.change(screen.getByLabelText("Why they’re here (optional)"), { target: { value: "Wants a senior role" } });
    fireEvent.click(screen.getByRole("button", { name: "Add 1 person" }));
    await waitFor(() => expect(add).toHaveBeenCalledWith("pool", ["c2"], "Wants a senior role"));
    expect((await screen.findByRole("status")).textContent)
      .toBe("Added 1 person. 1 was already in the pool. 1 could not be added: Has not agreed to be kept on file for other roles.");
  });

  it("takes a person out of the pool without touching their record", async () => {
    vi.spyOn(poolsApi, "read").mockResolvedValue(detail());
    const remove = vi.spyOn(poolsApi, "removeMember").mockResolvedValue(undefined);
    open("/talent-pools/pool");
    fireEvent.click(await screen.findByRole("button", { name: "Remove Ada Lovelace" }));
    await waitFor(() => expect(remove).toHaveBeenCalledWith("pool", "c1"));
  });
});

describe("talent pools on a candidate's profile", () => {
  it("says plainly when the person has not agreed to be kept on file", async () => {
    vi.spyOn(poolsApi, "forCandidate").mockResolvedValue({ consented: false, pools: [] });
    vi.spyOn(poolsApi, "list").mockResolvedValue([summary()]);
    render(<MemoryRouter><CandidatePoolsCard candidateId="c1" /></MemoryRouter>);
    expect(await screen.findByText(/Hasn’t agreed to be kept on file/)).toBeTruthy();
    expect(screen.queryByLabelText("Add to a pool")).toBeNull();
  });

  it("offers the pools they are not in yet", async () => {
    vi.spyOn(poolsApi, "forCandidate").mockResolvedValue({ consented: true, pools: [summary()] });
    vi.spyOn(poolsApi, "list").mockResolvedValue([summary(), summary({ id: "two", name: "Designers" })]);
    const add = vi.spyOn(poolsApi, "add").mockResolvedValue({ added: 1, already: 0, refused: [] });
    render(<MemoryRouter><CandidatePoolsCard candidateId="c1" /></MemoryRouter>);
    const choice = await screen.findByLabelText("Add to a pool");
    expect([...(choice as HTMLSelectElement).options].map((o) => o.textContent)).toEqual(["Add to a pool…", "Designers"]);
    fireEvent.change(choice, { target: { value: "two" } });
    fireEvent.click(screen.getByRole("button", { name: "Add" }));
    await waitFor(() => expect(add).toHaveBeenCalledWith("two", ["c1"], ""));
  });

  it("stays out of the way for a role that cannot manage pools", async () => {
    vi.spyOn(poolsApi, "forCandidate").mockRejectedValue(new Error("403"));
    vi.spyOn(poolsApi, "list").mockResolvedValue([]);
    const { container } = render(<MemoryRouter><CandidatePoolsCard candidateId="c1" /></MemoryRouter>);
    await waitFor(() => expect(container.querySelector("section")).toBeNull());
  });
});
