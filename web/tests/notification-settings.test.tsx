import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import * as client from "../src/api/client";
import { NotificationSettings } from "../src/components/NotificationSettings";

describe("email notifications", () => {
  it("shows the person's own setting and saves a change to it", async () => {
    const request = vi.spyOn(client, "request").mockImplementation(async (path: string, init?: RequestInit) =>
      (init?.method === "PUT" ? JSON.parse(String(init.body)) : { email: true, applicant_digest: true }) as never);
    render(<NotificationSettings />);

    const box = await screen.findByLabelText("Email me when something needs me") as HTMLInputElement;
    expect(box.checked).toBe(true);
    fireEvent.click(box);
    await waitFor(() => expect(request).toHaveBeenCalledWith("/account/notifications",
      { method: "PUT", body: JSON.stringify({ email: false, applicant_digest: true }) }));
    expect((await screen.findByRole("status")).textContent).toContain("You will not get these emails.");
    expect(box.checked).toBe(false);
    // The morning list goes only with the other emails.
    expect((screen.getByLabelText("Each morning, email me who applied to my jobs") as HTMLInputElement).disabled).toBe(true);
  });

  it("turns the morning list of new applicants off on its own", async () => {
    const request = vi.spyOn(client, "request").mockImplementation(async (path: string, init?: RequestInit) =>
      (init?.method === "PUT" ? JSON.parse(String(init.body)) : { email: true, applicant_digest: true }) as never);
    render(<NotificationSettings />);

    const digest = await screen.findByLabelText("Each morning, email me who applied to my jobs") as HTMLInputElement;
    expect(digest.checked).toBe(true);
    fireEvent.click(digest);
    await waitFor(() => expect(request).toHaveBeenCalledWith("/account/notifications",
      { method: "PUT", body: JSON.stringify({ email: true, applicant_digest: false }) }));
    expect((await screen.findByRole("status")).textContent).toContain("No more morning lists.");
    expect((screen.getByLabelText("Email me when something needs me") as HTMLInputElement).checked).toBe(true);
  });
});
