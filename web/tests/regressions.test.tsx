import { StrictMode } from "react";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { api, ApiError, request, type Board as BoardData, type Identity, type JobApplicant, type JobDetail, type Profile, type SearchResults } from "../src/api/client";
import { AuthProvider } from "../src/auth";
import { Board } from "../src/pages/Board";
import { NewCandidatePage, Search } from "../src/pages/Search";
import { CandidateProfile } from "../src/pages/CandidateProfile";
import { JobPage } from "../src/pages/Jobs";
import { formatDate } from "../src/dates";

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (error: Error) => void;
  const promise = new Promise<T>((yes, no) => { resolve = yes; reject = no; });
  return { promise, resolve, reject };
}

function board(jobId = "job", name = "Ada"): BoardData {
  return {
    job_id: jobId,
    columns: ["Review", "Hired"].map((stage_name, index) => ({
      job_stage_id: `stage-${index}`, stage_name, stage_position: index,
      is_terminal: index === 1, applications: index === 0 ? 1 : 0,
      avg_days_in_stage: null, oldest_days_in_stage: null,
    })),
    cards: [{ application_id: "application", candidate_id: "candidate", candidate_name: name,
      job_stage_id: "stage-0", days_in_stage: 0, applied_at: "2026-09-08T12:00:00Z" }],
    can_manage: true,
  };
}

/** The recruiter the screens under test believe is signed in. */
function identity(role = "recruiter"): Identity {
  return {
    user_id: "user", email: "recruiter@example.com", full_name: "Ada Lovelace",
    org_id: "org", role, can_view_eeo: false, expires_at: "2026-09-30T12:00:00Z",
  };
}

// The screens read the signed-in role to decide which actions to offer, so
// they need the provider, not only the router.
function wrap(child: React.ReactNode) {
  return <MemoryRouter>
    <AuthProvider>{child}</AuthProvider>
  </MemoryRouter>;
}

beforeEach(() => {
  vi.spyOn(api, "me").mockResolvedValue(identity());
});

