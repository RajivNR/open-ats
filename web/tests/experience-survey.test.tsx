import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { describe, expect, it, vi } from "vitest";
import { ApiError } from "../src/api/client";
import { npsLabel, surveyApi, type SurveyReport } from "../src/api/survey";
import { ExperienceReport, SurveySettings } from "../src/components/ExperienceSurvey";
import { SurveyPage } from "../src/pages/Survey";

vi.mock("../src/auth", () => ({
  useAuth: () => ({ identity: { user_id: "me", role: "admin", org_id: "org", email: "me@example.test", full_name: "Me" } }),
}));

describe("labels", () => {
  it("writes a net promoter score with its sign", () => {
    expect(npsLabel(12)).toBe("+12");
    expect(npsLabel(-5)).toBe("-5");
    expect(npsLabel(0)).toBe("0");
    expect(npsLabel(null)).toBe("—");
  });
});

describe("the survey setting", () => {
  it("switches it on with the moments chosen", async () => {
    vi.spyOn(surveyApi, "setting").mockResolvedValue({ enabled: false, on_rejection: true, on_hire: true,
      rejected_after_interview_only: true, delay_days: 1, enabled_at: null });
    const save = vi.spyOn(surveyApi, "save").mockResolvedValue({ enabled: true, on_rejection: true, on_hire: false,
      rejected_after_interview_only: true, delay_days: 2, enabled_at: "2026-10-02T09:00:00Z" });
    render(<SurveySettings />);
    fireEvent.click(await screen.findByLabelText("Send the survey"));
    fireEvent.click(screen.getByLabelText("Candidates who are hired"));
    fireEvent.change(screen.getByLabelText("Days to wait after the decision"), { target: { value: "2" } });
    fireEvent.click(screen.getByRole("button", { name: "Save survey setting" }));
    await waitFor(() => expect(save).toHaveBeenCalledWith({ enabled: true, on_rejection: true, on_hire: false,
      rejected_after_interview_only: true, delay_days: 2 }));
    expect(await screen.findByText(/Asking about applications closed since/)).toBeTruthy();
  });
});

const report = (over: Partial<SurveyReport> = {}): SurveyReport => ({
  minimum: 5, invited: 20, answered: 9, responses: 9,
  groups: [
    { group: "all", responses: 9, held_back: false, nps: 11, kept_informed: 3.4, treated_well: 4.2, reasonable_time: 2.9 },
    { group: "rejected", responses: 4, held_back: true, nps: null, kept_informed: null, treated_well: null, reasonable_time: null },
    { group: "hired", responses: 5, held_back: false, nps: 100, kept_informed: 4.6, treated_well: 4.8, reasonable_time: 4 },
  ],
  comments: ["Reply sooner"],
  ...over,
});

describe("the totals in Reports", () => {
  it("shows the score and response rate, and holds small groups back", async () => {
    vi.spyOn(surveyApi, "setting").mockResolvedValue({ enabled: true, on_rejection: true, on_hire: true,
      rejected_after_interview_only: true, delay_days: 1, enabled_at: "2026-09-01T00:00:00Z" });
    const load = vi.spyOn(surveyApi, "report").mockResolvedValue(report());
    const onJob = vi.fn();
    render(<MemoryRouter><ExperienceReport days={90} job="" jobs={[]} onDays={vi.fn()} onJob={onJob} /></MemoryRouter>);
    const totals = await screen.findByLabelText("Survey totals");
    expect(within(totals).getByRole("group", { name: "Would recommend applying (NPS)" }).textContent).toContain("+11");
    expect(within(totals).getByRole("group", { name: "Responses" }).textContent).toContain("45% of the 20 asked in this period answered");
    const table = screen.getByRole("table", { name: "Survey results by group" });
    const rejected = within(table).getByRole("row", { name: /Not taken forward/ });
    expect(rejected.textContent).toContain("Held back: fewer than 5 responses");
    expect(within(table).getByRole("row", { name: /Hired/ }).textContent).toContain("+100");
    expect(screen.getByText("“Reply sooner”")).toBeTruthy();
    expect(load.mock.calls[0]![1]).toBeUndefined();
  });

  it("says when the survey is off, and when nobody has answered", async () => {
    vi.spyOn(surveyApi, "setting").mockResolvedValue({ enabled: false, on_rejection: true, on_hire: true,
      rejected_after_interview_only: true, delay_days: 1, enabled_at: null });
    vi.spyOn(surveyApi, "report").mockResolvedValue(report({ responses: 0, invited: 0, answered: 0, groups: [], comments: [] }));
    render(<MemoryRouter><ExperienceReport days={90} job="" jobs={[]} onDays={vi.fn()} onJob={vi.fn()} /></MemoryRouter>);
    expect(await screen.findByText("No responses yet")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Switch it on in Settings" }).getAttribute("href")).toBe("/settings/experience-survey");
  });
});

function openPage() {
  return render(<MemoryRouter initialEntries={["/survey/secret"]}>
    <Routes><Route path="/survey/:token" element={<SurveyPage />} /></Routes></MemoryRouter>);
}

describe("the candidate's survey page", () => {
  it("needs a score, then sends the answers and thanks them", async () => {
    vi.spyOn(surveyApi, "page").mockResolvedValue({ state: "open", organization: "Acme", job_title: "Engineer" });
    const answer = vi.spyOn(surveyApi, "answer").mockResolvedValue({ state: "answered", organization: "Acme", job_title: "Engineer" });
    openPage();
    expect(await screen.findByRole("heading", { name: "How was applying for Engineer?" })).toBeTruthy();
    const send = screen.getByRole("button", { name: "Send my answers" }) as HTMLButtonElement;
    expect(send.disabled).toBe(true);
    fireEvent.click(screen.getByLabelText("8"));
    fireEvent.click(within(screen.getByRole("group", { name: /kept informed/ })).getByLabelText("Agree"));
    fireEvent.change(screen.getByLabelText("What is one thing we could do better? (optional)"), { target: { value: " Reply sooner " } });
    fireEvent.click(send);
    await waitFor(() => expect(answer).toHaveBeenCalledWith("secret", {
      recommend: 8, kept_informed: 4, treated_well: null, reasonable_time: null, better: "Reply sooner",
    }));
    expect(await screen.findByRole("heading", { name: "Thank you" })).toBeTruthy();
  });

  it("explains a closed survey and a link that does not exist", async () => {
    vi.spyOn(surveyApi, "page").mockResolvedValueOnce({ state: "expired", organization: "Acme", job_title: "Engineer" })
      .mockRejectedValueOnce(new ApiError(404, "No such survey link."));
    const view = openPage();
    expect(await screen.findByRole("heading", { name: "This survey has closed" })).toBeTruthy();
    view.unmount();
    openPage();
    expect((await screen.findByRole("alert")).textContent).toBe("This survey link does not exist. Check the address in your email.");
  });
});
