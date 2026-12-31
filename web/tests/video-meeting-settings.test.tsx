import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { videoMeetingsApi, VideoMeetingSettings } from "../src/components/VideoMeetingSettings";

const fresh = { jitsi_base_url: "https://meet.jit.si", zoom: null };
const withZoom = { jitsi_base_url: "https://meet.jit.si", zoom: { account_id: "acct-1", client_id: "client-1", status: "ok" as const, last_error: null } };

beforeEach(() => vi.restoreAllMocks());

describe("video meeting settings", () => {
  it("saves the Zoom app with its secret and never shows the secret again", async () => {
    vi.spyOn(videoMeetingsApi, "setup").mockResolvedValue(fresh);
    const save = vi.spyOn(videoMeetingsApi, "save").mockResolvedValue(withZoom);
    render(<VideoMeetingSettings />);
    expect(await screen.findByText("Not set up")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Account ID"), { target: { value: " acct-1 " } });
    fireEvent.change(screen.getByLabelText("Client ID"), { target: { value: "client-1" } });
    fireEvent.change(screen.getByLabelText("Client secret"), { target: { value: "s3cret" } });
    fireEvent.click(screen.getByRole("button", { name: "Save video meetings" }));
    await waitFor(() => expect(save).toHaveBeenCalledWith({
      jitsi_base_url: "https://meet.jit.si", zoom_account_id: "acct-1", zoom_client_id: "client-1", zoom_client_secret: "s3cret",
    }));
    expect(await screen.findByText("Saved. Zoom accepted the app.")).toBeTruthy();
    expect((screen.getByLabelText("Client secret") as HTMLInputElement).value).toBe("");
    expect(screen.getByPlaceholderText(/Saved\. Enter a new one/)).toBeTruthy();
  });

  it("shows why Zoom needs attention, and removes it on request", async () => {
    vi.spyOn(videoMeetingsApi, "setup").mockResolvedValue({ ...withZoom, zoom: { ...withZoom.zoom, status: "error", last_error: "The Zoom app is missing a permission." } });
    const save = vi.spyOn(videoMeetingsApi, "save").mockResolvedValue(fresh);
    render(<VideoMeetingSettings />);
    expect(await screen.findByText(/Last problem: The Zoom app is missing a permission/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Remove Zoom" }));
    await waitFor(() => expect(save).toHaveBeenCalledWith({ jitsi_base_url: "https://meet.jit.si" }));
    expect(await screen.findByText(/Zoom removed/)).toBeTruthy();
  });
});
