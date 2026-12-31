import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { describe, expect, it, vi } from "vitest";
import { request } from "../src/api/client";
import { SettingsPage } from "../src/pages/Settings";

const identity = { user_id: "user", role: "admin", org_id: "org", email: "me@example.test", full_name: "Me" };
vi.mock("../src/auth", () => ({ useAuth: () => ({ identity }) }));
vi.mock("../src/api/client", async original => ({
  ...await original<typeof import("../src/api/client")>(),
  request: vi.fn((path: string) => Promise.resolve(path === "/team" ? {
    members: [
      { user_id: "user", full_name: "Me", email: "me@example.test", role: "admin", is_active: true, two_factor_enabled: false },
      { user_id: "riley", full_name: "Riley Recruiter", email: "riley@example.test", role: "recruiter", is_active: true, two_factor_enabled: true },
    ],
    invitations: [
      { id: "waiting", email: "new@example.test", role: "interviewer", expires_at: "2099-01-01T00:00:00Z", accepted_at: null, revoked_at: null, email_status: "sent" },
      { id: "used", email: "old@example.test", role: "recruiter", expires_at: "2026-01-01T00:00:00Z", accepted_at: "2025-12-30T00:00:00Z", revoked_at: null },
    ],
  } : path.startsWith("/settings/") || path.startsWith("/team/") ? {} : {
    organization: { name: "Acme", primary_timezone: "Europe/London", primary_locale: "en-GB" }, email_backend: "smtp",
    department: [
      { id: "data", name: "Data", is_active: true, parent_id: null },
      { id: "old", name: "Old team", is_active: false, parent_id: null },
      { id: "ml", name: "Machine learning", is_active: true, parent_id: "data" },
    ],
    location: [], candidate_source: [],
    email_template: [{ id: "ack", name: "Application received", subject: "Thanks for applying", body_md: "Hi", kind: "acknowledgement", is_active: true }],
  })),
}));

const open = (path: string) => render(<MemoryRouter initialEntries={[path]}><Routes>
  <Route path="/settings" element={<SettingsPage />} /><Route path="/settings/:section" element={<SettingsPage />} />
</Routes></MemoryRouter>);

