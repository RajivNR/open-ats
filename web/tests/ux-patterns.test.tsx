// The patterns the workspace shares: waiting that shows the shape of what is
// coming, changes that appear before the server has agreed and go back if it
// refuses, and the two ways of calling something slow less often.
import { act, fireEvent, render, renderHook, screen, waitFor, within } from "@testing-library/react";
import { useState } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { communicationApi, type InboxThread } from "../src/api/communication";
import { tagsApi, type TagChipData } from "../src/api/tags";
import * as client from "../src/api/client";
import { CandidateTags } from "../src/components/CandidateTags";
import { Skeleton } from "../src/components/ui";
import { InboxPage } from "../src/pages/Inbox";
import { addRow, dropRow, patchRow, useOptimistic } from "../src/optimistic";
import { useDebounced, useFrameThrottled, useThrottled } from "../src/timing";
import { MemoryRouter } from "react-router";

vi.mock("../src/auth", () => ({
  useAuth: () => ({ identity: { user_id: "me", role: "recruiter", org_id: "org", email: "me@example.test", full_name: "Riley Recruiter" } }),
  useIdentity: () => ({ user_id: "me", role: "recruiter", org_id: "org", email: "me@example.test", full_name: "Riley Recruiter" }),
}));

afterEach(() => vi.restoreAllMocks());

describe("skeletons", () => {
  it("says what is loading, and keeps the shapes away from screen readers", () => {
    const { container } = render(<Skeleton label="Loading your jobs…" shape="table" count={4} />);
    // The person waiting hears the sentence, not four rectangles.
    expect(screen.getByRole("status").textContent).toBe("Loading your jobs…");
    expect(container.querySelectorAll(".skeleton-block")).toHaveLength(4);
    for (const block of container.querySelectorAll(".skeleton-block")) {
      expect(block.getAttribute("aria-hidden")).toBe("true");
    }
    expect(container.querySelector(".skeleton")!.className).toContain("skeleton-table");
  });
});

describe("debouncing and throttling", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it("shows the first value at once and then waits for the typing to stop", () => {
    const { result, rerender } = renderHook(({ value }) => useDebounced(value, 200), { initialProps: { value: "a" } });
    expect(result.current).toBe("a");
    rerender({ value: "ab" });
    rerender({ value: "abc" });
    // Still the old value: nothing has been still for long enough.
    expect(result.current).toBe("a");
    act(() => { vi.advanceTimersByTime(199); });
    expect(result.current).toBe("a");
    act(() => { vi.advanceTimersByTime(1); });
    expect(result.current).toBe("abc");
  });

  it("lets a gesture through at once, then caps it, keeping the newest arguments", () => {
    const seen: number[] = [];
    const { result } = renderHook(() => useThrottled((value: number) => seen.push(value), 100));
    act(() => { result.current(1); result.current(2); result.current(3); });
    expect(seen).toEqual([1]);
    act(() => { vi.advanceTimersByTime(100); });
    // The middle call is dropped; the newest is the one that mattered.
    expect(seen).toEqual([1, 3]);
    act(() => { vi.advanceTimersByTime(500); result.current(4); });
    expect(seen).toEqual([1, 3, 4]);
  });

  it("holds the first call back when told to, so a burst of events reloads once", () => {
    const seen: string[] = [];
    const { result } = renderHook(() => useThrottled((value: string) => seen.push(value), 100, { leading: false }));
    act(() => { result.current("first"); result.current("second"); });
    expect(seen).toEqual([]);
    act(() => { vi.advanceTimersByTime(100); });
    expect(seen).toEqual(["second"]);
  });

  it("collapses layout work to one call a frame", () => {
    const frames: (() => void)[] = [];
    vi.stubGlobal("requestAnimationFrame", (fn: () => void) => { frames.push(fn); return frames.length; });
    vi.stubGlobal("cancelAnimationFrame", () => undefined);
    const seen: number[] = [];
    const { result } = renderHook(() => useFrameThrottled((value: number) => seen.push(value)));
    act(() => { result.current(1); result.current(2); result.current(3); });
    expect(frames).toHaveLength(1);
    act(() => { frames[0]!(); });
    expect(seen).toEqual([3]);
  });
});

