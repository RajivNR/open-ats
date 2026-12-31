import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { scimApi, ScimSettings } from "../src/components/ScimSettings";

const empty = { base_url: "https://ats.example.test/api/scim/v2", default_role: "interviewer" as const, token: null, sso_active: false };
const withToken = { ...empty, sso_active: true, token: { prefix: "scim_AbCdEf", created_at: "2026-10-25T10:00:00Z", last_used_at: null } };

beforeEach(() => vi.restoreAllMocks());

describe("SCIM provisioning settings", () => {
  it("makes a token, shows it once, and says single sign-on is needed", async () => {
    vi.spyOn(scimApi, "setup").mockResolvedValue(empty);
    const issue = vi.spyOn(scimApi, "issue").mockResolvedValue({ ...withToken, secret: "scim_AbCdEf-secret" });
    render(<ScimSettings />);
    expect(await screen.findByText(/people added by SCIM sign in through it/)).toBeTruthy();
    expect(screen.getByText("https://ats.example.test/api/scim/v2")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("People added by SCIM join as"), { target: { value: "recruiter" } });
    fireEvent.click(screen.getByRole("button", { name: "Make a SCIM token" }));
    await waitFor(() => expect(issue).toHaveBeenCalledWith("recruiter"));
    expect((screen.getByLabelText("SCIM token") as HTMLInputElement).value).toBe("scim_AbCdEf-secret");
    fireEvent.click(screen.getByRole("button", { name: "I have stored it" }));
    expect(screen.queryByLabelText("SCIM token")).toBeNull();
  });

  it("asks before replacing or revoking a token", async () => {
    vi.spyOn(scimApi, "setup").mockResolvedValue(withToken);
    const revoke = vi.spyOn(scimApi, "revoke").mockResolvedValue(empty);
    render(<ScimSettings />);
    expect(await screen.findByText(/scim_AbCdEf… made/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Stop provisioning…" }));
    expect(revoke).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Stop provisioning" }));
    await waitFor(() => expect(revoke).toHaveBeenCalled());
    expect(await screen.findByText(/People already added stay as they are/)).toBeTruthy();
  });
});
