import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { integrations, type EmailAccount, type EmailSetup, type IntegrationStatus } from "../src/api/integrations";
import { EmailSettings } from "../src/components/EmailSettings";

const status: IntegrationStatus = {
  calendar: { prerequisite: null, providers: [] },
  email: { outgoing: "disabled", source: null, ready: false, problem: "Email is not set up yet, so emails wait in the outbox.",
    from_address: null, smtp_host: null, incoming: "disabled", reply_address: null, waiting: 2, failed_last_week: 0, background_running: true },
  single_sign_on: { providers: 0, active: 0, verified_domains: 0 },
  job_boards: { careers_path: "/careers/acme", published_jobs: 0, indexing: "off", indexing_problem: null,
    notified_last_month: 0, waiting: 0, failed: 0, last_notified_at: null, last_error: null },
  developers: { active_api_keys: 0, active_webhooks: 0, failed_deliveries: 0 },
  transcripts: { on: false, problem: "Choose a speech-to-text service under Settings → Interview recording.", service_host: null, source: null },
};

const account: EmailAccount = {
  enabled: true, smtp_host: "smtp.gmail.com", smtp_port: 587, smtp_security: "starttls", smtp_username: "jobs@acme.test",
  password_saved: true, from_address: "jobs@acme.test", from_name: "Acme Recruiting",
  last_test_at: null, last_test_ok: null, last_test_error: null, updated_at: "2026-10-01T10:00:00Z",
};

function setup(overrides: Partial<EmailSetup> = {}): EmailSetup {
  return {
    account: null, server_account: null, source: null, ready: false,
    problem: "Email is not set up yet, so emails wait in the outbox.", test_recipient: "me@acme.test",
    site_address: { address: null, source: null, locked: null },
    background: { last_ran_at: new Date().toISOString(), running: true, in_app: true },
    ...overrides,
  };
}

const show = () => render(<MemoryRouter><EmailSettings status={status} /></MemoryRouter>);

beforeEach(() => {
  vi.restoreAllMocks();
});

