import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { automation, describeRule, type AutomationRule } from "../src/api/automation";
import { api } from "../src/api/client";
import { AutomationSettings, RuleEditor } from "../src/components/AutomationSettings";

const rule: AutomationRule = {
  id: "rule", name: "Acknowledge", trigger: "application_received", job_id: null, job_title: null, stage_kind: null,
  idle_days: null, overdue_hours: null, action: "email_candidate", delay_minutes: 0, template_id: "warm", template_name: "Warm",
  assignee: null, task_title: null, conditions: [{ field: "tag", op: "is", value: "Referral", key: null }],
  else_action: "email_candidate", else_template_id: "plain", else_template_name: "Plain", else_assignee: null, else_task_title: null,
  is_active: false, activated_at: null, activated_by_name: null, scheduled: 0, done: 0, skipped: 0, cancelled: 0,
};
const templates = [{ id: "warm", name: "Warm", is_active: true }, { id: "plain", name: "Plain", is_active: true }];

beforeEach(() => {
  vi.restoreAllMocks();
  vi.spyOn(api, "jobs").mockResolvedValue([]);
});

describe("automation conditions and branches", () => {
  it("says the condition and the otherwise step in the rule's sentence", () => {
    expect(describeRule(rule)).toBe("When an application arrives and tag is “Referral”, email the candidate “Warm”. Otherwise, email the candidate “Plain”.");
    expect(describeRule({ ...rule, else_action: null, conditions: [{ field: "prospect", op: "is", value: "true", key: null }] }))
      .toBe("When an application arrives and the candidate is a sourced prospect, email the candidate “Warm”. Otherwise, do nothing.");
  });

  it("saves conditions and an otherwise step from the editor", async () => {
    const create = vi.spyOn(automation, "create").mockResolvedValue(rule);
    const saved = vi.fn();
    render(<RuleEditor templates={templates} jobs={[]} onSaved={saved} onCancel={vi.fn()} />);
    fireEvent.change(screen.getByLabelText("Rule name *"), { target: { value: "Acknowledge" } });
    fireEvent.change(screen.getByLabelText("Email template *"), { target: { value: "warm" } });
    expect(screen.queryByLabelText("Otherwise")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Add a condition" }));
    const row = screen.getByRole("group", { name: "Condition 1" });
    fireEvent.change(within(row).getByLabelText("Field"), { target: { value: "candidate_field" } });
    fireEvent.change(within(row).getByLabelText("Field key"), { target: { value: "visa" } });
    fireEvent.change(within(row).getByLabelText("Value"), { target: { value: "Needs sponsorship" } });
    fireEvent.change(screen.getByLabelText("Otherwise"), { target: { value: "follow_up_task" } });
    fireEvent.change(screen.getByLabelText("Otherwise follow-up title *"), { target: { value: "Check {{candidate_name}}" } });
    fireEvent.click(screen.getByRole("button", { name: "Save rule" }));
    await waitFor(() => expect(saved).toHaveBeenCalled());
    expect(create).toHaveBeenCalledWith(expect.objectContaining({
      conditions: [{ field: "candidate_field", op: "is", value: "Needs sponsorship", key: "visa" }],
      else_action: "follow_up_task", else_assignee: "job_owner", else_task_title: "Check {{candidate_name}}", else_template_id: null,
    }));
  });

  it("tests a rule on a candidate and shows what it would send", async () => {
    vi.spyOn(automation, "rules").mockResolvedValue([rule]);
    vi.spyOn(api, "searchCandidates").mockResolvedValue({ query: "ada", total: 1, limit: 5, offset: 0, hits: [{
      candidate_id: "c1", name: "Ada Lovelace", email: null, headline: null, current_title: "Engineer", current_company: null,
      city: null, skills: [], active_applications: 1, last_activity_at: null, unreviewed: 0, rank: 1, tags: [] }] });
    const test = vi.spyOn(automation, "test").mockResolvedValue({
      status: "done", branch: "otherwise", outcome: "Email queued.", recipient: "ada@example.com", subject: "Thanks for applying",
      body: "Hi Ada", task_title: null, assignee_name: null, application_id: "a1", job_title: "Engineer",
      notes: ["The rule is off; tested as if you had switched it on."] });
    render(<MemoryRouter><AutomationSettings templates={templates} /></MemoryRouter>);
    fireEvent.change(await screen.findByLabelText("Candidate"), { target: { value: "ada" } });
    fireEvent.click(screen.getByRole("button", { name: "Find" }));
    fireEvent.click(await screen.findByRole("button", { name: "Test on Ada Lovelace" }));
    await waitFor(() => expect(test).toHaveBeenCalledWith("rule", { candidate_id: "c1" }));
    expect(await screen.findByText("Would take the otherwise step")).toBeTruthy();
    expect(screen.getByText("Thanks for applying")).toBeTruthy();
    expect(screen.getByText("The rule is off; tested as if you had switched it on.")).toBeTruthy();
  });

  it("lists runs across rules with the path each took", async () => {
    vi.spyOn(automation, "rules").mockResolvedValue([rule]);
    const all = vi.spyOn(automation, "allRuns").mockResolvedValue([{
      id: "r1", rule_id: "rule", rule_name: "Acknowledge", branch: "none", candidate_id: "c1", candidate_name: "Ada Lovelace",
      job_title: "Engineer", status: "skipped", outcome: "The rule's conditions did not match.", event_at: "2026-11-08T09:00:00Z",
      due_at: "2026-11-08T09:00:00Z", finished_at: "2026-11-08T09:01:00Z", message_id: null, task_id: null }]);
    render(<MemoryRouter><AutomationSettings templates={templates} /></MemoryRouter>);
    const summary = await screen.findByText("Run history across all rules");
    const details = summary.closest("details")!;
    details.open = true;
    fireEvent(details, new Event("toggle"));
    expect(await screen.findByText("Conditions not met")).toBeTruthy();
    fireEvent.change(within(details).getByLabelText("Show"), { target: { value: "skipped" } });
    await waitFor(() => expect(all).toHaveBeenLastCalledWith("skipped"));
  });
});
