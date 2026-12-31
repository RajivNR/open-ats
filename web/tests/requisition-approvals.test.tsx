import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { api, type Identity, type OrgMember } from "../src/api/client";
import { AuthProvider } from "../src/auth";
import {
  ApprovalPolicySettings, AwaitingMyApproval, JobApprovalPanel, approvalsApi, type JobApproval,
} from "../src/components/RequisitionApproval";

const me = { user_id: "me", email: "riley@example.test", full_name: "Riley Recruiter", org_id: "o", role: "recruiter", can_view_eeo: false, expires_at: "2026-10-01T00:00:00Z" } as Identity;
const members: OrgMember[] = [
  { user_id: "me", full_name: "Riley Recruiter", email: "riley@example.test", role: "recruiter" },
  { user_id: "dee", full_name: "Dee Director", email: "dee@example.test", role: "hiring_manager" },
  { user_id: "fran", full_name: "Fran Finance", email: "fran@example.test", role: "limited" },
];
const person = (id: string) => {
  const m = members.find(x => x.user_id === id)!;
  return { user_id: m.user_id, full_name: m.full_name, email: m.email };
};
const snapshot = { title: "Platform Engineer", openings: 2, salary_min: 70000, salary_max: 90000, salary_currency: "GBP", salary_interval: "year" };

function approval(over: Partial<JobApproval> = {}): JobApproval {
  return {
    require_approval: true, default_approvers: [person("me"), person("dee")], approved: false, rounds: [],
    can_submit: true, can_withdraw: false, can_decide: false, ...over,
  };
}

function renderPanel(state: JobApproval, onChanged = vi.fn()) {
  render(<AuthProvider><JobApprovalPanel jobId="job" approval={state} onChanged={onChanged} /></AuthProvider>);
  return onChanged;
}

beforeEach(() => {
  vi.spyOn(api, "me").mockResolvedValue(me);
  vi.spyOn(api, "members").mockResolvedValue(members);
});

describe("submitting a job for approval", () => {
  it("starts from the default chain without the submitter, and sends the chosen order", async () => {
    const pending = approval({
      can_submit: false, can_withdraw: true,
      rounds: [{
        round: 1, outcome: "pending", submitted_by_name: "Riley Recruiter", submitted_at: "2026-09-14T09:00:00Z",
        note: "Backfill", decided_at: null, snapshot,
        steps: [
          { position: 0, approver: person("fran"), status: "pending", decided_at: null, note: null, is_current: true },
          { position: 1, approver: person("dee"), status: "pending", decided_at: null, note: null, is_current: false },
        ],
      }],
    });
    const submit = vi.spyOn(approvalsApi, "submit").mockResolvedValue(pending);
    const onChanged = renderPanel(approval());

    expect(screen.getByText("This job needs approval before it opens.")).toBeTruthy();
    await waitFor(() => expect(api.me).toHaveBeenCalled());
    fireEvent.click(screen.getByRole("button", { name: "Submit for approval" }));
    const chain = await screen.findByRole("list", { name: "Approvers for this job" });
    expect(within(chain).getAllByRole("listitem").map(li => li.textContent)).toEqual([expect.stringContaining("Dee Director")]);
    // The submitter is not offered as an approver.
    const picker = screen.getByLabelText("Add an approver") as HTMLSelectElement;
    expect([...picker.options].map(o => o.textContent)).toEqual(["Choose someone…", "Fran Finance (employee)"]);

    fireEvent.change(picker, { target: { value: "fran" } });
    fireEvent.click(screen.getByRole("button", { name: "Add approver" }));
    fireEvent.click(screen.getByRole("button", { name: "Move Fran Finance earlier" }));
    fireEvent.change(screen.getByLabelText("Note for approvers (optional)"), { target: { value: "Backfill" } });
    fireEvent.click(screen.getByRole("button", { name: "Send for approval" }));

    await waitFor(() => expect(submit).toHaveBeenCalledWith("job", ["fran", "dee"], "Backfill"));
    expect(onChanged).toHaveBeenCalledWith(pending);
  });
});

