import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as client from "../src/api/client";
import { candidatesApi } from "../src/api/candidates";
import { careersSiteApi, type CandidateStatusSettings } from "../src/api/careersSite";
import { countStep } from "../src/careersArrival";
import { PortalStage, type Overview } from "../src/components/CandidatePortal";
import { CareersReport } from "../src/components/CareersReport";
import { CandidateStatusSettingsPanel, JobAlertSettingsPanel } from "../src/components/CareersSettings";
import { JobAlertManagePage, JobAlertSignUp } from "../src/components/JobAlerts";

beforeEach(() => window.sessionStorage.clear());
afterEach(() => {
  vi.restoreAllMocks();
  window.location.hash = "";
});

describe("counting a visit", () => {
  it("counts each step once a visit, with where the visit came from", () => {
    const step = vi.spyOn(careersSiteApi, "step").mockResolvedValue(undefined);
    window.sessionStorage.setItem("ats.arrival.acme", JSON.stringify({ utm_source: "linkedin" }));
    countStep("acme", "job_view", "j1");
    countStep("acme", "job_view", "j1");
    countStep("acme", "job_view", "j2");
    expect(step).toHaveBeenCalledTimes(2);
    expect(step).toHaveBeenCalledWith("acme", "job_view", "j1", { utm_source: "linkedin" });
  });
});

describe("job alerts on the careers site", () => {
  it("signs up with what they want, separately consenting to the talent community", async () => {
    vi.spyOn(careersSiteApi, "alertOptions").mockResolvedValue({ enabled: true, departments: [{ id: "d1", name: "Engineering" }] });
    const signUp = vi.spyOn(careersSiteApi, "signUp").mockResolvedValue({ message: "Check your email: we have sent a link to confirm." });
    render(<JobAlertSignUp slug="acme" />);
    fireEvent.click(await screen.findByRole("button", { name: "Set up a job alert" }));
    fireEvent.change(screen.getByLabelText("Email"), { target: { value: "grace@example.test" } });
    fireEvent.change(screen.getByLabelText("Department"), { target: { value: "d1" } });
    fireEvent.change(screen.getByLabelText("Words to look for (optional)"), { target: { value: "rust" } });
    const community = screen.getByRole("checkbox", { name: /Also join our talent community/ }) as HTMLInputElement;
    expect(community.checked).toBe(false);
    fireEvent.click(community);
    fireEvent.click(screen.getByRole("button", { name: "Email me a link to confirm" }));
    await waitFor(() => expect(signUp).toHaveBeenCalledWith("acme", {
      email: "grace@example.test", name: null, department_id: "d1", place: null, keywords: "rust", join_community: true,
    }));
    expect((await screen.findByRole("status")).textContent).toContain("Check your email");
  });

  it("is not offered when switched off", async () => {
    const options = vi.spyOn(careersSiteApi, "alertOptions").mockResolvedValue({ enabled: false, departments: [] });
    const { container } = render(<JobAlertSignUp slug="acme" open />);
    await waitFor(() => expect(options).toHaveBeenCalled());
    expect(container.textContent).toBe("");
  });

  it("opens an alert from its email link to change or stop it", async () => {
    window.location.hash = "#secret-token-from-the-email";
    vi.spyOn(client.api, "careersJobs").mockRejectedValue(new Error("no"));
    vi.spyOn(careersSiteApi, "alertOptions").mockResolvedValue({ enabled: true, departments: [] });
    vi.spyOn(careersSiteApi, "viewAlert").mockResolvedValue({ email: "lin@example.test", department_id: null, department: null,
      place: null, keywords: "designer", confirmed: true, in_community: true });
    const change = vi.spyOn(careersSiteApi, "changeAlert").mockResolvedValue({ email: "lin@example.test", department_id: null,
      department: null, place: "Leeds", keywords: "designer", confirmed: true, in_community: true });
    const stop = vi.spyOn(careersSiteApi, "stopAlert").mockResolvedValue(undefined);
    render(<MemoryRouter initialEntries={["/careers/acme/alerts"]}><Routes>
      <Route path="/careers/:slug/alerts" element={<JobAlertManagePage />} /></Routes></MemoryRouter>);
    expect(await screen.findByText("lin@example.test")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("City or country"), { target: { value: "Leeds" } });
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(change).toHaveBeenCalledWith("acme", "secret-token-from-the-email",
      { department_id: null, place: "Leeds", keywords: "designer" }));
    fireEvent.click(screen.getByRole("button", { name: "Stop these emails" }));
    expect(await screen.findByText(/Stopped/)).toBeTruthy();
    expect(stop).toHaveBeenCalledWith("acme", "secret-token-from-the-email");
    expect(screen.getByText(/still in our talent community/)).toBeTruthy();
  });
});

type PortalApplication = Overview["applications"][number];
const application = (over: Partial<PortalApplication> = {}): PortalApplication => ({
  application_id: "a1", job_title: "Engineer", applied_at: "2026-10-01T10:00:00Z", status: "Under review", can_withdraw: true,
  stage_label: "First conversation", stage_explanation: "A short call to get to know you.", typical_days: 5,
  stage_since: "2026-10-14T10:00:00Z", steps: ["Received", "Under review", "First conversation", "Interviews", "Offer", "Hired"],
  step_now: "First conversation", ...over,
});