describe("optimistic changes", () => {
  it("changes the list now, and puts it back when the server refuses", async () => {
    const refused = new client.ApiError(409, "Someone else moved them.");
    const { result } = renderHook(() => {
      const [rows, setRows] = useState<{ id: string; state: string }[] | null>([
        { id: "a", state: "waiting" }, { id: "b", state: "waiting" },
      ]);
      return { rows, setRows, hook: useOptimistic() };
    });

    let settled: Promise<unknown> | undefined;
    act(() => {
      settled = result.current.hook.run({
        key: "a",
        apply: () => patchRow(result.current.setRows, (row) => row.id === "a", (row) => ({ ...row, state: "handled" })),
        send: () => Promise.reject(refused),
        fallback: "That did not work.",
      });
    });
    // Before the request has even failed, the row already reads as handled.
    expect(result.current.rows![0]!.state).toBe("handled");
    expect(result.current.hook.working("a")).toBe(true);

    await act(async () => { await settled; });
    expect(result.current.rows![0]!.state).toBe("waiting");
    expect(result.current.rows![1]!.state).toBe("waiting");
    expect(result.current.hook.error).toBe("Someone else moved them.");
    expect(result.current.hook.working("a")).toBe(false);
  });

  it("ignores a second click on the same thing while the first is in flight", async () => {
    const send = vi.fn().mockResolvedValue("done");
    const { result } = renderHook(() => useOptimistic());
    let both: Promise<unknown> | undefined;
    act(() => {
      const options = { key: "handled", apply: () => () => undefined, send, fallback: "No." };
      both = Promise.all([result.current.run(options), result.current.run(options)]);
    });
    const [first, second] = (await act(async () => await both)) as [unknown, unknown];
    expect(send).toHaveBeenCalledTimes(1);
    expect(first).toBe("done");
    expect(second).toBeUndefined();
  });

  it("puts a removed row back where it was, not at the end", () => {
    const { result } = renderHook(() => useState<{ id: string }[] | null>([{ id: "a" }, { id: "b" }, { id: "c" }]));
    let undo = () => undefined as void;
    act(() => { undo = dropRow(result.current[1], (row) => row.id === "b"); });
    expect(result.current[0]!.map((row) => row.id)).toEqual(["a", "c"]);
    act(() => { undo(); });
    expect(result.current[0]!.map((row) => row.id)).toEqual(["a", "b", "c"]);
  });

  it("adds a row at the top and can take it off again", () => {
    const { result } = renderHook(() => useState<{ id: string }[] | null>([{ id: "a" }]));
    let undo = () => undefined as void;
    act(() => { undo = addRow(result.current[1], { id: "new" }); });
    expect(result.current[0]!.map((row) => row.id)).toEqual(["new", "a"]);
    act(() => { undo(); });
    expect(result.current[0]!.map((row) => row.id)).toEqual(["a"]);
  });
});

const thread: InboxThread = {
  conversation_id: "c1", candidate_id: "p1", candidate_name: "Ada Lovelace", job_title: "Engineer",
  subject: "Re: your application", preview: "Thank you!", from_candidate: true,
  last_at: "2026-11-13T09:00:00Z", waiting_since: "2026-11-13T09:00:00Z", messages: 2,
  assignee_id: null, assignee_name: null, assigned: false, handled_at: null, handled_by_name: null,
};

