import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { integrations, type ApiKeyRow, type WebhookRow } from "../src/api/integrations";
import { IntegrationsSettings } from "../src/components/IntegrationsSettings";

const key: ApiKeyRow = { id: "key", name: "HRIS sync", prefix: "atsk_abc123", access: "read_only",
  created_at: "2026-09-13T09:00:00Z", created_by_name: "Owner", expires_at: null, last_used_at: null,
  revoked_at: null, status: "active" };
const hook: WebhookRow = { id: "hook", url: "https://example.com/events", description: null,
  events: ["application.created"], is_active: true, secret_prefix: "whsec_abcd", created_at: "2026-09-13T09:00:00Z",
  pending: 0, delivered: 3, failed: 1, last_delivery_at: null };

beforeEach(() => {
  vi.restoreAllMocks();
  vi.spyOn(integrations, "events").mockResolvedValue([
    { type: "application.created", description: "An application was made." },
    { type: "candidate.erased", description: "A candidate's data was erased." },
  ]);
});

describe("API keys", () => {
  it("shows a new key once and asks before revoking", async () => {
    vi.spyOn(integrations, "keys").mockResolvedValue([key]);
    vi.spyOn(integrations, "webhooks").mockResolvedValue([]);
    const issue = vi.spyOn(integrations, "issueKey").mockResolvedValue({ ...key, id: "new", name: "Reports", token: "atsk_secret-token" });
    const revoke = vi.spyOn(integrations, "revokeKey").mockResolvedValue({ ...key, status: "revoked" });
    render(<IntegrationsSettings />);

    fireEvent.change(await screen.findByLabelText("Key name *"), { target: { value: "Reports" } });
    fireEvent.change(screen.getByLabelText("Access *"), { target: { value: "read_write" } });
    fireEvent.click(screen.getByRole("button", { name: "Issue API key" }));
    await waitFor(() => expect(issue).toHaveBeenCalledWith({ name: "Reports", access: "read_write", expires_in_days: null }));
    expect((await screen.findByLabelText("New API key") as HTMLInputElement).value).toBe("atsk_secret-token");
    fireEvent.click(screen.getByRole("button", { name: "I have stored it" }));
    expect(screen.queryByLabelText("New API key")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Revoke HRIS sync" }));
    expect(revoke).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Confirm revoke" }));
    await waitFor(() => expect(revoke).toHaveBeenCalledWith("key"));
  });
});

describe("webhooks", () => {
  it("creates an endpoint for chosen events and shows its secret once", async () => {
    vi.spyOn(integrations, "keys").mockResolvedValue([]);
    vi.spyOn(integrations, "webhooks").mockResolvedValue([]);
    const create = vi.spyOn(integrations, "createWebhook").mockResolvedValue({ ...hook, secret: "whsec_signing" });
    render(<IntegrationsSettings />);
    fireEvent.click(await screen.findByRole("button", { name: "Add a webhook" }));
    fireEvent.change(screen.getByLabelText("Receiver URL *"), { target: { value: "https://example.com/events" } });
    await screen.findByText("candidate.erased");
    fireEvent.click(screen.getByLabelText(/candidate\.erased/));
    fireEvent.click(screen.getByRole("button", { name: "Save webhook" }));
    await waitFor(() => expect(create).toHaveBeenCalledWith({ url: "https://example.com/events", description: null,
      events: ["application.created", "candidate.erased"], is_active: true }));
    expect((await screen.findByLabelText("Signing secret") as HTMLInputElement).value).toBe("whsec_signing");
  });

  it("sends a test event and retries a failed delivery", async () => {
    vi.spyOn(integrations, "keys").mockResolvedValue([]);
    vi.spyOn(integrations, "webhooks").mockResolvedValue([hook]);
    const test = vi.spyOn(integrations, "test").mockResolvedValue(hook);
    vi.spyOn(integrations, "deliveries").mockResolvedValue([{ id: "d", event_id: "e", event_type: "ping", status: "failed",
      attempts: 8, last_status_code: 500, last_error: "The receiver answered 500.", next_attempt_at: "2026-09-13T09:00:00Z",
      delivered_at: null, created_at: "2026-09-13T09:00:00Z" }]);
    const retry = vi.spyOn(integrations, "retry").mockResolvedValue({ id: "d", event_id: "e", event_type: "ping", status: "pending",
      attempts: 0, last_status_code: 500, last_error: null, next_attempt_at: "2026-09-13T09:00:00Z", delivered_at: null,
      created_at: "2026-09-13T09:00:00Z" });
    render(<IntegrationsSettings />);
    fireEvent.click(await screen.findByRole("button", { name: "Send test event" }));
    await waitFor(() => expect(test).toHaveBeenCalledWith("hook"));
    expect(await screen.findByText(/Test event queued/)).toBeTruthy();
    fireEvent.click(screen.getByText("Recent deliveries"));
    fireEvent.click(await screen.findByRole("button", { name: "Retry" }));
    await waitFor(() => expect(retry).toHaveBeenCalledWith("d"));
  });
});