describe("board actions", () => {
  it("loads another stage page and keeps the full column total", async () => {
    const first = board();
    first.remaining = { "stage-0": 1 };
    first.next_after = { "stage-0": "application-1" };
    first.columns[0]!.applications = 2;
    const next = board("job", "Grace");
    next.columns = first.columns;
    next.cards[0]!.application_id = "application-2";
    next.cards[0]!.candidate_id = "candidate-2";
    const load = vi.spyOn(api, "board").mockResolvedValueOnce(first).mockResolvedValueOnce(next);
    render(wrap(<Board jobId="job" />));
    await screen.findByRole("link", { name: "Ada" });
    expect(within(screen.getByRole("heading", { name: "Review" }).parentElement!).getByText("2")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Load more (1 remaining)" }));
    await screen.findByRole("link", { name: "Grace" });
    expect(screen.getByRole("link", { name: "Ada" })).toBeTruthy();
    expect(load).toHaveBeenLastCalledWith("job", {
      stage_id: "stage-0", after: "application-1", query: "", tag_id: "", waiting_only: false,
    });
    expect(screen.queryByRole("button", { name: /Load more/ })).toBeNull();
  });

  it("searches beyond the loaded board page", async () => {
    const first = board();
    first.remaining = { "stage-0": 200 };
    const found = board("job", "Grace");
    const load = vi.spyOn(api, "board").mockResolvedValueOnce(first).mockResolvedValue(found);
    render(wrap(<Board jobId="job" />));
    await screen.findByRole("link", { name: "Ada" });
    fireEvent.change(screen.getByRole("searchbox"), { target: { value: "Grace" } });
    await screen.findByRole("link", { name: "Grace" });
    expect(load).toHaveBeenLastCalledWith("job", {
      query: "Grace", tag_id: "", waiting_only: false,
    });
  });

  // The bulk-disposition panel lists every candidate name again as a
  // checkbox label, so plain text queries are ambiguous. Card names are
  // links; the panel's are not.
  const cardLink = (name: string) => screen.getByRole("link", { name });
  const findCardLink = (name: string) => screen.findByRole("link", { name });
  const queryCardLink = (name: string) => screen.queryByRole("link", { name });

  beforeEach(() => {
    vi.spyOn(api, "reasonCodes").mockResolvedValue([]);
  });

  it.each([false, true])("reconciles rejection (refused=%s) without duplicate submissions", async refused => {
    const load = vi.spyOn(api, "board").mockResolvedValueOnce(board());
    vi.spyOn(api, "reasonCodes").mockResolvedValue([{
      id: "reason", code: "skills", label: "Skills gap", category: "rejection",
      description: null, requires_note: false,
    }]);
    const request = deferred<Awaited<ReturnType<typeof api.reject>>>();
    const reject = vi.spyOn(api, "reject").mockReturnValue(request.promise);
    render(wrap(<Board jobId="job" />));
    await findCardLink("Ada");
    fireEvent.click(screen.getByRole("button", { name: "Reject" }));
    // The bulk panel lists the same reason codes, loaded in parallel, so only
    // the dialog's copy says the dialog is ready.
    await within(await screen.findByRole("dialog")).findByText("Skills gap");
    fireEvent.keyDown(screen.getByRole("dialog"), { key: "Enter" });
    fireEvent.keyDown(window, { key: "r" });
    expect(reject).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole("dialog")).toBeNull();
    load.mockRejectedValue(new Error("Offline"));
    await act(async () => {
      if (refused) request.reject(new ApiError(422, "Rejection refused"));
      else request.resolve({ application_id: "application", decision_id: "decision",
        status: "rejected", current_stage_id: "stage-0", current_stage_name: "Review" });
    });
    if (refused) {
      await screen.findByText(/Rejection refused/);
      expect(screen.getAllByRole("link", { name: "Ada" })).toHaveLength(1);
    } else {
      await screen.findByText(/Rejection saved/);
      expect(queryCardLink("Ada")).toBeNull();
    }
    // Gone with the card it acted on, or held until the board is refreshed.
    const after = screen.queryByRole("button", { name: "Reject" }) as HTMLButtonElement | null;
    expect(after === null || after.disabled).toBe(true);
  });

  it("submits once and retains a saved hire if reloading fails", async () => {
    vi.spyOn(api, "board").mockResolvedValueOnce(board()).mockRejectedValue(new Error("Offline"));
    const request = deferred<Awaited<ReturnType<typeof api.advance>>>();
    const advance = vi.spyOn(api, "advance").mockReturnValue(request.promise);
    render(wrap(<Board jobId="job" />));
    await findCardLink("Ada");
    const button = screen.getByRole("button", { name: "Advance" });
    fireEvent.click(button);
    fireEvent.click(button);
    fireEvent.keyDown(window, { key: "a" });
    expect(advance).toHaveBeenCalledTimes(1);
    await act(async () => request.resolve({
      application_id: "application", decision_id: "decision", status: "hired",
      current_stage_id: "stage-1", current_stage_name: "Hired",
    }));
    expect(await screen.findByText(/Change saved/)).toBeTruthy();
    expect(queryCardLink("Ada")).toBeNull();
    // Ada was the only card, so there is nothing left for it to act on.
    expect(screen.queryByRole("button", { name: "Advance" })).toBeNull();
    expect(screen.getByRole("button", { name: "Refresh board" })).toBeTruthy();
  });

  it("rolls back a refused advance under StrictMode and recovers by refreshing", async () => {
    const load = vi.spyOn(api, "board").mockResolvedValue(board());
    vi.spyOn(api, "advance").mockRejectedValue(new ApiError(422, "Move refused"));
    render(wrap(<StrictMode><Board jobId="job" /></StrictMode>));
    await findCardLink("Ada");
    load.mockRejectedValueOnce(new Error("Offline"));
    fireEvent.click(screen.getByRole("button", { name: "Advance" }));
    await screen.findByText(/Move refused/);
    expect(cardLink("Ada").closest("section")?.querySelector("h2")?.textContent)
      .toBe("Review");
    expect((screen.getByRole("button", { name: "Advance" }) as HTMLButtonElement).disabled)
      .toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "Refresh board" }));
    await waitFor(() => expect(screen.queryByRole("button", { name: "Refresh board" })).toBeNull());
    expect((screen.getByRole("button", { name: "Advance" }) as HTMLButtonElement).disabled)
      .toBe(false);
  });

  it("ignores the previous job's response after navigating", async () => {
    const old = deferred<BoardData>();
    vi.spyOn(api, "board").mockImplementation(id => id === "old" ? old.promise : Promise.resolve(board(id, "Grace")));
    const view = render(wrap(<Board jobId="old" />));
    view.rerender(wrap(<Board jobId="new" />));
    await findCardLink("Grace");
    await act(async () => old.resolve(board("old", "Ada")));
    expect(queryCardLink("Ada")).toBeNull();
    expect(cardLink("Grace")).toBeTruthy();
  });

  it("does not treat typing in a focused control as a disposition shortcut", async () => {
    vi.spyOn(api, "board").mockResolvedValue(board());
    const advance = vi.spyOn(api, "advance");
    render(wrap(<><input aria-label="Notes" /><Board jobId="job" /></>));
    await findCardLink("Ada");
    fireEvent.keyDown(screen.getByLabelText("Notes"), { key: "a" });
    expect(advance).not.toHaveBeenCalled();
  });
});

function results(name: string): SearchResults {
  return { total: 1, offset: 0, limit: 40, hits: [{
    candidate_id: name, name, headline: null, current_title: null, current_company: null,
    email: `${name}@example.test`, active_applications: 0, last_activity_at: null,
    skills: [], unreviewed: 0,
  }] };
}

