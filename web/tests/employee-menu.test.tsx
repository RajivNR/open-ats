import { render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { App } from "../src/App";
import { api, type Identity, type JobSummary } from "../src/api/client";
import { sourcing } from "../src/api/sourcing";
import { AuthProvider } from "../src/auth";

const employee: Identity = {
  user_id: "user", email: "emma@example.test", full_name: "Emma",
  org_id: "org", role: "limited", can_view_eeo: false,
  expires_at: "2027-01-01T00:00:00Z",
};

function menu() {
  return within(screen.getByRole("navigation", { name: "Primary navigation" }));
}

describe("an Employee's menu", () => {
  afterEach(() => vi.restoreAllMocks());

  it("leaves out what is empty until they are on a hiring team", async () => {
    vi.spyOn(api, "me").mockResolvedValue(employee);
    vi.spyOn(sourcing, "jobs").mockResolvedValue([]);
    vi.spyOn(api, "jobs").mockResolvedValue([]);
    render(<AuthProvider><App /></AuthProvider>);
    await screen.findByRole("navigation", { name: "Primary navigation" });
    await waitFor(() => expect(menu().queryByRole("link", { name: "Candidates" })).toBeNull());
    for (const name of ["Jobs", "Interviews", "Reports"]) expect(menu().queryByRole("link", { name })).toBeNull();
    expect(menu().getByRole("link", { name: "Overview" })).toBeTruthy();
    expect(menu().getByRole("link", { name: "Referrals" })).toBeTruthy();
  });

  it("shows them once they are on a panel or a hiring team", async () => {
    vi.spyOn(api, "me").mockResolvedValue(employee);
    vi.spyOn(sourcing, "jobs").mockResolvedValue([]);
    vi.spyOn(api, "jobs").mockResolvedValue([{ job_id: "j1" } as JobSummary]);
    render(<AuthProvider><App /></AuthProvider>);
    await screen.findByRole("navigation", { name: "Primary navigation" });
    for (const name of ["Jobs", "Candidates", "Interviews", "Reports"]) {
      expect(await menu().findByRole("link", { name })).toBeTruthy();
    }
  });
});
