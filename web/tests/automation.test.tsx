import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { automation, describeRule, type AutomationRule, type FollowUp } from "../src/api/automation";
import { api } from "../src/api/client";
import { AutomationSettings, RuleEditor } from "../src/components/AutomationSettings";
import { FollowUps } from "../src/components/FollowUps";

const rule: AutomationRule = {
  id: "rule", name: "Stalled in screen", trigger: "stage_idle", job_id: null, job_title: null, stage_kind: "screen",
  idle_days: 5, overdue_hours: null, action: "follow_up_task", delay_minutes: 0, template_id: null, template_name: null,
  assignee: "job_recruiter", task_title: "Chase {{candidate_name}}", is_active: false, activated_at: null,
  activated_by_name: null, scheduled: 0, done: 2, skipped: 1, cancelled: 0,
};

beforeEach(() => {
  vi.restoreAllMocks();
  vi.spyOn(api, "jobs").mockResolvedValue([]);
});

describe("automation rules", () => {
  it("describes a rule in one checkable sentence", () => {
    expect(describeRule(rule)).toBe("When a candidate has waited 5 days in the Screen stage, ask the job's recruiter (or its creator) to “Chase {{candidate_name}}”.");
    expect(describeRule({ ...rule, trigger: "application_received", stage_kind: null, idle_days: null, action: "email_candidate",
      template_name: "Thanks", assignee: null, task_title: null, delay_minutes: 120, job_title: "Engineer" }))
      .toBe("When an application arrives for Engineer, email the candidate “Thanks” after 2 hours.");
  });

  it("only lets overdue feedback remind the interviewer", async () => {
    const create = vi.spyOn(automation, "create").mockResolvedValue(rule);
    const saved = vi.fn();
    render(<RuleEditor templates={[{ id: "t", name: "Thanks", is_active: true }]} jobs={[]} onSaved={saved} onCancel={vi.fn()} />);
    fireEvent.change(screen.getByLabelText("Rule name *"), { target: { value: "Chase feedback" } });
    fireEvent.change(screen.getByLabelText("When *"), { target: { value: "feedback_overdue" } });
    expect((screen.getByLabelText("Then *") as HTMLSelectElement).disabled).toBe(true);
    expect(Array.from((screen.getByLabelText("Assign to *") as HTMLSelectElement).options).map(o => o.value)).toEqual(["interviewer"]);
    fireEvent.click(screen.getByRole("button", { name: "Save rule" }));
    await waitFor(() => expect(saved).toHaveBeenCalled());
    expect(create).toHaveBeenCalledWith(expect.objectContaining({
      trigger: "feedback_overdue", overdue_hours: 24, action: "follow_up_task", assignee: "interviewer",
      template_id: null, task_title: "Submit feedback for {{candidate_name}}", idle_days: null,
    }));
  });

  it("switches a rule on and reports a manual run", async () => {
    vi.spyOn(automation, "rules").mockResolvedValue([rule]);
    const setActive = vi.spyOn(automation, "setActive").mockResolvedValue({ ...rule, is_active: true });
    vi.spyOn(automation, "runNow").mockResolvedValue({ done: 3, skipped: 1, cancelled: 0 });
    render(<AutomationSettings templates={[]} />);
    fireEvent.click(await screen.findByRole("button", { name: "Switch on Stalled in screen" }));
    await waitFor(() => expect(setActive).toHaveBeenCalledWith("rule", true));
    expect(await screen.findByText("Stalled in screen is on, from now.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Run rules now" }));
    expect(await screen.findByText("Ran now: 3 done, 1 skipped, 0 cancelled.")).toBeTruthy();
  });
});

describe("follow-ups", () => {
  const item: FollowUp = { id: "task", title: "Chase Ada Lovelace", due_at: "2026-09-10T09:00:00Z", completed_at: null,
    application_id: "application", candidate_id: "candidate", candidate_name: "Ada Lovelace", job_id: "job",
    job_title: "Engineer", rule_name: "Stalled in screen" };

  it("shows nothing when there is nothing to do", async () => {
    const load = vi.spyOn(automation, "followUps").mockResolvedValue([]);
    const { container } = render(<MemoryRouter><FollowUps /></MemoryRouter>);
    await waitFor(() => expect(load).toHaveBeenCalled());
    expect(container.textContent).toBe("");
  });

  it("marks a follow-up done and removes it", async () => {
    vi.spyOn(automation, "followUps").mockResolvedValue([item]);
    const complete = vi.spyOn(automation, "complete").mockResolvedValue({ ...item, completed_at: "2026-09-13T09:00:00Z" });
    render(<MemoryRouter><FollowUps /></MemoryRouter>);
    fireEvent.click(await screen.findByRole("button", { name: /Done.*Chase Ada Lovelace/ }));
    await waitFor(() => expect(complete).toHaveBeenCalledWith("task"));
    await waitFor(() => expect(screen.queryByText("Chase Ada Lovelace")).toBeNull());
  });
});