describe("email settings", () => {
  it("sets up an account from a provider's settings", async () => {
    vi.spyOn(integrations, "emailSetup").mockResolvedValue(setup());
    const save = vi.spyOn(integrations, "saveEmailAccount").mockResolvedValue(setup({ account, source: "organization", ready: true, problem: null }));
    show();
    const card = await screen.findByRole("region", { name: "Email account" });
    const form = within(card).getByRole("form", { name: "Email account setup" });
    // Nothing to fill in until a provider is chosen, which fills in what it can.
    expect(within(form).queryByLabelText("Mail server *")).toBeNull();
    fireEvent.change(within(form).getByLabelText("Email provider"), { target: { value: "gmail" } });
    expect(within(form).getByText(/turns down your usual password/)).toBeTruthy();
    expect(within(form).getByRole("link", { name: "Create an app password (opens in a new tab)" })).toBeTruthy();
    expect(within(form).getByLabelText("Mail server *")).toHaveProperty("value", "smtp.gmail.com");
    expect(within(form).getByLabelText("Port *")).toHaveProperty("value", "587");

    fireEvent.change(within(form).getByLabelText("Username"), { target: { value: " jobs@acme.test " } });
    expect(within(form).getByLabelText("Password *")).toHaveProperty("required", true);
    fireEvent.change(within(form).getByLabelText("Password *"), { target: { value: "abcd efgh ijkl mnop" } });
    fireEvent.change(within(form).getByLabelText("From address *"), { target: { value: "jobs@acme.test" } });
    fireEvent.change(within(form).getByLabelText("From name"), { target: { value: "Acme Recruiting" } });
    fireEvent.click(within(form).getByRole("button", { name: "Save account" }));

    await waitFor(() => expect(save).toHaveBeenCalledWith({
      enabled: true, smtp_host: "smtp.gmail.com", smtp_port: 587, smtp_security: "starttls",
      smtp_username: "jobs@acme.test", smtp_password: "abcd efgh ijkl mnop",
      from_address: "jobs@acme.test", from_name: "Acme Recruiting",
    }));
    expect((await screen.findByRole("status")).textContent).toBe("Saved. Send a test email to check it works.");
    const saved = screen.getByRole("region", { name: "Email account" });
    expect(within(saved).getByText("Acme Recruiting <jobs@acme.test>")).toBeTruthy();
    expect(within(saved).getByText("Saved")).toBeTruthy();
  });

  it("sends a test email, and says what to do when it fails", async () => {
    vi.spyOn(integrations, "emailSetup").mockResolvedValue(setup({ account, source: "organization", ready: true, problem: null }));
    const failed = { ...account, last_test_at: new Date().toISOString(), last_test_ok: false,
      last_test_error: "The mail server turned down the username or password. Gmail and Microsoft 365 need an app password rather than your usual one." };
    const test = vi.spyOn(integrations, "sendTestEmail")
      .mockResolvedValueOnce({ ok: true, sent_to: "me@acme.test", problem: null,
        setup: setup({ account: { ...account, last_test_at: new Date().toISOString(), last_test_ok: true }, source: "organization", ready: true, problem: null }) })
      .mockResolvedValueOnce({ ok: false, sent_to: "me@acme.test", problem: failed.last_test_error,
        setup: setup({ account: failed, source: "organization", ready: true, problem: null }) });
    show();
    const card = await screen.findByRole("region", { name: "Email account" });
    expect(within(card).getByText("to me@acme.test")).toBeTruthy();
    fireEvent.click(within(card).getByRole("button", { name: "Send a test email" }));
    expect((await screen.findByRole("status")).textContent).toMatch(/^Test email sent to me@acme.test\./);
    expect(within(card).getByText(/^Worked just now/)).toBeTruthy();

    fireEvent.click(within(card).getByRole("button", { name: "Send a test email" }));
    expect((await screen.findByRole("alert")).textContent).toContain("need an app password");
    await waitFor(() => expect(test).toHaveBeenCalledTimes(2));
    expect(within(card).getByText(/^Failed just now/)).toBeTruthy();
    expect(within(card).getByText("Needs attention")).toBeTruthy();
  });

  it("keeps a saved password unless the server or username changes", async () => {
    vi.spyOn(integrations, "emailSetup").mockResolvedValue(setup({ account, source: "organization", ready: true, problem: null }));
    const save = vi.spyOn(integrations, "saveEmailAccount").mockResolvedValue(setup({ account: { ...account, enabled: false } }));
    show();
    const card = await screen.findByRole("region", { name: "Email account" });
    fireEvent.click(within(card).getByRole("button", { name: "Edit" }));
    const form = within(card).getByRole("form", { name: "Email account setup" });
    expect(within(form).getByLabelText("Email provider")).toHaveProperty("value", "gmail");
    const password = within(form).getByLabelText("Password");
    expect(password.getAttribute("placeholder")).toBe("Saved. Leave blank to keep it.");
    fireEvent.change(within(form).getByLabelText("Mail server *"), { target: { value: "smtp.office365.com" } });
    expect(within(form).getByLabelText("Password *")).toHaveProperty("required", true);
    expect(within(form).getByText("A different server or username needs the password entered again.")).toBeTruthy();
    fireEvent.change(within(form).getByLabelText("Mail server *"), { target: { value: "smtp.gmail.com" } });
    fireEvent.click(within(form).getByRole("button", { name: "Cancel" }));

    // Turning it off keeps everything else, the password included.
    fireEvent.click(within(card).getByRole("button", { name: "Turn off" }));
    await waitFor(() => expect(save).toHaveBeenCalledWith({
      enabled: false, smtp_host: "smtp.gmail.com", smtp_port: 587, smtp_security: "starttls", smtp_username: "jobs@acme.test",
      from_address: "jobs@acme.test", from_name: "Acme Recruiting",
    }));
    expect(save.mock.calls[0][0]).not.toHaveProperty("smtp_password");
  });

  it("removes the account only after confirmation", async () => {
    vi.spyOn(integrations, "emailSetup").mockResolvedValue(setup({ account, source: "organization", ready: true, problem: null }));
    const remove = vi.spyOn(integrations, "removeEmailAccount").mockResolvedValue(setup());
    show();
    const card = await screen.findByRole("region", { name: "Email account" });
    fireEvent.click(within(card).getByRole("button", { name: "Remove" }));
    expect(within(card).getByText(/Remove this account and its saved password\?/)).toBeTruthy();
    expect(remove).not.toHaveBeenCalled();
    fireEvent.click(within(card).getByRole("button", { name: "Confirm remove" }));
    await waitFor(() => expect(remove).toHaveBeenCalled());
    expect(within(screen.getByRole("region", { name: "Email account" })).getByRole("form", { name: "Email account setup" })).toBeTruthy();
  });

  it("sets the site address, starting from the address this page is open at", async () => {
    vi.spyOn(integrations, "emailSetup").mockResolvedValue(setup());
    const save = vi.spyOn(integrations, "saveSiteAddress").mockResolvedValue(
      setup({ site_address: { address: window.location.origin, source: "app", locked: null } }));
    show();
    const site = await screen.findByRole("region", { name: "Site address" });
    expect(within(site).getByText("Not set")).toBeTruthy();
    const input = within(site).getByLabelText("Address people reach openATS at");
    expect(input).toHaveProperty("value", window.location.origin);
    fireEvent.click(within(site).getByRole("button", { name: "Use this address" }));
    await waitFor(() => expect(save).toHaveBeenCalledWith(window.location.origin));
    expect(within(screen.getByRole("region", { name: "Site address" })).getByText("Set")).toBeTruthy();
  });

  it("says when background work has stopped, and how to start it", async () => {
    vi.spyOn(integrations, "emailSetup").mockResolvedValue(setup({
      background: { last_ran_at: "2026-09-30T08:00:00Z", running: false, in_app: false },
    }));
    show();
    const card = await screen.findByRole("region", { name: "Background work" });
    expect(within(card).getByText("Not running")).toBeTruthy();
    expect(within(card).getByText("python -m ats.worker")).toBeTruthy();
  });
});
