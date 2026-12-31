import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import * as client from "../src/api/client";
import { offersApi, shown, type Starter } from "../src/api/offers";
import type { Offer } from "../src/api/workflows";
import { ApprovalSteps, CandidateAskForm, OfferHistory } from "../src/components/OfferExtras";
import { OfferApprovalSettings, OnboardingChecklistSettings } from "../src/components/OfferSettings";
import { OffersReport } from "../src/components/OffersReport";
import { OffersAwaitingMyApproval } from "../src/components/RequisitionApproval";
import { OnboardingPage, startsIn } from "../src/pages/Onboarding";

vi.mock("../src/auth", () => ({
  useAuth: () => ({ identity: { user_id: "me", role: "admin", org_id: "org", email: "me@example.test", full_name: "Me" } }),
  useIdentity: () => ({ user_id: "me", role: "admin", org_id: "org", email: "me@example.test", full_name: "Me" }),
}));

afterEach(() => vi.restoreAllMocks());

const offer = { id: "o1", application_id: "a1", status: "extended", base_salary: "90000", currency: "GBP", pay_interval: "year",
  approval_steps: [] } as unknown as Offer;

describe("an offer's chain and history", () => {
  it("shows whose turn it is in the chain", () => {
    render(<ApprovalSteps steps={[
      { position: 1, label: "Hiring manager", approver_id: "h", approver_name: "Hana", status: "approved", decided_at: "2026-10-10T10:00:00Z", note: null, current: false },
      { position: 2, label: "Finance", approver_id: "f", approver_name: "Fran", status: "pending", decided_at: null, note: null, current: true },
    ]} />);
    expect(screen.getByText(/their turn/)).toBeTruthy();
    expect(screen.getByText(/approved/)).toBeTruthy();
  });

  it("reads the history as changes and asks", async () => {
    vi.spyOn(offersApi, "history").mockResolvedValue([
      { kind: "drafted", changes: [], note: null, actor_name: "Riley", at: "2026-10-01T10:00:00Z" },
      { kind: "revised", changes: [{ field: "base_salary", from: 90000, to: 92000 }], note: "Matched the band", actor_name: "Riley", at: "2026-10-02T10:00:00Z" },
      { kind: "candidate_asked", changes: [{ field: "base_salary", from: "92000", to: "100000" }], note: "Competing offer", actor_name: "Riley", at: "2026-10-03T10:00:00Z" },
      { kind: "accepted", changes: [], note: null, actor_name: null, at: "2026-10-04T10:00:00Z" },
    ]);
    render(<OfferHistory applicationId="a1" offerId="o1" version={0} />);
    expect(await screen.findByText(`Base pay: ${shown(90000)} → ${shown(92000)}`)).toBeTruthy();
    expect(screen.getByText(`Base pay: ${shown("100000")} (offered ${shown("92000")})`)).toBeTruthy();
    expect(screen.getByText("“Competing offer”")).toBeTruthy();
    expect(screen.getByText(/the candidate/)).toBeTruthy();
  });

  it("records what the candidate asked for and returns the offer to revise", async () => {
    const ask = vi.spyOn(offersApi, "ask").mockResolvedValue(offer);
    const done = vi.fn();
    render(<CandidateAskForm applicationId="a1" offer={offer} onRecorded={done} />);
    fireEvent.change(screen.getByLabelText("What did they ask for?"), { target: { value: "100k and a January start" } });
    fireEvent.change(screen.getByLabelText(/Base pay they asked for/), { target: { value: "100000" } });
    fireEvent.click(screen.getByRole("button", { name: "Record their ask" }));
    await waitFor(() => expect(ask).toHaveBeenCalledWith("a1", "o1", { ask: "100k and a January start", base_salary: "100000", start_date: null, revise: true }));
    expect(done).toHaveBeenCalled();
  });
});

