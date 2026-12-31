import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useLocation } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { api, type Board as BoardData, type Identity, type SearchResults } from "../src/api/client";
import { tagsApi, type TagChipData, type TagRow } from "../src/api/tags";
import { AuthProvider } from "../src/auth";
import { CandidateTags, TagSettings } from "../src/components/CandidateTags";
import { Board } from "../src/pages/Board";
import { Search } from "../src/pages/Search";

const chip = (id: string, name: string, colour = "grey"): TagChipData => ({ id, name, colour });
const row = (id: string, name: string, candidates = 1, colour = "grey"): TagRow => ({ id, name, colour, candidates });

const me: Identity = {
  user_id: "user", email: "recruiter@example.test", full_name: "Riley Recruiter",
  org_id: "org", role: "recruiter", can_view_eeo: false, expires_at: "2026-10-30T12:00:00Z",
};

beforeEach(() => {
  vi.spyOn(api, "me").mockResolvedValue(me);
});

describe("a candidate's tags", () => {
  it("adds a tag by name, offering the ones already in use, and removes one", async () => {
    vi.spyOn(tagsApi, "forCandidate").mockResolvedValue([chip("t1", "Relocating", "blue")]);
    vi.spyOn(tagsApi, "list").mockResolvedValue([row("t1", "Relocating"), row("t2", "Silver medallist", 4)]);
    const add = vi.spyOn(tagsApi, "add").mockResolvedValue([chip("t1", "Relocating", "blue"), chip("t2", "Silver medallist")]);
    const take = vi.spyOn(tagsApi, "take").mockResolvedValue([chip("t2", "Silver medallist")]);
    const { container } = render(<CandidateTags candidateId="c1" canEdit />);

    expect(await screen.findByText("Relocating")).toBeTruthy();
    expect(container.querySelector(".tag-chip.tag-blue")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "+ Add tag" }));
    const input = screen.getByLabelText("Tag name");
    // Only tags the person does not have yet are suggested.
    await waitFor(() => expect([...container.querySelectorAll("datalist option")].map(o => o.getAttribute("value"))).toEqual(["Silver medallist"]));
    fireEvent.change(input, { target: { value: " Silver medallist " } });
    fireEvent.click(screen.getByRole("button", { name: "Add tag" }));
    await waitFor(() => expect(add).toHaveBeenCalledWith("c1", "Silver medallist"));
    expect(await screen.findByText("Silver medallist")).toBeTruthy();
    expect(screen.queryByLabelText("Tag name")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Remove tag Relocating" }));
    await waitFor(() => expect(take).toHaveBeenCalledWith("c1", "t1"));
    await waitFor(() => expect(screen.queryByText("Relocating")).toBeNull());
  });

  it("shows tags without controls to someone who cannot edit, and nothing when there are none", async () => {
    vi.spyOn(tagsApi, "forCandidate").mockResolvedValueOnce([chip("t1", "Strong")]).mockResolvedValueOnce([]);
    const view = render(<CandidateTags candidateId="c1" canEdit={false} />);
    expect(await screen.findByText("Strong")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Add tag|Remove tag/ })).toBeNull();
    view.rerender(<CandidateTags candidateId="c2" canEdit={false} />);
    await waitFor(() => expect(screen.queryByRole("group", { name: "Tags" })).toBeNull());
  });

  it("says why a tag could not be added", async () => {
    vi.spyOn(tagsApi, "forCandidate").mockResolvedValue([]);
    vi.spyOn(tagsApi, "list").mockResolvedValue([]);
    vi.spyOn(tagsApi, "add").mockRejectedValue(new Error("You cannot change this candidate's tags."));
    render(<CandidateTags candidateId="c1" canEdit />);
    fireEvent.click(await screen.findByRole("button", { name: "+ Add tag" }));
    fireEvent.change(screen.getByLabelText("Tag name"), { target: { value: "Mine" } });
    fireEvent.click(screen.getByRole("button", { name: "Add tag" }));
    expect((await screen.findByRole("alert")).textContent).toBe("You cannot change this candidate's tags.");
  });
});

