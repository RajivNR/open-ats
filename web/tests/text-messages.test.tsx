import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { TextMessages, textsApi } from "../src/components/TextMessages";
import { TextMessageSettings, textSetupApi } from "../src/components/TextMessageSettings";

const base = { sms: true, whatsapp: true, phone: "+919876543210", consent: null, messages: [] };
const agreed = { ...base, consent: { granted: true, captured_via: "careers form", occurred_at: "2026-11-01T10:00:00Z" } };
const emptySetup = {
  provider: null, sms_enabled: false, whatsapp_enabled: false, default_country_code: "+91", has_secret: false,
  inbound_url: null, meta_verify_token: null, status: "ok" as const, last_error: null,
};

beforeEach(() => vi.restoreAllMocks());

describe("texting a candidate", () => {
  it("asks for the candidate's agreement before offering to text", async () => {
    vi.spyOn(textsApi, "load").mockResolvedValue(base);
    const consent = vi.spyOn(textsApi, "consent").mockResolvedValue(agreed);
    render(<TextMessages candidateId="c1" />);
    expect(await screen.findByText(/Has not agreed to be texted/)).toBeTruthy();
    expect(screen.queryByLabelText("Message")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "They agreed to texts…" }));
    fireEvent.change(screen.getByLabelText("How did they agree?"), { target: { value: "On our call today" } });
    fireEvent.click(screen.getByRole("button", { name: "Record their agreement" }));
    await waitFor(() => expect(consent).toHaveBeenCalledWith("c1", true, "On our call today"));
    expect(await screen.findByLabelText("Message")).toBeTruthy();
  });

  it("sends by WhatsApp or SMS and shows the thread, with why a message failed", async () => {
    vi.spyOn(textsApi, "load").mockResolvedValue({ ...agreed, messages: [
      { id: "m1", direction: "in", channel: "whatsapp", phone: "+919876543210", body: "Is Tuesday OK?", status: "received", as_template: false, error: null, sent_by_name: null, created_at: "2026-11-02T09:00:00Z" },
      { id: "m2", direction: "out", channel: "whatsapp", phone: "+919876543210", body: "Yes", status: "failed", as_template: false, error: "WhatsApp refused the message (131047): Re-engagement message", sent_by_name: "Riley", created_at: "2026-11-03T09:00:00Z" },
    ] });
    const send = vi.spyOn(textsApi, "send").mockResolvedValue(agreed);
    render(<TextMessages candidateId="c1" />);
    expect(await screen.findByText("Is Tuesday OK?")).toBeTruthy();
    expect(screen.getByText(/Re-engagement message/)).toBeTruthy();
    fireEvent.click(screen.getByLabelText("SMS"));
    fireEvent.change(screen.getByLabelText("Message"), { target: { value: "See you at 10." } });
    fireEvent.click(screen.getByRole("button", { name: "Send SMS" }));
    await waitFor(() => expect(send).toHaveBeenCalledWith("c1", "sms", "See you at 10."));
  });

  it("stays out of the way where texting is not set up", async () => {
    vi.spyOn(textsApi, "load").mockResolvedValue({ ...base, sms: false, whatsapp: false });
    const { container } = render(<TextMessages candidateId="c1" />);
    await waitFor(() => expect(textsApi.load).toHaveBeenCalled());
    expect(container.textContent).toBe("");
  });
});

describe("text message settings", () => {
  it("saves Twilio with SMS and WhatsApp, and shows where replies go", async () => {
    vi.spyOn(textSetupApi, "load").mockResolvedValue(emptySetup);
    const save = vi.spyOn(textSetupApi, "save").mockResolvedValue({
      ...emptySetup, provider: "twilio", sms_enabled: true, whatsapp_enabled: true, has_secret: true,
      inbound_url: "https://ats.example/api/text/twilio/key", twilio_account_sid: "AC" + "a".repeat(32),
    });
    render(<TextMessageSettings />);
    fireEvent.change(await screen.findByLabelText("Account SID"), { target: { value: "AC" + "a".repeat(32) } });
    fireEvent.change(screen.getByLabelText("Auth token"), { target: { value: "tok" } });
    fireEvent.change(screen.getByLabelText(/Send SMS from/), { target: { value: "+15005550006" } });
    fireEvent.change(screen.getByLabelText("WhatsApp sender number"), { target: { value: "+14155238886" } });
    fireEvent.click(screen.getByRole("button", { name: "Save text messages" }));
    await waitFor(() => expect(save).toHaveBeenCalled());
    expect(save.mock.calls[0][0]).toMatchObject({ provider: "twilio", sms_enabled: true, twilio_auth_token: "tok", twilio_content_sid: null });
    expect((await screen.findByLabelText("Webhook address") as HTMLInputElement).value).toBe("https://ats.example/api/text/twilio/key");
    expect(screen.getByText(/registered on DLT/)).toBeTruthy();
  });
});