describe("approving in turn", () => {
  it("lets the approver whose turn it is approve or send back with a reason", async () => {
    vi.spyOn(client, "request").mockResolvedValue([{
      offer_id: "o1", application_id: "a1", candidate_id: "c1", candidate_name: "Ada", job_title: "Engineer",
      base_salary: 90000, currency: "GBP", pay_interval: "year", drafted_by_name: "Riley", waiting_since: "2026-10-10T10:00:00Z",
      step_label: "Finance", step_position: 2, steps: 2, chained: true,
    }]);
    const decide = vi.spyOn(offersApi, "decide").mockResolvedValue({ outcome: "sent_back" });
    render(<MemoryRouter><OffersAwaitingMyApproval /></MemoryRouter>);
    expect(await screen.findByText(/step 2 of 2, Finance/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Send back" }));
    fireEvent.change(screen.getByLabelText("Why is it going back?"), { target: { value: "Above the band" } });
    fireEvent.click(screen.getAllByRole("button", { name: "Send back" })[0]!);
    await waitFor(() => expect(decide).toHaveBeenCalledWith("o1", false, "Above the band"));
  });
});

const starter = (over: Partial<Starter> = {}): Starter => ({
  id: "b1", application_id: "a1", candidate_id: "c1", name: "Ada Lovelace", email: "ada@example.test", job_title: "Engineer",
  start_date: "2026-11-02", status: "preparing", first_day_notes: null, welcome_note: null, done: 1, total: 3, late: 1, can_manage: true,
  tasks: [
    { id: "t1", title: "Order equipment", for_candidate: false, assignee_id: null, assignee_name: null, due_date: "2026-10-26", done_at: null, done_by_name: null, done_by_candidate: false },
    { id: "t2", title: "Create accounts", for_candidate: false, assignee_id: "me", assignee_name: "Me", due_date: "2026-10-30", done_at: "2026-10-20T10:00:00Z", done_by_name: "Me", done_by_candidate: false },
    { id: "t3", title: "Send your bank details", for_candidate: true, assignee_id: null, assignee_name: null, due_date: "2026-10-30", done_at: null, done_by_name: null, done_by_candidate: false },
  ],
  ...over,
});

describe("new starters", () => {
  it("does not send overlapping saves while a response is pending", async () => {
    vi.spyOn(offersApi, "starters").mockResolvedValue([starter()]);
    vi.spyOn(client.api, "members").mockResolvedValue([]);
    let finish!: (saved: Starter) => void;
    const change = vi.spyOn(offersApi, "changeStarter").mockImplementation(() => new Promise(resolve => { finish = resolve; }));
    render(<MemoryRouter><OnboardingPage /></MemoryRouter>);
    fireEvent.click(await screen.findByRole("button", { name: "Start date, first day and welcome" }));
    const form = screen.getByRole("button", { name: "Save", exact: true }).closest("form")!;
    fireEvent.submit(form);
    fireEvent.submit(form);
    expect(change).toHaveBeenCalledTimes(1);
    expect((screen.getByRole("button", { name: "Saving…", exact: true }) as HTMLButtonElement).disabled).toBe(true);
    finish(starter());
    await waitFor(() => expect(screen.queryByRole("button", { name: "Save", exact: true })).toBeNull());
  });

  it("keeps the first-day draft open when saving fails", async () => {
    vi.spyOn(offersApi, "starters").mockResolvedValue([starter()]);
    vi.spyOn(client.api, "members").mockResolvedValue([]);
    vi.spyOn(offersApi, "changeStarter").mockRejectedValue(new Error("Connection interrupted"));
    render(<MemoryRouter><OnboardingPage /></MemoryRouter>);
    fireEvent.click(await screen.findByRole("button", { name: "Start date, first day and welcome" }));
    fireEvent.change(screen.getByLabelText("First day (the new hire sees this)"), { target: { value: "Meet at reception" } });
    fireEvent.click(screen.getByRole("button", { name: "Save", exact: true }));
    expect((await screen.findByRole("alert")).textContent).toContain("Connection interrupted");
    expect((screen.getByLabelText("First day (the new hire sees this)") as HTMLTextAreaElement).value).toBe("Meet at reception");
    expect((screen.getByRole("button", { name: "Save", exact: true }) as HTMLButtonElement).disabled).toBe(false);
  });

  it("keeps a new checklist item's text when adding fails", async () => {
    vi.spyOn(offersApi, "starters").mockResolvedValue([starter()]);
    vi.spyOn(client.api, "members").mockResolvedValue([]);
    vi.spyOn(offersApi, "addTask").mockRejectedValue(new Error("Could not add item"));
    render(<MemoryRouter><OnboardingPage /></MemoryRouter>);
    const input = await screen.findByRole("textbox", { name: "Add an item" });
    fireEvent.change(input, { target: { value: "Prepare laptop" } });
    fireEvent.click(screen.getByRole("button", { name: "Add", exact: true }));
    expect((await screen.findByRole("alert")).textContent).toContain("Could not add item");
    expect((input as HTMLInputElement).value).toBe("Prepare laptop");
  });

  it("counts days to the start as people say them", () => {
    const today = new Date(2026, 9, 17);
    expect(startsIn("2026-10-17", today)).toBe("starts today");
    expect(startsIn("2026-10-18", today)).toBe("starts tomorrow");
    expect(startsIn("2026-10-27", today)).toBe("starts in 10 days");
    expect(startsIn("2026-10-14", today)).toBe("started 3 days ago");
    expect(startsIn(null, today)).toBe("no start date yet");
  });

  it("works through the team's items and shows the new hire's", async () => {
    vi.spyOn(offersApi, "starters").mockResolvedValue([starter()]);
    vi.spyOn(client.api, "members").mockResolvedValue([{ user_id: "me", full_name: "Me", email: "me@example.test", role: "admin" }]);
    const change = vi.spyOn(offersApi, "changeTask").mockResolvedValue(starter({ done: 2 }));
    render(<MemoryRouter><OnboardingPage /></MemoryRouter>);
    expect(await screen.findByText("1 of the team's items is past due.")).toBeTruthy();
    expect(screen.getByText("Send your bank details")).toBeTruthy();
    fireEvent.click(screen.getByRole("checkbox", { name: "Order equipment" }));
    await waitFor(() => expect(change).toHaveBeenCalledWith("b1", "t1", { done: true }));
    expect(screen.getByRole("button", { name: /Export for HR/ })).toBeTruthy();
  });
});

describe("offer settings and the report", () => {
  it("saves the approval steps in order", async () => {
    vi.spyOn(offersApi, "rules").mockResolvedValue([]);
    vi.spyOn(client.api, "members").mockResolvedValue([{ user_id: "fran", full_name: "Fran", email: "f@example.test", role: "admin" }]);
    vi.spyOn(client.api, "jobOptions").mockResolvedValue({ departments: [], pipeline_templates: [], employment_types: [], has_careers_channel: true });
    const save = vi.spyOn(offersApi, "saveRules").mockResolvedValue([]);
    render(<OfferApprovalSettings />);
    fireEvent.click(await screen.findByRole("button", { name: "Add a step" }));
    fireEvent.click(screen.getByRole("button", { name: "Add a step" }));
    fireEvent.change(screen.getByLabelText("Step 2: who"), { target: { value: "fran" } });
    fireEvent.change(screen.getAllByLabelText("Only from base pay of")[1]!, { target: { value: "100000" } });
    fireEvent.click(screen.getByRole("button", { name: "Save approvers" }));
    await waitFor(() => expect(save).toHaveBeenCalledWith([
      expect.objectContaining({ approver_kind: "hiring_manager" }),
      expect.objectContaining({ approver_kind: "member", approver_id: "fran", min_base_salary: "100000", currency: "GBP" }),
    ]));
  });

  it("edits the start checklist", async () => {
    vi.spyOn(offersApi, "checklist").mockResolvedValue([{ id: "i1", position: 1, title: "Laptop", for_candidate: false, due_days_before_start: 7 }]);
    const save = vi.spyOn(offersApi, "saveChecklist").mockResolvedValue([]);
    render(<OnboardingChecklistSettings />);
    fireEvent.click(await screen.findByRole("button", { name: "Add an item" }));
    fireEvent.change(screen.getByLabelText("Item 2"), { target: { value: "Your T-shirt size" } });
    fireEvent.change(screen.getByLabelText("Whose is item 2"), { target: { value: "candidate" } });
    fireEvent.click(screen.getByRole("button", { name: "Save checklist" }));
    await waitFor(() => expect(save).toHaveBeenCalledWith([
      { title: "Laptop", for_candidate: false, due_days_before_start: 7 },
      { title: "Your T-shirt size", for_candidate: true, due_days_before_start: 3 },
    ]));
  });

  it("reports how offers end and why they are lost", async () => {
    vi.spyOn(offersApi, "insights").mockResolvedValue({ since: "2025-10-17", made: 4, accepted: 2, declined: 1, rescinded: 0,
      still_open: 1, acceptance_rate: 0.667, median_days_to_answer: 2.5, revised: 1, asks: 1,
      decline_reasons: [{ label: "Accepted a counter-offer", count: 1 }] });
    render(<OffersReport days={365} />);
    expect(await screen.findByText("67%")).toBeTruthy();
    expect(screen.getByText("2.5 days")).toBeTruthy();
    expect(screen.getByLabelText("Accepted a counter-offer: 1")).toBeTruthy();
  });
});