describe("settings page", () => {
  it("tells anyone but an administrator why, without asking the server first", () => {
    identity.role = "recruiter";
    vi.mocked(request).mockClear();
    try {
      open("/settings/team");
      expect(screen.getByRole("heading", { name: "Settings are for administrators" })).toBeTruthy();
      expect(screen.getByText(/signed in as a recruiter/)).toBeTruthy();
      // Somewhere to go instead: their own settings.
      expect(screen.getByRole("link", { name: "Go to Account" }).getAttribute("href")).toBe("/account");
      expect(request).not.toHaveBeenCalled();
    } finally {
      identity.role = "admin";
    }
  });

  it("starts with a grouped overview instead of every form at once", () => {
    open("/settings");
    expect(screen.getByRole("heading", { level: 1, name: "Settings and team" })).toBeTruthy();
    expect(screen.getByRole("region", { name: "Hiring process" })).toBeTruthy();
    expect(screen.getByRole("link", { name: /^Scorecards/ }).getAttribute("href")).toBe("/settings/scorecards");
    expect(screen.queryByRole("textbox")).toBeNull();
  });

  it("opens one section and moves between sections from the menu", async () => {
    open("/settings");
    fireEvent.click(screen.getByRole("link", { name: /^Organization/ }));
    expect(await screen.findByLabelText("Organization name *")).toHaveProperty("value", "Acme");
    expect(screen.queryByRole("button", { name: "Invite someone" })).toBeNull();
    const menu = screen.getByRole("navigation", { name: "Settings sections" });
    fireEvent.click(menu.querySelector('a[href="/settings/team"]')!);
    expect(await screen.findByRole("button", { name: "Invite someone" })).toBeTruthy();
    expect(screen.queryByLabelText("Organization name *")).toBeNull();
  });

  it("sends an unknown section back to the overview", () => {
    open("/settings/nothing-here");
    expect(screen.getByRole("heading", { level: 1, name: "Settings and team" })).toBeTruthy();
  });

  it("points to Integrations, and old links to what moved there still arrive", () => {
    open("/settings");
    expect(screen.getByRole("link", { name: /^Integrations/ }).getAttribute("href")).toBe("/integrations");
    expect(screen.queryByRole("link", { name: /^Single sign-on/ })).toBeNull();
    for (const [from, to] of [["/settings/integrations", "/integrations/api"], ["/settings/single-sign-on", "/integrations/single-sign-on"]]) {
      const { unmount } = render(<MemoryRouter initialEntries={[from]}><Routes>
        <Route path="/settings/:section" element={<SettingsPage />} />
        <Route path="/integrations/:section" element={<p>Arrived at {to}</p>} />
      </Routes></MemoryRouter>);
      expect(screen.getByText(`Arrived at ${to}`)).toBeTruthy();
      unmount();
    }
  });

  it("lists the team as a table and opens a form only for the person being changed", async () => {
    open("/settings/team");
    const members = await screen.findByRole("table", { name: "Team members" });
    const riley = within(members).getByText("Riley Recruiter").closest("tr")!;
    expect(riley.textContent).toContain("riley@example.test");
    expect(riley.textContent).toContain("Recruiter");
    expect(screen.queryByRole("button", { name: "Update access" })).toBeNull();
    fireEvent.click(within(riley).getByRole("button", { name: "Change access for Riley Recruiter" }));
    expect(screen.getByLabelText("Role *")).toHaveProperty("value", "recruiter");
    expect(screen.getByRole("button", { name: "Reset two-factor sign-in" })).toBeTruthy();

    // Only invitations still waiting sit in the table; used ones are one click away.
    const waiting = screen.getByRole("table", { name: "Invitations waiting" });
    expect(within(waiting).getByText("new@example.test")).toBeTruthy();
    expect(within(waiting).queryByText("old@example.test")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Show 1 past invitation" }));
    expect(screen.getByText("old@example.test")).toBeTruthy();
    fireEvent.click(within(waiting).getByRole("button", { name: "Revoke invitation" }));
    await waitFor(() => expect(screen.queryByRole("table", { name: "Invitations waiting" })).toBeNull());
    expect(request).toHaveBeenCalledWith("/team/invitations/waiting", { method: "DELETE" });
  });

  it("adds, renames and switches off reference data in place", async () => {
    open("/settings/references");
    const departments = await screen.findByRole("region", { name: "Departments" });
    expect(within(departments).getByText("switched off", { exact: false })).toBeTruthy();
    fireEvent.change(within(departments).getByLabelText("New department"), { target: { value: "Finance" } });
    fireEvent.click(within(departments).getByRole("button", { name: "Add" }));
    await waitFor(() => expect(request).toHaveBeenCalledWith("/settings/reference/department",
      expect.objectContaining({ method: "POST", body: JSON.stringify({ name: "Finance", parent_id: null }) })));
    // By its own name, not the "inside Data" its sub-department carries.
    const data = within(departments).getByText("Data", { selector: "strong" }).closest("li")!;
    // Switching off says nothing about where the department sits, so the
    // server is told nothing about it and leaves it alone.
    fireEvent.click(within(data).getByRole("button", { name: "Switch off" }));
    await waitFor(() => expect(request).toHaveBeenCalledWith("/settings/reference/department/data",
      { method: "PUT", body: JSON.stringify({ name: "Data", is_active: false }) }));
    fireEvent.click(within(data).getByRole("button", { name: "Rename or move" }));
    fireEvent.change(screen.getByLabelText("Rename Data"), { target: { value: "Data & AI" } });
    fireEvent.click(within(departments).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(request).toHaveBeenCalledWith("/settings/reference/department/data",
      { method: "PUT", body: JSON.stringify({ name: "Data & AI", is_active: true, parent_id: null }) }));
  });

  it("shows which department sits inside which, and moves one into another", async () => {
    open("/settings/references");
    const departments = await screen.findByRole("region", { name: "Departments" });
    // The tree, not the order the rows arrived in: a child follows its parent
    // and says whose it is.
    const rows = within(departments).getAllByRole("listitem").map((row) => row.textContent);
    expect(rows[0]).toContain("Data");
    expect(rows[1]).toContain("Machine learning");
    expect(rows[1]).toContain("inside Data");
    expect(within(departments).getByText("Machine learning").closest("li")!.className).toContain("settings-child");

    // A department cannot be offered a home inside itself or anything under it.
    fireEvent.click(within(within(departments).getByText("Data", { selector: "strong" }).closest("li")!)
      .getByRole("button", { name: "Rename or move" }));
    const where = within(departments).getByLabelText("Which department Data sits inside");
    const offered = within(where).getAllByRole("option").map((option) => option.textContent);
    expect(offered).not.toContain("Data");
    expect(offered.some((label) => label?.includes("Machine learning"))).toBe(false);
    expect(offered).toContain("Old team");

    fireEvent.change(where, { target: { value: "old" } });
    fireEvent.click(within(departments).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(request).toHaveBeenCalledWith("/settings/reference/department/data",
      { method: "PUT", body: JSON.stringify({ name: "Data", is_active: true, parent_id: "old" }) }));
  });

  it("adds a department straight into another", async () => {
    open("/settings/references");
    const departments = await screen.findByRole("region", { name: "Departments" });
    fireEvent.change(within(departments).getByLabelText("New department"), { target: { value: "Platform" } });
    fireEvent.change(within(departments).getByLabelText("Inside which department"), { target: { value: "data" } });
    fireEvent.click(within(departments).getByRole("button", { name: "Add" }));
    await waitFor(() => expect(request).toHaveBeenCalledWith("/settings/reference/department",
      expect.objectContaining({ method: "POST", body: JSON.stringify({ name: "Platform", parent_id: "data" }) })));
  });

  it("lists email templates and edits one at a time", async () => {
    open("/settings/templates");
    const table = await screen.findByRole("table", { name: "Email templates" });
    expect(within(table).getByText("Thanks for applying")).toBeTruthy();
    expect(within(table).getByText("Acknowledgement")).toBeTruthy();
    expect(screen.queryByLabelText("Subject *")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Edit Application received" }));
    expect(screen.getByLabelText("Subject *")).toHaveProperty("value", "Thanks for applying");
  });
});