describe("where an application stands", () => {
  it("shows the steps, the one it is at, and what comes next", () => {
    render(<PortalStage application={application()} today={new Date("2026-10-16T10:00:00Z")} />);
    expect(screen.getByText("Now: First conversation.")).toBeTruthy();
    expect(screen.getByText(/A short call to get to know you/)).toBeTruthy();
    expect(screen.getByText(/This usually takes about 5 days. Next: Interviews./)).toBeTruthy();
    const steps = screen.getByRole("list", { name: "Steps for Engineer" });
    expect(steps.querySelector("[aria-current=step]")?.textContent).toBe("First conversation");
    expect(steps.querySelectorAll("li.done")).toHaveLength(2);
  });

  it("says plainly when it is taking longer than usual", () => {
    render(<PortalStage application={application()} today={new Date("2026-10-25T10:00:00Z")} />);
    expect(screen.getByText(/taking longer than usual. The team has not forgotten you./)).toBeTruthy();
  });

  it("shows nothing for a closed application", () => {
    const { container } = render(<PortalStage application={application({ stage_label: null, steps: [] })} />);
    expect(container.textContent).toBe("");
  });
});

const statusSettings: CandidateStatusSettings = {
  updates_enabled: false, site_address_set: true, updates_sent_30_days: 0,
  stages: [
    { stage_kind: "applied", label: "Received", explanation: "We have it.", typical_days: 7, customised: false },
    { stage_kind: "hired", label: "Hired", explanation: "Welcome.", typical_days: null, customised: false },
  ],
};

describe("the team's settings and report", () => {
  it("saves the wording candidates see and switches on updates", async () => {
    vi.spyOn(careersSiteApi, "statusSettings").mockResolvedValue(statusSettings);
    const save = vi.spyOn(careersSiteApi, "saveStatusSettings").mockResolvedValue({ ...statusSettings, updates_enabled: true });
    render(<CandidateStatusSettingsPanel />);
    fireEvent.change(await screen.findByLabelText("Applied stages are called"), { target: { value: "With our recruiters" } });
    fireEvent.change(screen.getByLabelText("Usually takes (days)"), { target: { value: "4" } });
    fireEvent.click(screen.getByRole("checkbox", { name: /Email candidates who wait longer than usual/ }));
    fireEvent.click(screen.getByRole("button", { name: "Save wording" }));
    await waitFor(() => expect(save).toHaveBeenCalledWith({
      stages: [
        { stage_kind: "applied", label: "With our recruiters", explanation: "We have it.", typical_days: 4 },
        { stage_kind: "hired", label: "Hired", explanation: "Welcome.", typical_days: null },
      ],
      updates_enabled: true,
    }));
  });

  it("lists who signed up for job alerts and removes someone who asks", async () => {
    vi.spyOn(candidatesApi, "pools").mockResolvedValue([{ id: "p1", name: "Community", members: 3 }]);
    vi.spyOn(careersSiteApi, "alertSettings").mockResolvedValue({ enabled: true, community_pool_id: "p1", community_pool_name: "Community",
      confirmed: 2, pending: 1, community: 1, people: [
        { id: "x1", email: "sam@example.test", name: "Sam", department: null, place: "Leeds", keywords: "rust", join_community: true,
          confirmed_at: "2026-10-10T10:00:00Z", last_sent_at: null, candidate_id: "c1" },
      ] });
    const remove = vi.spyOn(careersSiteApi, "removeAlert").mockResolvedValue(undefined);
    render(<MemoryRouter><JobAlertSettingsPanel /></MemoryRouter>);
    expect(await screen.findByText("Sam")).toBeTruthy();
    expect(screen.getByText(/Leeds · “rust”/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Remove sam@example.test" }));
    fireEvent.click(screen.getByRole("button", { name: "Confirm remove" }));
    await waitFor(() => expect(remove).toHaveBeenCalledWith("x1"));
  });

  it("reports the way from a visit to applying", async () => {
    vi.spyOn(careersSiteApi, "analytics").mockResolvedValue({ since: "2026-07-19", alerts_confirmed: 4, alerts_community: 1,
      funnel: [
        { event: "list_view", label: "Saw the job list", count: 200 }, { event: "job_view", label: "Opened a job", count: 120 },
        { event: "apply_start", label: "Started applying", count: 30 }, { event: "step_questions", label: "Reached the questions", count: 10 },
        { event: "step_send", label: "Reached the last step", count: 24 }, { event: "submitted", label: "Applied", count: 18 },
      ],
      sources: [{ source: "linkedin", label: "LinkedIn", job_views: 60, apply_starts: 15, applications: 9, hires: 1 }],
      jobs: [{ job_id: "j1", title: "Engineer", job_views: 120, apply_starts: 30, applications: 18, hires: 1 }],
      days: [] });
    render(<MemoryRouter><CareersReport days={90} /></MemoryRouter>);
    expect(await screen.findByText("25%")).toBeTruthy();
    expect(screen.getByText("60%")).toBeTruthy();
    expect(screen.getByText("10 reached the questions, on jobs that ask them.")).toBeTruthy();
    expect(screen.getAllByText("LinkedIn").length).toBeGreaterThan(0);
  });
});