describe("the organization's tags in Settings", () => {
  it("adds, edits and deletes tags", async () => {
    const list = vi.spyOn(tagsApi, "list").mockResolvedValue([row("t1", "Relocating", 3, "blue")]);
    const create = vi.spyOn(tagsApi, "create").mockResolvedValue(row("t2", "Strong", 0, "green"));
    const change = vi.spyOn(tagsApi, "change").mockResolvedValue(row("t1", "Moving", 3, "teal"));
    const remove = vi.spyOn(tagsApi, "remove").mockResolvedValue(undefined);
    render(<TagSettings />);
    expect(await screen.findByText("3 candidates")).toBeTruthy();

    fireEvent.change(screen.getByLabelText("New tag"), { target: { value: "Strong" } });
    fireEvent.change(screen.getByLabelText("Color for the new tag"), { target: { value: "green" } });
    fireEvent.click(screen.getByRole("button", { name: "Add tag" }));
    await waitFor(() => expect(create).toHaveBeenCalledWith("Strong", "green"));

    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    fireEvent.change(screen.getByLabelText("Rename Relocating"), { target: { value: "Moving" } });
    fireEvent.change(screen.getByLabelText("Color for Relocating"), { target: { value: "teal" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(change).toHaveBeenCalledWith("t1", { name: "Moving", colour: "teal" }));

    fireEvent.click(await screen.findByRole("button", { name: "Remove the tag Relocating" }));
    fireEvent.click(screen.getByRole("button", { name: "Confirm remove" }));
    await waitFor(() => expect(remove).toHaveBeenCalledWith("t1"));
    expect(list).toHaveBeenCalledTimes(4);
  });
});

function board(): BoardData {
  return {
    job_id: "job",
    columns: ["Review", "Hired"].map((stage_name, index) => ({
      job_stage_id: `stage-${index}`, stage_name, stage_position: index,
      is_terminal: index === 1, applications: 0, avg_days_in_stage: null, oldest_days_in_stage: null,
    })),
    cards: [
      { application_id: "a1", candidate_id: "c1", candidate_name: "Ada", job_stage_id: "stage-0", days_in_stage: 1,
        applied_at: "2026-09-08T12:00:00Z", tags: [chip("t1", "Relocating", "blue"), chip("t2", "Silver medallist")] },
      { application_id: "a2", candidate_id: "c2", candidate_name: "Grace", job_stage_id: "stage-0", days_in_stage: 1,
        applied_at: "2026-09-08T12:00:00Z", tags: [] },
    ],
    can_manage: true,
  };
}

describe("tags on the board", () => {
  it("combines search and waiting filters and limits bulk selection to visible people", async () => {
    const data = board();
    data.cards[0]!.days_in_stage = 8;
    data.cards[1]!.days_in_stage = 7;
    vi.spyOn(api, "board").mockResolvedValue(data);
    const advance = vi.spyOn(api, "advance");
    render(<MemoryRouter><AuthProvider><Board jobId="job" /></AuthProvider></MemoryRouter>);
    await screen.findByRole("link", { name: "Ada" });
    fireEvent.click(screen.getByRole("button", { name: "Waiting over 7 days" }));
    expect(screen.queryByRole("link", { name: "Grace" })).toBeNull();
    const search = screen.getByRole("searchbox", { name: "Find a candidate" });
    fireEvent.change(search, { target: { value: " ADA " } });
    fireEvent.keyDown(search, { key: "a" });
    expect(advance).not.toHaveBeenCalled();
    expect(screen.getByRole("link", { name: "Ada" })).toBeTruthy();
    fireEvent.click(screen.getByText("Bulk actions", { selector: "summary" }));
    fireEvent.click(screen.getByRole("button", { name: "Select first 1" }));
    expect(screen.getByRole("button", { name: "Apply to 1 candidate" })).toBeTruthy();
    fireEvent.change(search, { target: { value: "Grace" } });
    expect(screen.queryByRole("link", { name: "Grace" })).toBeNull();
    expect(screen.getByText(/No candidates match these filters/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Apply to 0 candidates" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Clear filters" }));
    expect(screen.getByRole("link", { name: "Grace" })).toBeTruthy();
  });

  beforeEach(() => {
    vi.spyOn(api, "reasonCodes").mockResolvedValue([]);
  });

  it("shows a card's tags and narrows the board to one", async () => {
    vi.spyOn(api, "board").mockResolvedValue(board());
    render(<MemoryRouter><AuthProvider><Board jobId="job" /></AuthProvider></MemoryRouter>);
    const ada = (await screen.findByRole("link", { name: "Ada" })).closest("li")!;
    expect(within(ada).getByText("Relocating")).toBeTruthy();
    expect(screen.getByText("2 active", { exact: false })).toBeTruthy();

    fireEvent.change(screen.getByLabelText("Filter by tag"), { target: { value: "t2" } });
    expect(screen.queryByRole("link", { name: "Grace" })).toBeNull();
    expect(screen.getByRole("link", { name: "Ada" })).toBeTruthy();
    expect(screen.getByText("1 of 2 active", { exact: false })).toBeTruthy();
  });

  it("tags the selected people, making the tag when it is new", async () => {
    vi.spyOn(api, "board").mockResolvedValue(board());
    vi.spyOn(tagsApi, "list").mockResolvedValue([row("t1", "Relocating")]);
    const create = vi.spyOn(tagsApi, "create").mockResolvedValue(row("t9", "Q4 shortlist", 0));
    const tagMany = vi.spyOn(tagsApi, "tagMany").mockResolvedValue({ added: 1, already: 0, refused: ["c2"] });
    render(<MemoryRouter><AuthProvider><Board jobId="job" /></AuthProvider></MemoryRouter>);
    await screen.findByRole("link", { name: "Ada" });

    fireEvent.click(screen.getByText("Bulk actions"));
    fireEvent.click(screen.getByRole("button", { name: "Select first 2" }));
    fireEvent.change(screen.getByLabelText("Action"), { target: { value: "tag" } });
    fireEvent.change(screen.getByLabelText("Tag to add"), { target: { value: "Q4 shortlist" } });
    fireEvent.click(screen.getByRole("button", { name: "Apply to 2 candidates" }));

    await waitFor(() => expect(tagMany).toHaveBeenCalledWith("t9", ["c1", "c2"]));
    expect(create).toHaveBeenCalledWith("Q4 shortlist", "grey");
    expect(await screen.findByText("Tagged 1 person. 1 could not be tagged: you cannot edit their profile.")).toBeTruthy();
  });
});

function results(): SearchResults {
  return {
    query: "", total: 1, limit: 25, offset: 0,
    hits: [{
      candidate_id: "c1", name: "Ada Lovelace", email: null, headline: null, current_title: null,
      current_company: null, city: null, skills: [], active_applications: 0, last_activity_at: null,
      unreviewed: 0, rank: 0, tags: [chip("t1", "Relocating", "blue")],
    }],
  };
}

function Address() {
  return <output data-testid="address">{useLocation().search}</output>;
}

describe("searching by tag", () => {
  it("narrows the search to a tag, keeps it in the address and shows the chips", async () => {
    vi.spyOn(tagsApi, "list").mockResolvedValue([row("t1", "Relocating"), row("t2", "Strong")]);
    const search = vi.spyOn(api, "searchCandidates").mockResolvedValue(results());
    render(<MemoryRouter initialEntries={["/candidates?tag=t1"]}><AuthProvider>
      <Routes><Route path="/candidates" element={<><Search /><Address /></>} /></Routes>
    </AuthProvider></MemoryRouter>);

    expect(await screen.findByText("Relocating", { selector: ".tag-chip" })).toBeTruthy();
    await waitFor(() => expect(search).toHaveBeenCalledWith(expect.objectContaining({ tag_id: "t1" }), expect.any(AbortSignal)));
    const filter = await screen.findByLabelText("Filter by tag") as HTMLSelectElement;
    await waitFor(() => expect(filter.value).toBe("t1"));

    fireEvent.change(filter, { target: { value: "t2" } });
    await waitFor(() => expect(search).toHaveBeenLastCalledWith(expect.objectContaining({ tag_id: "t2" }), expect.any(AbortSignal)));
    expect(screen.getByTestId("address").textContent).toBe("?tag=t2");
  });
});
