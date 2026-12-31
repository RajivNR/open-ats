import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { integrations, type CalendarProviderSetup, type CalendarSetup, type IntegrationStatus } from "../src/api/integrations";
import { calendarApi } from "../src/components/CalendarConnection";
import { sourcesApi } from "../src/api/sources";
import { IntegrationsPage } from "../src/pages/Integrations";

const auth = vi.hoisted(() => ({ role: "admin" }));
vi.mock("../src/auth", () => ({
  useAuth: () => ({ identity: { user_id: "user", role: auth.role, org_id: "org", email: "me@example.test", full_name: "Me" } }),
}));

const google: CalendarProviderSetup = {
  provider: "google", name: "Google Workspace", source: "none", is_enabled: false, client_id: null, secret_saved: false,
  tenant: null, redirect_uri: "https://ats.example.test/api/calendar/callback/google", connected_members: 0,
  problem: "Google Workspace calendars are not set up yet.", updated_at: null,
};
const microsoft: CalendarProviderSetup = {
  provider: "microsoft", name: "Microsoft 365", source: "workspace", is_enabled: true, client_id: "1a2b3c4d-0000-4000-8000-00000000abcd",
  secret_saved: true, tenant: "contoso.onmicrosoft.com", redirect_uri: "https://ats.example.test/api/calendar/callback/microsoft",
  connected_members: 2, problem: null, updated_at: "2026-09-24T10:00:00Z",
};
const setup: CalendarSetup = { prerequisite: null, providers: [google, microsoft] };
const status: IntegrationStatus = {
  calendar: setup,
  email: { outgoing: "smtp", source: "server", ready: true, problem: null, from_address: "jobs@acme.test", smtp_host: "smtp.acme.test",
    incoming: "disabled", reply_address: null, waiting: 3, failed_last_week: 0, background_running: true },
  single_sign_on: { providers: 0, active: 0, verified_domains: 0 },
  job_boards: { careers_path: "/careers/acme", published_jobs: 4, indexing: "off", indexing_problem: "Set GOOGLE_INDEXING_CREDENTIALS_FILE.",
    notified_last_month: 0, waiting: 0, failed: 0, last_notified_at: null, last_error: null },
  developers: { active_api_keys: 1, active_webhooks: 1, failed_deliveries: 2 },
  transcripts: { on: true, problem: null, service_host: "api.openai.com", source: "organization" },
};

const open = (path: string) => render(<MemoryRouter initialEntries={[path]}><Routes>
  <Route path="/integrations" element={<IntegrationsPage />} /><Route path="/integrations/:section" element={<IntegrationsPage />} />
</Routes></MemoryRouter>);

beforeEach(() => {
  auth.role = "admin";
  vi.restoreAllMocks();
  vi.spyOn(integrations, "status").mockResolvedValue(status);
  vi.spyOn(integrations, "calendarSetup").mockResolvedValue(setup);
  vi.spyOn(sourcesApi, "jobBoards").mockResolvedValue({ boards: [] });
  vi.spyOn(sourcesApi, "links").mockResolvedValue({ links: [], can_manage: true, sources: [] });
  vi.spyOn(calendarApi, "mine").mockResolvedValue({ connection: null, providers: [
    { provider: "google", available: false, reason: "Google Workspace calendars are not set up yet." },
    { provider: "microsoft", available: true, reason: null },
  ] });
});