describe("candidate search", () => {
  it("does not offer to review the previous list while a new search is waiting to run", async () => {
    const found = deferred<SearchResults>();
    const search = vi.spyOn(api, "searchCandidates").mockResolvedValueOnce(results("Ada")).mockReturnValueOnce(found.promise);
    render(wrap(<Search />));
    await screen.findByRole("link", { name: /Review one by one/ });
    fireEvent.change(screen.getByRole("textbox", { name: "Search candidates" }), { target: { value: "Grace" } });
    // Inside the typing pause the rows are still the last search's.
    expect(search).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole("link", { name: /Review one by one/ })).toBeNull();
    await waitFor(() => expect(search).toHaveBeenCalledTimes(2));
    expect(screen.queryByRole("link", { name: /Review one by one/ })).toBeNull();
    await act(async () => found.resolve(results("Grace")));
    expect(await screen.findByRole("link", { name: /Review one by one/ })).toBeTruthy();
  });

  it.each([false, true])("ignores stale %s failure/results after the query changes", async fail => {
    const old = deferred<SearchResults>();
    const search = vi.spyOn(api, "searchCandidates").mockReturnValueOnce(old.promise)
      .mockResolvedValue(results("Grace"));
    render(wrap(<Search />));
    await waitFor(() => expect(search).toHaveBeenCalledTimes(1));
    fireEvent.change(screen.getByRole("textbox", { name: "Search candidates" }), { target: { value: "Grace" } });
    await screen.findByText("Grace");
    await act(async () => {
      if (fail) old.reject(new Error("Old query failed"));
      else old.resolve(results("Ada"));
    });
    expect(screen.queryByText("Ada")).toBeNull();
    expect(screen.queryByText("Old query failed")).toBeNull();
    expect(screen.getByText("Grace")).toBeTruthy();
  });
});

describe("candidate profile", () => {
  // Notes and messages load separately from the profile. A failed load used to
  // leave the section saying "Loading" forever; it now reports the failure and
  // offers a retry instead of claiming to still be working.
  function profile(): Profile {
    return {
      can_edit: true, can_message: true,
      candidate: { id: "candidate", first_name: "Grace", last_name: "Hopper", preferred_name: null,
        headline: null, current_title: null, current_company: null, city: null, region: null,
        country_code: null },
      emails: [], phones: [], links: [], work_experience: [], education: [], skills: [],
      applications: [], documents: [], latest_parse: null, unconfirmed: 0,
    };
  }

  it("reports a failed notes load instead of loading forever, and retries", async () => {
    vi.spyOn(api, "profile").mockResolvedValue(profile());
    vi.spyOn(api, "messages").mockResolvedValue([]);
    const notes = vi.spyOn(api, "notes")
      .mockRejectedValueOnce(new Error("Notes unavailable"))
      .mockResolvedValue([]);
    render(wrap(<CandidateProfile candidateId="candidate" />));

    await screen.findByText("Could not load candidate notes.");
    expect(screen.queryByText("Loading notes…")).toBeNull();

    // The retry sits in the notes section, which is hidden until that tab opens.
    fireEvent.click(screen.getByRole("button", { name: "Notes" }));
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await waitFor(() => expect(screen.queryByText("Could not load candidate notes.")).toBeNull());
    expect(notes).toHaveBeenCalledTimes(2);
    expect(screen.queryByText("Loading notes…")).toBeNull();
  });
});

