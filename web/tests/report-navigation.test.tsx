import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, useLocation, useNavigate } from "react-router";
import { beforeEach, expect, it, vi } from "vitest";
import { api, type JobSummary } from "../src/api/client";
import { reportsApi } from "../src/api/reports";
import { workflows } from "../src/api/workflows";
import { Reports } from "../src/pages/Reports";

const auth = vi.hoisted(() => ({ role: "admin" }));
vi.mock("../src/auth", () => ({ useAuth: () => ({ identity: { role: auth.role } }) }));

function Address() {
  const location = useLocation();
  const navigate = useNavigate();
  return <><output data-testid="address">{location.search}</output><button onClick={() => navigate(-1)}>Go back</button></>;
}

beforeEach(() => {
  auth.role = "admin";
  vi.spyOn(api, "jobs").mockResolvedValue([{ job_id: "j1", title: "Engineer", reference: "ENG-1" }] as JobSummary[]);
  vi.spyOn(reportsApi, "weeklySummary").mockResolvedValue({ subscribed: false, preview_subject: null, preview_body: null });
});

it("opens the linked waiting list, keeps paging in the address and links to actionable records", async () => {
  const load = vi.spyOn(workflows, "report").mockResolvedValue({ total: 201, offset: 100, limit: 100, rows: [
    { candidate_id: "c1", candidate_name: "Ada Waiting", job_id: "j1", job_title: "Engineer", days_in_stage: 20 },
  ] });
  render(<MemoryRouter initialEntries={["/reports?view=detailed&report=waiting&job=j1&offset=100"]}><Reports /><Address /></MemoryRouter>);
  await waitFor(() => expect(load).toHaveBeenLastCalledWith("waiting", 100, "j1"));
  expect((await screen.findByRole("link", { name: "Ada Waiting" })).getAttribute("href")).toBe("/candidates/c1?tab=applications");
  expect(screen.getByRole("link", { name: "Engineer" }).getAttribute("href")).toBe("/jobs/j1");
  expect(screen.getByRole("link", { name: "Export CSV" }).getAttribute("href")).toBe("/api/reports/waiting/export?job_id=j1");
  fireEvent.click(screen.getByRole("button", { name: "Next" }));
  await waitFor(() => expect(load).toHaveBeenLastCalledWith("waiting", 200, "j1"));
  expect(screen.getByTestId("address").textContent).toContain("offset=200");
  fireEvent.click(screen.getByRole("button", { name: "Go back" }));
  await waitFor(() => expect(load).toHaveBeenLastCalledWith("waiting", 100, "j1"));
  fireEvent.change(screen.getByLabelText("Report"), { target: { value: "sources" } });
  await waitFor(() => expect(load).toHaveBeenLastCalledWith("sources", 0, ""));
  expect(screen.getByTestId("address").textContent).toBe("?view=detailed&report=sources");
});

it("ignores malformed paging and an admin-only report link for a recruiter", async () => {
  auth.role = "recruiter";
  const load = vi.spyOn(workflows, "report").mockResolvedValue({ total: 0, offset: 0, limit: 100, rows: [] });
  render(<MemoryRouter initialEntries={["/reports?view=detailed&report=retention&offset=-1"]}><Reports /></MemoryRouter>);
  await waitFor(() => expect(load).toHaveBeenCalledWith("pipeline", 0, ""));
  expect(load).not.toHaveBeenCalledWith("retention", expect.anything(), expect.anything());
  expect(screen.queryByRole("option", { name: "Retention due" })).toBeNull();
});