describe("deciding", () => {
  const inReview = approval({
    can_submit: false, can_decide: true,
    rounds: [
      {
        round: 2, outcome: "pending", submitted_by_name: "Riley Recruiter", submitted_at: "2026-09-14T09:00:00Z",
        note: null, decided_at: null, snapshot,
        steps: [{ position: 0, approver: person("me"), status: "pending", decided_at: null, note: null, is_current: true }],
      },
      {
        round: 1, outcome: "rejected", submitted_by_name: "Riley Recruiter", submitted_at: "2026-09-10T09:00:00Z",
        note: null, decided_at: "2026-09-11T09:00:00Z", snapshot: { ...snapshot, openings: 3 },
        steps: [{ position: 0, approver: person("dee"), status: "rejected", decided_at: "2026-09-11T09:00:00Z", note: "Two, not three", is_current: false }],
      },
    ],
  });

  it("needs a reason to send a job back, and shows earlier rounds", async () => {
    const decide = vi.spyOn(approvalsApi, "decide").mockResolvedValue(approval({ can_submit: true }));
    renderPanel(inReview);

    const form = screen.getByRole("form", { name: "Your decision" });
    const sendBack = within(form).getByRole("button", { name: "Send back" }) as HTMLButtonElement;
    expect(sendBack.disabled).toBe(true);
    fireEvent.change(within(form).getByLabelText("Note (required to send it back)"), { target: { value: "Pay is above band" } });
    fireEvent.click(sendBack);
    await waitFor(() => expect(decide).toHaveBeenCalledWith("job", false, "Pay is above band"));

    expect(screen.getByText("Round 1 · Sent back")).toBeTruthy();
    expect(screen.getByText("“Two, not three”")).toBeTruthy();
    expect(screen.getByText(/3 openings · GBP 70,000–90,000 per year/)).toBeTruthy();
  });

  it("approves in one click", async () => {
    const decide = vi.spyOn(approvalsApi, "decide").mockResolvedValue(approval({ approved: true, can_submit: false }));
    renderPanel(inReview);
    fireEvent.click(screen.getByRole("button", { name: "Approve" }));
    await waitFor(() => expect(decide).toHaveBeenCalledWith("job", true, ""));
  });
});

describe("approval settings and the dashboard", () => {
  it("saves whether approval is required and the default chain", async () => {
    vi.spyOn(approvalsApi, "policy").mockResolvedValue({ require_approval: false, approvers: [] });
    const save = vi.spyOn(approvalsApi, "setPolicy").mockResolvedValue({ require_approval: true, approvers: [person("dee")] });
    render(<ApprovalPolicySettings />);

    fireEvent.click(await screen.findByLabelText("Jobs need approval before they open"));
    fireEvent.change(screen.getByLabelText("Add an approver"), { target: { value: "dee" } });
    fireEvent.click(screen.getByRole("button", { name: "Add approver" }));
    fireEvent.click(screen.getByRole("button", { name: "Save approval settings" }));
    await waitFor(() => expect(save).toHaveBeenCalledWith(true, ["dee"]));
    expect((await screen.findByRole("status")).textContent).toMatch(/need approval before they open/);
  });

  it("lists jobs waiting on me, and nothing when there are none", async () => {
    vi.spyOn(approvalsApi, "mine").mockResolvedValueOnce([
      { job_id: "job", reference: "REQ-1", title: "Platform Engineer", round: 1, submitted_by_name: "Riley Recruiter", submitted_at: "2026-09-14T09:00:00Z", position: 1, steps: 2 },
    ]).mockResolvedValueOnce([]);
    const first = render(<MemoryRouter><AwaitingMyApproval /></MemoryRouter>);
    const panel = await screen.findByRole("region", { name: "Jobs awaiting your approval" });
    expect(within(panel).getByRole("link", { name: /Platform Engineer/ }).getAttribute("href")).toBe("/jobs/job/settings");
    expect(within(panel).getByText(/approver 2 of 2/)).toBeTruthy();
    first.unmount();

    render(<MemoryRouter><AwaitingMyApproval /></MemoryRouter>);
    await waitFor(() => expect(approvalsApi.mine).toHaveBeenCalledTimes(2));
    expect(screen.queryByRole("region", { name: "Jobs awaiting your approval" })).toBeNull();
  });
});
