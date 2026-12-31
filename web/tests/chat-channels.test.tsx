import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { integrations, type ChatChannelRow, type EventInfo } from "../src/api/integrations";
import { ChatChannels } from "../src/components/ChatChannels";

const catalog: EventInfo[] = [
  { type: "application.created", description: "An application was made, on the careers site or by a recruiter." },
  { type: "offer.accepted", description: "An offer was accepted." },
  { type: "application.hired", description: "A candidate was hired." },
];
const channel: ChatChannelRow = {
  id: "c1", kind: "slack", name: "#hiring", url_hint: "hooks.slack.com/…mnop", events: ["application.created"],
  include_names: false, is_active: true, created_at: "2026-10-25T10:00:00Z", pending: 0, delivered: 4, failed: 0,
  last_delivery_at: "2026-10-25T11:00:00Z", last_error: null,
};

beforeEach(() => {
  vi.restoreAllMocks();
  vi.spyOn(integrations, "chatEvents").mockResolvedValue(catalog);
});

describe("chat channels", () => {
  it("adds a channel without names by default, sending the address once", async () => {
    vi.spyOn(integrations, "chatChannels").mockResolvedValue([]);
    const add = vi.spyOn(integrations, "addChatChannel").mockResolvedValue(channel);
    render(<ChatChannels />);
    fireEvent.click(await screen.findByRole("button", { name: "Add a channel" }));
    fireEvent.change(screen.getByLabelText(/Name/), { target: { value: "#hiring" } });
    fireEvent.change(screen.getByLabelText(/Webhook URL/), { target: { value: "https://hooks.slack.com/services/T/B/x" } });
    fireEvent.click(screen.getByRole("button", { name: "Save channel" }));
    await waitFor(() => expect(add).toHaveBeenCalledWith({
      kind: "slack", name: "#hiring", url: "https://hooks.slack.com/services/T/B/x",
      events: ["application.created", "offer.accepted", "application.hired"], include_names: false, is_active: true,
    }));
  });

  it("shows only a hint of the address, and keeps it when edited without a new one", async () => {
    vi.spyOn(integrations, "chatChannels").mockResolvedValue([channel]);
    const edit = vi.spyOn(integrations, "editChatChannel").mockResolvedValue(channel);
    render(<ChatChannels />);
    expect(await screen.findByText(/Posts to hooks\.slack\.com\/…mnop\. Leaves candidates' names out\./)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Edit channel" }));
    expect(screen.getByLabelText(/leave empty to keep the current one/)).toBeTruthy();
    fireEvent.click(screen.getByLabelText("Include candidates' names"));
    fireEvent.click(screen.getByRole("button", { name: "Save channel" }));
    await waitFor(() => expect(edit).toHaveBeenCalledWith("c1", expect.objectContaining({ url: null, include_names: true })));
  });

  it("asks for a new address when switching to Teams", async () => {
    vi.spyOn(integrations, "chatChannels").mockResolvedValue([channel]);
    render(<ChatChannels />);
    fireEvent.click(await screen.findByRole("button", { name: "Edit channel" }));
    fireEvent.click(screen.getByLabelText("Microsoft Teams"));
    expect((screen.getByLabelText(/Webhook URL/) as HTMLInputElement).required).toBe(true);
    expect(screen.getByText(/Post to a channel when a webhook request is received/)).toBeTruthy();
  });

  it("sends a test message and confirms before removing", async () => {
    vi.spyOn(integrations, "chatChannels").mockResolvedValue([channel]);
    const test = vi.spyOn(integrations, "testChatChannel").mockResolvedValue(channel);
    const remove = vi.spyOn(integrations, "removeChatChannel").mockResolvedValue(undefined);
    render(<ChatChannels />);
    fireEvent.click(await screen.findByRole("button", { name: "Send a test message" }));
    await screen.findByText(/Test message queued/);
    expect(test).toHaveBeenCalledWith("c1");
    fireEvent.click(screen.getByRole("button", { name: "Remove…" }));
    expect(remove).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Remove channel" }));
    await waitFor(() => expect(remove).toHaveBeenCalledWith("c1"));
  });

  it("puts a Telegram bot token and chat ID together into one address", async () => {
    vi.spyOn(integrations, "chatChannels").mockResolvedValue([]);
    const add = vi.spyOn(integrations, "addChatChannel").mockResolvedValue({ ...channel, kind: "telegram", url_hint: "Telegram chat @hiring_news" });
    render(<ChatChannels />);
    fireEvent.click(await screen.findByRole("button", { name: "Add a channel" }));
    fireEvent.click(screen.getByLabelText("Telegram"));
    expect(screen.queryByLabelText(/Webhook URL/)).toBeNull();
    fireEvent.change(screen.getByLabelText(/Name/), { target: { value: "Hiring news" } });
    fireEvent.change(screen.getByLabelText(/Bot token/), { target: { value: " 123456789:AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsawQ " } });
    fireEvent.change(screen.getByLabelText(/Chat ID/), { target: { value: "@hiring_news" } });
    fireEvent.click(screen.getByRole("button", { name: "Save channel" }));
    await waitFor(() => expect(add).toHaveBeenCalled());
    expect(add.mock.calls[0][0]).toMatchObject({
      kind: "telegram",
      url: "https://api.telegram.org/bot123456789:AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsawQ/sendMessage?chat_id=%40hiring_news",
    });
  });

  it("explains how to get a Discord webhook", async () => {
    vi.spyOn(integrations, "chatChannels").mockResolvedValue([]);
    render(<ChatChannels />);
    fireEvent.click(await screen.findByRole("button", { name: "Add a channel" }));
    fireEvent.click(screen.getByLabelText("Discord"));
    expect(screen.getByText(/Integrations → Webhooks → New Webhook/)).toBeTruthy();
    expect(screen.getByPlaceholderText("https://discord.com/api/webhooks/…")).toBeTruthy();
  });
});