describe("the inbox answers the click, not the round trip", () => {
  beforeEach(() => {
    vi.spyOn(communicationApi, "inbox").mockResolvedValue([thread]);
    vi.spyOn(communicationApi, "inboxCount").mockResolvedValue({ mine: 1, everyone: 1 });
    vi.spyOn(client.api, "members").mockResolvedValue([]);
  });

  it("marks a thread handled at once, and says so only while it holds", async () => {
    let answer: (value: InboxThread) => void = () => undefined;
    vi.spyOn(communicationApi, "handled").mockReturnValue(new Promise<InboxThread>((resolve) => { answer = resolve; }));
    render(<MemoryRouter><InboxPage /></MemoryRouter>);
    const row = await screen.findByRole("listitem");
    fireEvent.click(within(row).getByRole("button", { name: "Mark handled" }));
    // The server has not answered yet and the row has already changed.
    await waitFor(() => expect(within(row).getByText(/Handled/)).toBeTruthy());
    expect(within(row).getByRole("button", { name: "Mark as waiting" })).toBeTruthy();
    answer({ ...thread, waiting_since: null, handled_at: "2026-11-13T10:00:00Z", handled_by_name: "Riley Recruiter" });
    await waitFor(() => expect(within(row).getByText(/Handled by Riley Recruiter/)).toBeTruthy());
  });

  it("puts the thread back, and says why, when the server refuses", async () => {
    vi.spyOn(communicationApi, "handled").mockRejectedValue(new client.ApiError(403, "Not yours to handle."));
    render(<MemoryRouter><InboxPage /></MemoryRouter>);
    const row = await screen.findByRole("listitem");
    fireEvent.click(within(row).getByRole("button", { name: "Mark handled" }));
    await waitFor(() => expect(within(row).getByRole("alert").textContent).toBe("Not yours to handle."));
    // "Waiting an hour" is the row's own state; "Waiting on" is the assignee label.
    expect(within(row).getByText(/^Waiting (a|an|\d)/)).toBeTruthy();
    expect(within(row).getByRole("button", { name: "Mark handled" })).toBeTruthy();
  });
});

describe("tagging someone", () => {
  const existing: TagChipData[] = [{ id: "t1", name: "Referred", colour: "blue" }];

  it("shows the chip before the server has answered, and corrects it after", async () => {
    vi.spyOn(tagsApi, "forCandidate").mockResolvedValue(existing);
    vi.spyOn(tagsApi, "list").mockResolvedValue([{ id: "t2", name: "Rising star", colour: "amber", candidates: 3 }]);
    let answer: (value: TagChipData[]) => void = () => undefined;
    vi.spyOn(tagsApi, "add").mockReturnValue(new Promise<TagChipData[]>((resolve) => { answer = resolve; }));
    const { container } = render(<CandidateTags candidateId="p1" canEdit />);
    fireEvent.click(await screen.findByRole("button", { name: "+ Add tag" }));
    // The organization's own tags arrive a moment after the field does.
    await waitFor(() => expect(container.querySelector("datalist option")).toBeTruthy());
    fireEvent.change(screen.getByLabelText("Tag name"), { target: { value: "Rising star" } });
    fireEvent.click(screen.getByRole("button", { name: "Add tag" }));
    // A name the organization already uses brings its own colour, so the chip
    // is right from the start rather than changing under the eye.
    const chip = await screen.findByText("Rising star");
    expect(chip.closest(".tag-chip")!.className).toContain("tag-amber");
    answer([...existing, { id: "t2", name: "Rising star", colour: "amber" }]);
    await waitFor(() => expect(screen.getAllByText(/Referred|Rising star/)).toHaveLength(2));
  });

  it("takes the chip off on the click, and brings it back if that fails", async () => {
    vi.spyOn(tagsApi, "forCandidate").mockResolvedValue(existing);
    vi.spyOn(tagsApi, "take").mockRejectedValue(new client.ApiError(403, "Not yours to remove."));
    render(<CandidateTags candidateId="p1" canEdit />);
    fireEvent.click(await screen.findByRole("button", { name: "Remove tag Referred" }));
    await waitFor(() => expect(screen.getByRole("alert").textContent).toBe("Not yours to remove."));
    expect(screen.getByText("Referred")).toBeTruthy();
  });
});