describe("board drag and drop", () => {
  // jsdom has no DragEvent, so fireEvent hands these properties to a plain
  // event. That is all the component reads.
  function transfer() {
    const held: Record<string, string> = {};
    return {
      effectAllowed: "", dropEffect: "",
      setData: (key: string, value: string) => { held[key] = value; },
      getData: (key: string) => held[key] ?? "",
    };
  }

  /** Three stages, so a card can be dragged backwards as well as on. */
  function pipeline(stageOfCard = "stage-1"): BoardData {
    return {
      job_id: "job",
      columns: ["Review", "Interview", "Hired"].map((stage_name, index) => ({
        job_stage_id: `stage-${index}`, stage_name, stage_position: index,
        is_terminal: index === 2, applications: 0,
        avg_days_in_stage: null, oldest_days_in_stage: null,
      })),
      cards: [{ application_id: "application", candidate_id: "candidate", candidate_name: "Ada",
        job_stage_id: stageOfCard, days_in_stage: 1, applied_at: "2026-09-08T12:00:00Z" }],
      can_manage: true,
    };
  }

  // fireEvent drops relatedTarget on the floor, because jsdom has no DragEvent
  // class to carry it, so the property has to be attached by hand. Without it
  // this test would pass whether the handler read relatedTarget or not.
  function dragLeave(element: HTMLElement, relatedTarget: Node | null) {
    const event = new Event("dragleave", { bubbles: true });
    Object.defineProperty(event, "relatedTarget", { value: relatedTarget });
    fireEvent(element, event);
  }

  /** Same reason: clientX would not survive fireEvent's event init either. */
  function dragOverAt(element: HTMLElement, clientX: number) {
    const event = new Event("dragover", { bubbles: true, cancelable: true });
    Object.defineProperty(event, "clientX", { value: clientX });
    Object.defineProperty(event, "dataTransfer", { value: transfer() });
    fireEvent(element, event);
  }

  const stageOf = (name: string) =>
    screen.getByRole("heading", { name }).closest("section") as HTMLElement;
  const cardOf = (name: string) =>
    screen.getByRole("link", { name }).closest("li") as HTMLElement;

  async function drag(from: string, to: string) {
    const dataTransfer = transfer();
    fireEvent.dragStart(cardOf(from), { dataTransfer });
    fireEvent.dragOver(stageOf(to), { dataTransfer });
    fireEvent.drop(stageOf(to), { dataTransfer });
  }

  it("drops a card onto a later stage and records the advance", async () => {
    vi.spyOn(api, "board").mockResolvedValue(pipeline());
    const advance = vi.spyOn(api, "advance").mockResolvedValue({
      application_id: "application", decision_id: "decision", status: "active",
      current_stage_id: "stage-2", current_stage_name: "Hired" });
    render(wrap(<Board jobId="job" />));
    await screen.findByRole("link", { name: "Ada" });

    expect(cardOf("Ada").getAttribute("draggable")).toBe("true");
    await drag("Ada", "Hired");
    await waitFor(() => expect(advance).toHaveBeenCalledWith("application", "stage-2"));
  });

  it("reloads as many cards as were showing and keeps the moved card in view", async () => {
    const shown = pipeline();
    for (let i = 0; i < 60; i++) shown.cards.push({ application_id: `review-${i}`, candidate_id: `c-${i}`,
      candidate_name: `Person ${i}`, job_stage_id: "stage-0", days_in_stage: 1, applied_at: "2026-09-01T12:00:00Z" });
    const load = vi.spyOn(api, "board").mockResolvedValue(shown);
    vi.spyOn(api, "advance").mockResolvedValue({
      application_id: "application", decision_id: "decision", status: "active",
      current_stage_id: "stage-2", current_stage_name: "Hired" });
    render(wrap(<Board jobId="job" />));
    await screen.findByRole("link", { name: "Ada" });
    await drag("Ada", "Hired");
    await waitFor(() => expect(load).toHaveBeenLastCalledWith("job", {
      query: "", tag_id: "", waiting_only: false, pin: "application", limit: 60,
    }));
  });

  it("drops a card back onto an earlier stage", async () => {
    vi.spyOn(api, "board").mockResolvedValue(pipeline());
    const advance = vi.spyOn(api, "advance").mockResolvedValue({
      application_id: "application", decision_id: "decision", status: "active",
      current_stage_id: "stage-0", current_stage_name: "Review" });
    render(wrap(<Board jobId="job" />));
    await screen.findByRole("link", { name: "Ada" });

    await drag("Ada", "Review");
    await waitFor(() => expect(advance).toHaveBeenCalledWith("application", "stage-0"));
  });

  it("spends no request when a card is dropped on the stage it is already in", async () => {
    vi.spyOn(api, "board").mockResolvedValue(pipeline());
    const advance = vi.spyOn(api, "advance");
    render(wrap(<Board jobId="job" />));
    await screen.findByRole("link", { name: "Ada" });

    await drag("Ada", "Interview");
    expect(advance).not.toHaveBeenCalled();
  });

  it("returns the card to its stage when the server refuses the drop", async () => {
    vi.spyOn(api, "board").mockResolvedValue(pipeline());
    vi.spyOn(api, "advance").mockRejectedValue(
      new ApiError(422, "An active application needs a nonterminal stage"));
    render(wrap(<Board jobId="job" />));
    await screen.findByRole("link", { name: "Ada" });

    await drag("Ada", "Hired");
    await screen.findByText(/needs a nonterminal stage/);
    // The optimistic move is undone, so the card is back under Interview.
    await waitFor(() =>
      expect(stageOf("Interview").contains(cardOf("Ada"))).toBe(true));
  });

  it("lights the column on dragenter and clears it on the way out", async () => {
    vi.spyOn(api, "board").mockResolvedValue(pipeline());
    render(wrap(<Board jobId="job" />));
    await screen.findByRole("link", { name: "Ada" });
    const dataTransfer = transfer();
    fireEvent.dragStart(cardOf("Ada"), { dataTransfer });

    // The highlight comes from dragenter, not dragover: dragover fires on every
    // pointer move and setting state there re-rendered the board continuously.
    fireEvent.dragEnter(stageOf("Hired"), { dataTransfer });
    await waitFor(() => expect(stageOf("Hired").className).toContain("drop-target"));

    // relatedTarget outside the column means the pointer really left it.
    dragLeave(stageOf("Hired"), document.body);
    await waitFor(() => expect(stageOf("Hired").className).not.toContain("drop-target"));
  });

  it("keeps the highlight while the pointer crosses the cards inside a column", async () => {
    vi.spyOn(api, "board").mockResolvedValue(pipeline("stage-0"));
    render(wrap(<Board jobId="job" />));
    await screen.findByRole("link", { name: "Ada" });
    const dataTransfer = transfer();
    fireEvent.dragStart(cardOf("Ada"), { dataTransfer });
    fireEvent.dragEnter(stageOf("Interview"), { dataTransfer });
    await waitFor(() => expect(stageOf("Interview").className).toContain("drop-target"));

    // Leaving for a node still inside the column is not leaving the column.
    dragLeave(stageOf("Interview"), stageOf("Interview").querySelector("ul"));
    expect(stageOf("Interview").className).toContain("drop-target");
  });

  it("stops asking for frames once the board has no more to scroll", async () => {
    vi.spyOn(api, "board").mockResolvedValue(pipeline("stage-0"));
    // jsdom lays nothing out and never scrolls, so the board's geometry and its
    // one scrollable property are supplied here.
    const frames: FrameRequestCallback[] = [];
    vi.spyOn(window, "requestAnimationFrame").mockImplementation((fn) => {
      frames.push(fn);
      return frames.length;
    });
    render(wrap(<Board jobId="job" />));
    await screen.findByRole("link", { name: "Ada" });

    const board = document.querySelector(".board") as HTMLElement;
    board.getBoundingClientRect = () => ({ left: 0, right: 500, width: 500 }) as DOMRect;
    let scrollLeft = 0;
    const LIMIT = 40;
    Object.defineProperty(board, "scrollLeft", {
      configurable: true,
      get: () => scrollLeft,
      set: (value) => { scrollLeft = Math.min(value, LIMIT); },
    });

    const dataTransfer = transfer();
    fireEvent.dragStart(cardOf("Ada"), { dataTransfer });
    // Pointer 10px inside the right edge, well inside the trigger zone.
    dragOverAt(board, 490);

    // Run the loop out. It should scroll to the limit and then stop asking,
    // rather than requesting frames forever against a position that cannot move.
    let ran = 0;
    for (let i = 0; i < 50 && ran < frames.length; i++) {
      const next = frames[ran++];
      next?.(0);
    }
    expect(scrollLeft).toBe(LIMIT);
    const settled = frames.length;
    frames[settled - 1]?.(0);
    expect(frames.length).toBe(settled);
  });

  it("moves the focused card a stage back on Shift H, the keyboard's drag", async () => {
    vi.spyOn(api, "board").mockResolvedValue(pipeline());
    const advance = vi.spyOn(api, "advance").mockResolvedValue({
      application_id: "application", decision_id: "decision", status: "active",
      current_stage_id: "stage-0", current_stage_name: "Review" });
    render(wrap(<Board jobId="job" />));
    await screen.findByRole("link", { name: "Ada" });

    // Focus starts on the first column, so step across to the card first.
    fireEvent.keyDown(window, { key: "ArrowRight" });
    fireEvent.keyDown(window, { key: "H", shiftKey: true });
    await waitFor(() => expect(advance).toHaveBeenCalledWith("application", "stage-0"));
  });
});

