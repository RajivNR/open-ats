import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { calendarApi, type CalendarSettings } from "../src/components/CalendarConnection";
import { CalendarConnection } from "../src/components/CalendarConnection";

const providers: CalendarSettings["providers"] = [
  { provider: "google", available: true, reason: null },
  { provider: "microsoft", available: true, reason: null },
];

const connected: CalendarSettings = {
  providers,
  connection: { id: "c", provider: "google", account_email: "ivy@gmail.test", can_write: false, status: "active",
    last_error: null, last_error_at: null, last_read_at: "2026-09-14T10:00:00Z", last_write_at: null,
    pending_writes: 0, failed_writes: 0, created_at: "2026-09-14T09:00:00Z" },
};

describe("calendar connection", () => {
  it("says how the provider's return trip went, and clears it from the address", async () => {
    window.history.replaceState(null, "", "/account?calendar=error&message=Calendar%20access%20was%20not%20granted.");
    vi.spyOn(calendarApi, "mine").mockResolvedValue({ providers, connection: null });
    render(<CalendarConnection />);
    expect((await screen.findByRole("alert")).textContent).toBe("Calendar access was not granted.");
    expect(window.location.search).toBe("");
    expect(screen.getByRole("button", { name: "Connect Google Calendar" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Connect Microsoft Outlook" })).toBeTruthy();
  });

  it("disconnects only after confirmation", async () => {
    const mine = vi.spyOn(calendarApi, "mine").mockResolvedValueOnce(connected).mockResolvedValueOnce({ providers, connection: null });
    const disconnect = vi.spyOn(calendarApi, "disconnect").mockResolvedValue(undefined);
    render(<CalendarConnection />);
    expect(await screen.findByText("ivy@gmail.test", { exact: false })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Disconnect" }));
    expect(disconnect).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Confirm disconnect" }));
    await waitFor(() => expect(disconnect).toHaveBeenCalledTimes(1));
    expect(await screen.findByText("Disconnected. openATS no longer reads or writes that calendar.")).toBeTruthy();
    expect(mine).toHaveBeenCalledTimes(2);
  });

  it("asks a member whose connection stopped working to reconnect", async () => {
    vi.spyOn(calendarApi, "mine").mockResolvedValue({ providers, connection: {
      ...connected.connection!, status: "revoked", last_error: "The calendar provider no longer accepts this connection." } });
    render(<CalendarConnection />);
    expect((await screen.findByRole("alert")).textContent).toContain("stopped working");
    expect(screen.getByRole("button", { name: "Reconnect Google Calendar" })).toBeTruthy();
  });

  it("makes event writing an explicit opt-in and can upgrade a read-only connection", async () => {
    vi.spyOn(calendarApi, "mine").mockResolvedValueOnce({ providers, connection: null });
    const connect = vi.spyOn(calendarApi, "connect").mockRejectedValue(new Error("stay here"));
    const first = render(<CalendarConnection />);
    fireEvent.click(await screen.findByRole("checkbox", { name: /Also add, update, and remove/ }));
    fireEvent.click(screen.getByRole("button", { name: "Connect Google Calendar" }));
    await waitFor(() => expect(connect).toHaveBeenCalledWith("google", true));
    first.unmount();

    vi.spyOn(calendarApi, "mine").mockResolvedValueOnce(connected);
    render(<CalendarConnection />);
    fireEvent.click(await screen.findByRole("button", { name: "Enable interview event sync" }));
    await waitFor(() => expect(connect).toHaveBeenLastCalledWith("google", true));
  });

  it("tells a workspace without calendar setup what is missing", async () => {
    vi.spyOn(calendarApi, "mine").mockResolvedValue({ connection: null, providers: [
      { provider: "google", available: false, reason: "Set CALENDAR_TOKEN_KEYS, used to encrypt calendar tokens before they are stored." },
      { provider: "microsoft", available: false, reason: "Set CALENDAR_TOKEN_KEYS, used to encrypt calendar tokens before they are stored." },
    ] });
    render(<CalendarConnection />);
    expect(await screen.findByText(/not set up for this workspace yet/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Connect/ })).toBeNull();
  });
});