describe("integrations page", () => {
  it("gives administrators an overview of every integration beside a side menu", async () => {
    open("/integrations");
    expect(screen.getByRole("heading", { level: 1, name: "Integrations" })).toBeTruthy();
    const menu = screen.getByRole("navigation", { name: "Integrations" });
    expect(within(menu).getAllByRole("link").map(link => link.textContent)).toEqual(
      ["Overview", "Calendar", "Video meetings", "Email", "Text messages", "Chat channels", "E-signature", "Single sign-on", "Job boards", "API keys and webhooks", "AI assistants", "Speech to text"]);

    const googleCard = await screen.findByRole("link", { name: /^Google Workspace/ });
    expect(googleCard.textContent).toContain("Not set up");
    expect(googleCard.getAttribute("href")).toBe("/integrations/calendar");
    expect(screen.getByRole("link", { name: /^Microsoft 365/ }).textContent).toContain("2 people connected.");
    expect(screen.getByRole("link", { name: /^Outgoing email/ }).textContent).toContain("Sending");
    expect(screen.getByRole("link", { name: /^Webhooks/ }).textContent).toContain("2 deliveries failed.");
    // Transcripts are set up with interview recording, in Settings; the card links there.
    const transcripts = screen.getByRole("link", { name: /^Interview transcripts/ });
    expect(transcripts.textContent).toContain("Recordings are transcribed by api.openai.com.");
    expect(transcripts.getAttribute("href")).toBe("/settings/interview-recording#transcripts");
    expect(within(menu).getByRole("link", { name: /^Speech to text/ }).getAttribute("href")).toBe("/settings/interview-recording#transcripts");
    // The menu flags the section that needs attention.
    expect(within(menu).getByLabelText("needs attention").closest("a")?.getAttribute("href")).toBe("/integrations/api");
  });

  it("keeps everyone else to connecting their own calendar", async () => {
    auth.role = "interviewer";
    open("/integrations");
    expect(await screen.findByRole("heading", { level: 2, name: "Your calendar" })).toBeTruthy();
    expect(screen.getByRole("heading", { level: 1, name: "Calendar" })).toBeTruthy();
    expect(screen.queryByRole("navigation", { name: "Integrations" })).toBeNull();
    expect(screen.queryByRole("region", { name: "Calendar providers" })).toBeNull();
    expect(integrations.status).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Connect Microsoft Outlook" })).toBeTruthy();
  });

  it("sets up Google Workspace with the redirect URI to register", async () => {
    const save = vi.spyOn(integrations, "saveCalendarProvider").mockResolvedValue({
      prerequisite: null, providers: [{ ...google, source: "workspace", is_enabled: true, client_id: "123-abc.apps.googleusercontent.com", secret_saved: true, problem: null }, microsoft] });
    open("/integrations/calendar");
    const card = await screen.findByRole("article", { name: "Google Workspace" });
    fireEvent.click(within(card).getByRole("button", { name: "Set up Google Workspace" }));
    const form = within(card).getByRole("form", { name: "Google Workspace setup" });
    expect(within(form).getByLabelText(/Redirect URI to register/)).toHaveProperty("value", google.redirect_uri);
    fireEvent.change(within(form).getByLabelText("Client ID *"), { target: { value: " 123-abc.apps.googleusercontent.com " } });
    fireEvent.change(within(form).getByLabelText("Client secret *"), { target: { value: "shh" } });
    fireEvent.click(within(form).getByRole("button", { name: "Save Google Workspace" }));

    await waitFor(() => expect(save).toHaveBeenCalledWith("google",
      { client_id: "123-abc.apps.googleusercontent.com", client_secret: "shh", tenant: null, is_enabled: true }));
    expect((await screen.findByRole("status")).textContent).toBe("Saved. People can now connect their Google Workspace calendars.");
    expect(within(screen.getByRole("article", { name: "Google Workspace" })).getByText("On")).toBeTruthy();
    // The member's own connection reloads, since what can be connected changed.
    await waitFor(() => expect(calendarApi.mine).toHaveBeenCalledTimes(2));
  });

  it("turns a provider off, and removes a setup only after confirmation", async () => {
    const save = vi.spyOn(integrations, "saveCalendarProvider").mockResolvedValue({
      prerequisite: null, providers: [google, { ...microsoft, is_enabled: false, problem: "Microsoft 365 calendars are turned off for this workspace." }] });
    const remove = vi.spyOn(integrations, "removeCalendarProvider").mockResolvedValue({
      prerequisite: null, providers: [google, { ...microsoft, source: "none", client_id: null, secret_saved: false, connected_members: 0 }] });
    open("/integrations/calendar");
    let card = await screen.findByRole("article", { name: "Microsoft 365" });
    fireEvent.click(within(card).getByRole("button", { name: "Turn off Microsoft 365" }));
    await waitFor(() => expect(save).toHaveBeenCalledWith("microsoft",
      { client_id: microsoft.client_id, tenant: "contoso.onmicrosoft.com", is_enabled: false }));
    card = screen.getByRole("article", { name: "Microsoft 365" });
    expect(within(card).getByText("Off")).toBeTruthy();
    expect(within(card).getByText(/not checked while it is off/)).toBeTruthy();

    fireEvent.click(within(card).getByRole("button", { name: "Remove" }));
    expect(within(card).getByText(/2 people connected through it will need to reconnect/)).toBeTruthy();
    expect(remove).not.toHaveBeenCalled();
    fireEvent.click(within(card).getByRole("button", { name: "Confirm remove" }));
    await waitFor(() => expect(remove).toHaveBeenCalledWith("microsoft"));
    expect(within(screen.getByRole("article", { name: "Microsoft 365" })).getByText("Not set up")).toBeTruthy();
  });

  it("reports how email stands above the account it is sent through", async () => {
    vi.spyOn(integrations, "emailSetup").mockResolvedValue({
      account: null, server_account: { smtp_host: "smtp.acme.test", from_address: "jobs@acme.test" }, source: "server",
      ready: true, problem: null, test_recipient: "me@example.test",
      site_address: { address: "https://ats.acme.test", source: "server", locked: "Set by whoever runs this server (PUBLIC_BASE_URL), so it is changed there." },
      background: { last_ran_at: new Date().toISOString(), running: true, in_app: true },
    });
    open("/integrations/email");
    const outgoing = await screen.findByRole("region", { name: "Outgoing email" });
    expect(within(outgoing).getByText("smtp.acme.test")).toBeTruthy();
    expect(within(outgoing).getByText("3 emails")).toBeTruthy();
    const account = await screen.findByRole("region", { name: "Email account" });
    expect(within(account).getByText(/Until you set up your own, email goes through this server’s account/)).toBeTruthy();
    // The server decides the site address here, so it is shown, not offered.
    const site = screen.getByRole("region", { name: "Site address" });
    expect(within(site).getByText("https://ats.acme.test")).toBeTruthy();
    expect(within(site).queryByRole("textbox")).toBeNull();
  });

  it("flags email that cannot go because background work has stopped", async () => {
    vi.mocked(integrations.status).mockResolvedValue({ ...status, email: { ...status.email, background_running: false } });
    open("/integrations");
    const card = await screen.findByRole("link", { name: /^Outgoing email/ });
    expect(card.textContent).toContain("Needs attention");
    expect(card.textContent).toContain("Background work is not running");
  });
});