describe("job applications tab", () => {
  function job(): JobDetail {
    return {
      job_id: "job", reference: "ENG-001", title: "Engineer", status: "open",
      department: null, employment_type: "full_time", openings: 1, is_remote: false,
      is_confidential: false, is_published: false, active_applications: 1,
      opened_at: null, created_at: "2026-09-01T00:00:00Z", description_md: null,
      requirements_md: null, salary_min: null, salary_max: null, salary_currency: null,
      salary_interval: null, locations: [], stages: [], posting_body_md: null,
    };
  }

  const applicant = (over: Partial<JobApplicant>): JobApplicant => ({
    application_id: "application", candidate_id: "candidate", name: "Ada Lovelace",
    college: "Trinity College", current_company: "Analytical Engines",
    email: "ada@example.test", phone: "+44 20 7946 0000", status: "active",
    stage_name: "Interview", applied_at: "2026-09-08T12:00:00Z", ...over,
  });

  function renderTab() {
    return render(
      <MemoryRouter initialEntries={["/jobs/job/applications"]}
       >
        <AuthProvider>
          <Routes>
            <Route path="/jobs/:jobId/applications" element={<JobPage tab="applications" />} />
          </Routes>
        </AuthProvider>
      </MemoryRouter>,
    );
  }

  it("shows every requested column, and makes the contact details actionable", async () => {
    vi.spyOn(api, "job").mockResolvedValue(job());
    vi.spyOn(api, "jobApplications").mockResolvedValue([applicant({})]);
    renderTab();

    await screen.findByRole("link", { name: /Ada Lovelace/ });
    expect(screen.getByText("Trinity College")).toBeTruthy();
    expect(screen.getByText("Analytical Engines")).toBeTruthy();
    expect(screen.getByRole("link", { name: "ada@example.test" }).getAttribute("href"))
      .toBe("mailto:ada@example.test");
    // Punctuation a person reads is not punctuation a dialler accepts.
    expect(screen.getByRole("link", { name: "+44 20 7946 0000" }).getAttribute("href"))
      .toBe("tel:+442079460000");
    expect(screen.getByText("Interview")).toBeTruthy();
  });

  it("puts the columns in the agreed order, with each cell under its own heading", async () => {
    vi.spyOn(api, "job").mockResolvedValue(job());
    vi.spyOn(api, "jobApplications").mockResolvedValue([applicant({})]);
    renderTab();
    await screen.findByRole("link", { name: /Ada Lovelace/ });

    const table = document.querySelector(".applicants-table") as HTMLElement;
    const headings = [...table.querySelectorAll("thead th")].map((th) => th.textContent);
    expect(headings).toEqual([
      "Candidate", "Contact number", "Email ID", "Current company", "College", "Stage", "Applied",
    ]);

    // A reorder is where a header and its cell drift apart, so pair them up.
    const cells = [...table.querySelectorAll("tbody tr td")].map((td) => td.textContent);
    expect(cells).toEqual([
      // AL is the avatar, which sits in the cell ahead of the name.
      "ALAda Lovelace", "+44 20 7946 0000", "ada@example.test",
      "Analytical Engines", "Trinity College", "activeInterview",
      formatDate("2026-09-08T12:00:00Z"),
    ]);
  });

  it("says a missing detail is missing rather than leaving the cell blank", async () => {
    vi.spyOn(api, "job").mockResolvedValue(job());
    vi.spyOn(api, "jobApplications").mockResolvedValue([
      applicant({ college: null, current_company: null, email: null, phone: null }),
    ]);
    renderTab();

    await screen.findByRole("link", { name: /Ada Lovelace/ });
    expect(screen.getAllByLabelText("Not recorded")).toHaveLength(4);
    expect(screen.queryByRole("link", { name: /mailto/ })).toBeNull();
  });

  it("keeps a rejected application on the list, which the board drops", async () => {
    vi.spyOn(api, "job").mockResolvedValue(job());
    vi.spyOn(api, "jobApplications").mockResolvedValue([
      applicant({ status: "rejected", stage_name: "Interview" }),
    ]);
    renderTab();

    await screen.findByRole("link", { name: /Ada Lovelace/ });
    expect(screen.getByText("rejected")).toBeTruthy();
    // The stage is only shown for someone still in play, or a closed row reads
    // as though they were still sitting in it.
    expect(screen.queryByText("Interview")).toBeNull();
  });

  it("offers a retry when the applications fail to load", async () => {
    vi.spyOn(api, "job").mockResolvedValue(job());
    const list = vi.spyOn(api, "jobApplications")
      .mockRejectedValueOnce(new Error("Applications unavailable"))
      .mockResolvedValue([applicant({})]);
    renderTab();

    await screen.findByText("Applications unavailable");
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await screen.findByRole("link", { name: /Ada Lovelace/ });
    expect(list).toHaveBeenCalledTimes(2);
  });

  it("narrows the list by search and status, and pages through a long one", async () => {
    vi.spyOn(api, "job").mockResolvedValue(job());
    vi.spyOn(api, "jobApplications").mockResolvedValue([
      ...Array.from({ length: 30 }, (_, n) => applicant({ application_id: `a${n}`, candidate_id: `c${n}`, name: `Person ${n}`, email: `p${n}@example.test` })),
      applicant({ application_id: "hired", candidate_id: "h", name: "Grace Hopper", status: "hired", email: "grace@example.test" }),
      applicant({ application_id: "rejected", candidate_id: "r", name: "Alan Turing", status: "rejected", email: "alan@example.test" }),
    ]);
    renderTab();
    await screen.findByRole("link", { name: /Person 0/ });
    const table = () => document.querySelector(".applicants-table tbody") as HTMLElement;
    expect(table().querySelectorAll("tr")).toHaveLength(25);
    expect(screen.getByText("1–25 of 32")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    expect(table().querySelectorAll("tr")).toHaveLength(7);

    fireEvent.click(screen.getByRole("button", { name: /^Hired/ }));
    expect(table().querySelectorAll("tr")).toHaveLength(1);
    expect(screen.getByRole("link", { name: /Grace Hopper/ })).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: /^All/ }));
    fireEvent.change(screen.getByLabelText("Search applications"), { target: { value: "alan@" } });
    expect(table().querySelectorAll("tr")).toHaveLength(1);
    expect(screen.getByRole("link", { name: /Alan Turing/ })).toBeTruthy();

    fireEvent.change(screen.getByLabelText("Search applications"), { target: { value: "nobody" } });
    fireEvent.click(await screen.findByRole("button", { name: "Clear the search" }));
    expect(screen.getByText("1–25 of 32")).toBeTruthy();
  });
});

describe("adding a candidate", () => {
  function blankProfile(id = "candidate"): Profile {
    return {
      can_edit: true, can_message: true,
      candidate: { id, first_name: "Ada", last_name: "Lovelace", preferred_name: null,
        headline: null, current_title: null, current_company: null, city: null, region: null,
        country_code: null },
      emails: [], phones: [], links: [], work_experience: [], education: [], skills: [],
      applications: [], documents: [], latest_parse: null, unconfirmed: 0,
    };
  }

  function renderPage() {
    return render(
      <MemoryRouter initialEntries={["/candidates/new"]}
       >
        <AuthProvider>
          <Routes>
            <Route path="/candidates/new" element={<NewCandidatePage />} />
            <Route path="/candidates/:id" element={<p>Profile page</p>} />
          </Routes>
        </AuthProvider>
      </MemoryRouter>,
    );
  }

  /** The minimum the form will submit, plus whatever else is being tested. */
  function fillRequired() {
    fireEvent.change(screen.getByLabelText("First name"), { target: { value: "Ada" } });
    fireEvent.change(screen.getByLabelText("Last name"), { target: { value: "Lovelace" } });
    fireEvent.change(screen.getByLabelText("Email ID"), { target: { value: "ada@example.test" } });
  }

  const resumeFile = () =>
    new File(["a resume"], "ada.pdf", { type: "application/pdf" });

  function attachResume() {
    fireEvent.change(screen.getByLabelText("Attach a resume"), {
      target: { files: [resumeFile()] },
    });
  }

  beforeEach(() => {
    vi.spyOn(api, "candidateOptions").mockResolvedValue({ sources: [] });
  });

  it("sends every detail it was given, and null for the fields left blank", async () => {
    const create = vi.spyOn(api, "createCandidate").mockResolvedValue(blankProfile());
    vi.spyOn(api, "uploadResume").mockResolvedValue({
      document_id: "document", resume_parse_id: "parse", parser: "heuristic@1",
      status: "succeeded", error: null, profile: blankProfile(),
    });
    renderPage();
    fillRequired();
    fireEvent.change(screen.getByLabelText("Headline (optional)"),
      { target: { value: "Mathematician" } });
    fireEvent.change(screen.getByLabelText("Current company (optional)"),
      { target: { value: "Analytical Engines" } });
    fireEvent.change(screen.getByLabelText("Country (optional)"), { target: { value: "gb" } });
    // Typed without a scheme, the way a recruiter pastes it. The server adds it.
    fireEvent.change(screen.getByLabelText("LinkedIn (optional)"),
      { target: { value: "linkedin.com/in/ada-lovelace" } });
    attachResume();
    fireEvent.click(screen.getByRole("button", { name: "Add candidate and read the resume" }));

    await waitFor(() => expect(create).toHaveBeenCalled());
    expect(create.mock.calls[0][0]).toEqual({
      first_name: "Ada", last_name: "Lovelace", email: "ada@example.test",
      phone: null, source_id: null, preferred_name: null, headline: "Mathematician",
      current_title: null, current_company: "Analytical Engines",
      // The server only accepts two upper-case letters, so the field upper-cases.
      city: null, region: null, country_code: "GB",
      // Sent as typed; the server adds the scheme and refuses a non-http one.
      linkedin_url: "linkedin.com/in/ada-lovelace", github_url: null,
    });
    await screen.findByText("Profile page");
  });

  it("adds nobody without a resume", async () => {
    const create = vi.spyOn(api, "createCandidate");
    renderPage();
    fillRequired();
    fireEvent.click(screen.getByRole("button", { name: "Add candidate and read the resume" }));

    await screen.findByText("A resume is needed to add a candidate here.");
    // The rule is enforced here as well as by the file input's required
    // attribute, so it holds however the form is driven.
    expect(create).not.toHaveBeenCalled();
    expect(screen.queryByText("Profile page")).toBeNull();
    // Announced as required; the refusal above is what enforces it.
    expect(screen.getByLabelText("Attach a resume").getAttribute("aria-required"))
      .toBe("true");
  });

  it("creates the record first, then attaches the resume to it", async () => {
    const create = vi.spyOn(api, "createCandidate").mockResolvedValue(blankProfile("ada-id"));
    const upload = vi.spyOn(api, "uploadResume").mockResolvedValue({
      document_id: "document", resume_parse_id: "parse", parser: "heuristic@1",
      status: "succeeded", error: null, profile: blankProfile("ada-id"),
    });
    renderPage();
    fillRequired();
    attachResume();
    fireEvent.click(screen.getByRole("button", { name: "Add candidate and read the resume" }));

    await waitFor(() => expect(upload).toHaveBeenCalled());
    expect(create).toHaveBeenCalledTimes(1);
    // The parser writes against a candidate, so the id has to be the new one.
    expect(upload.mock.calls[0][0]).toBe("ada-id");
    expect((upload.mock.calls[0][1] as File).name).toBe("ada.pdf");
    await screen.findByText("Profile page");
  });

  it("never attempts the upload when the record could not be created", async () => {
    vi.spyOn(api, "createCandidate").mockRejectedValue(
      new ApiError(409, "A candidate with this email already exists."));
    const upload = vi.spyOn(api, "uploadResume");
    renderPage();
    fillRequired();
    attachResume();
    fireEvent.click(screen.getByRole("button", { name: "Add candidate and read the resume" }));

    await screen.findByText("A candidate with this email already exists.");
    expect(upload).not.toHaveBeenCalled();
    expect(screen.queryByText("Profile page")).toBeNull();
  });

  it("preserves the server's duplicate identifier and offers the existing profile", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(JSON.stringify({
      detail: { code: "duplicate_email", message: "A candidate with this email already exists.", candidate_id: "existing" },
    }), { status: 409 }));
    const error = await request("/candidates", { method: "POST", body: "{}" }).catch(e => e);
    expect(error).toBeInstanceOf(ApiError);
    vi.spyOn(api, "createCandidate").mockRejectedValue(error);
    const upload = vi.spyOn(api, "uploadResume");
    renderPage();
    fillRequired();
    attachResume();
    fireEvent.click(screen.getByRole("button", { name: "Add candidate and read the resume" }));
    const link = await screen.findByRole("link", { name: "Open the existing candidate" });
    expect(link.getAttribute("href")).toBe("/candidates/existing");
    expect(upload).not.toHaveBeenCalled();
    fireEvent.click(link);
    await screen.findByText("Profile page");
  });

  it("does not submit again while the first creation is pending", async () => {
    const pending = deferred<Profile>();
    const create = vi.spyOn(api, "createCandidate").mockReturnValue(pending.promise);
    vi.spyOn(api, "uploadResume").mockRejectedValue(new ApiError(415, "Choose another resume."));
    renderPage();
    fillRequired();
    attachResume();
    const form = screen.getByRole("button", { name: "Add candidate and read the resume" }).closest("form")!;
    fireEvent.submit(form);
    fireEvent.submit(form);
    expect(create).toHaveBeenCalledTimes(1);
    await act(async () => { pending.resolve(blankProfile()); });
    await screen.findByText(/Choose another resume/);
  });

  it("does not create a second record when a retry follows a failed resume", async () => {
    const create = vi.spyOn(api, "createCandidate").mockResolvedValue(blankProfile("ada-id"));
    const upload = vi.spyOn(api, "uploadResume")
      .mockRejectedValueOnce(new ApiError(415, "That file is not a resume we can read."))
      .mockResolvedValue({
        document_id: "document", resume_parse_id: "parse", parser: "heuristic@1",
        status: "succeeded", error: null, profile: blankProfile("ada-id"),
      });
    renderPage();
    fillRequired();
    attachResume();
    fireEvent.click(screen.getByRole("button", { name: "Add candidate and read the resume" }));

    // The person exists even though the file did not attach, so say so.
    await screen.findByText(/Ada was added\./);
    await screen.findByText(/not a resume we can read/);
    // Retrying only uploads the resume. Do not offer edits that would be lost.
    expect(screen.getByLabelText("First name").closest("fieldset")!.disabled).toBe(true);
    expect(screen.getByLabelText("Email ID").closest("fieldset")!.disabled).toBe(true);
    expect(screen.getByLabelText("Attach a resume").closest("fieldset")!.disabled).toBe(false);

    fireEvent.click(screen.getByRole("button", { name: "Attach the resume" }));
    await screen.findByText("Profile page");
    expect(create).toHaveBeenCalledTimes(1);
    expect(upload).toHaveBeenCalledTimes(2);
  });

  it("accepts a partial read, which fills some rows and is not a failure", async () => {
    vi.spyOn(api, "createCandidate").mockResolvedValue(blankProfile("ada-id"));
    // succeeded, partial and failed are the statuses the parser reports. A
    // partial read still wrote rows, and the profile marks where they came
    // from, so stopping the recruiter here would help nobody.
    vi.spyOn(api, "uploadResume").mockResolvedValue({
      document_id: "document", resume_parse_id: "parse", parser: "heuristic@1",
      status: "partial", error: "No education section found.",
      profile: blankProfile("ada-id"),
    });
    renderPage();
    fillRequired();
    attachResume();
    fireEvent.click(screen.getByRole("button", { name: "Add candidate and read the resume" }));

    await screen.findByText("Profile page");
  });
  it("reports a resume that stored but would not parse, rather than moving on", async () => {
    vi.spyOn(api, "createCandidate").mockResolvedValue(blankProfile("ada-id"));
    vi.spyOn(api, "uploadResume").mockResolvedValue({
      document_id: "document", resume_parse_id: "parse", parser: "heuristic@1",
      status: "failed", error: "The PDF is encrypted.", profile: blankProfile("ada-id"),
    });
    renderPage();
    fillRequired();
    attachResume();
    fireEvent.click(screen.getByRole("button", { name: "Add candidate and read the resume" }));

    await screen.findByText(/could not be read: The PDF is encrypted\./);
    expect(screen.queryByText("Profile page")).toBeNull();
    // The record is there, so offer the way onward without the file.
    expect(screen.getByRole("link", { name: "Open the profile without the resume" })
      .getAttribute("href")).toBe("/candidates/ada-id");
  });
});
