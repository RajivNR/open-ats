import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { api, ApiError } from "../src/api/client";
import { AuthProvider } from "../src/auth";
import { Login } from "../src/pages/Login";
import { passkeyApi } from "../src/passkeys";

/**
 * A sign-in that never reached openATS must not look like a wrong password, or
 * people retype a correct one while the real problem is which server answered.
 */

async function signIn() {
  render(<AuthProvider><Login /></AuthProvider>);
  fireEvent.change(screen.getByLabelText("Work email"), { target: { value: "dev@example.test" } });
  fireEvent.click(screen.getByRole("button", { name: "Continue" }));
  fireEvent.change(await screen.findByLabelText("Password"), { target: { value: "development-password" } });
  fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
}

beforeEach(() => {
  vi.restoreAllMocks();
  vi.spyOn(api, "me").mockRejectedValue(new ApiError(401, "Not signed in."));
  vi.spyOn(api, "discoverSso").mockResolvedValue({ single_sign_on: false });
  vi.spyOn(api, "signInOptions").mockResolvedValue({ providers: [] });
});

describe("signing in with the company's Google or Microsoft account", () => {
  it("offers the providers the install names, before an address is typed", async () => {
    vi.spyOn(api, "signInOptions").mockResolvedValue({ providers: [
      { name: "Google Workspace", brand: "google", start_url: "/api/auth/sso/start?provider_id=1" },
      { name: "Entra", brand: "microsoft", start_url: "/api/auth/sso/start?provider_id=2" },
      { name: "Okta", brand: null, start_url: "/api/auth/sso/start?provider_id=3" },
    ] });
    render(<AuthProvider><Login /></AuthProvider>);
    const google = await screen.findByRole("link", { name: "Continue with Google" });
    expect(google.getAttribute("href")).toBe("/api/auth/sso/start?provider_id=1");
    expect(screen.getByRole("link", { name: "Continue with Microsoft" }).getAttribute("href")).toBe("/api/auth/sso/start?provider_id=2");
    // Anything else goes by the name its administrator gave it.
    expect(screen.getByRole("link", { name: "Continue with Okta" })).toBeTruthy();
  });

  it("offers nothing extra when the install names no provider, or does not answer", async () => {
    vi.spyOn(api, "signInOptions").mockRejectedValue(new ApiError(500, "Request failed (500)."));
    render(<AuthProvider><Login /></AuthProvider>);
    await waitFor(() => expect(api.signInOptions).toHaveBeenCalled());
    expect(screen.queryByRole("link", { name: /^Continue with/ })).toBeNull();
    expect(screen.getByRole("button", { name: "Continue" })).toBeTruthy();
  });

  it.each([
    ["microsoft" as const, "Continue with Microsoft"],
    ["google" as const, "Continue with Google"],
    [null, "Continue to single sign-on"],
  ])("names the provider an address is routed to (%s)", async (brand, label) => {
    vi.spyOn(api, "discoverSso").mockResolvedValue({
      single_sign_on: true, organization: "Dev Co", brand, start_url: "/api/auth/sso/start?provider_id=9",
    });
    render(<AuthProvider><Login /></AuthProvider>);
    fireEvent.change(screen.getByLabelText("Work email"), { target: { value: "ada@devco.example" } });
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    const link = await screen.findByRole("link", { name: label });
    expect(link.getAttribute("href")).toBe("/api/auth/sso/start?provider_id=9");
  });
});

describe("signing in", () => {
  it("shows the server's message for credentials it rejected", async () => {
    vi.spyOn(api, "login").mockRejectedValue(new ApiError(401, "Those credentials are not valid."));
    await signIn();
    expect(await screen.findByText("Those credentials are not valid.")).toBeTruthy();
  });

  it.each([
    ["another application's 404", new ApiError(404, "Not Found")],
    ["the development proxy with no API behind it", new ApiError(500, "Request failed (500).")],
    ["no response at all", new TypeError("Failed to fetch")],
  ])("says the password was not checked after %s", async (_case, failure) => {
    vi.spyOn(api, "login").mockRejectedValue(failure);
    await signIn();
    expect(await screen.findByText(/your password was not checked/)).toBeTruthy();
    expect(screen.queryByText("Not Found")).toBeNull();
  });

  it("signs in with a passkey, without an email or password", async () => {
    Object.defineProperty(window, "PublicKeyCredential", { configurable: true, value: function PublicKeyCredential() {} });
    Object.defineProperty(navigator, "credentials", { configurable: true, value: { create: vi.fn(), get: vi.fn() } });
    const passkey = vi.spyOn(passkeyApi, "signIn").mockResolvedValue(undefined);
    render(<AuthProvider><Login /></AuthProvider>);
    const me = vi.spyOn(api, "me").mockClear();
    fireEvent.click(screen.getByRole("button", { name: "Sign in with a passkey" }));
    await waitFor(() => expect(passkey).toHaveBeenCalled());
    await waitFor(() => expect(me).toHaveBeenCalled());
    delete (window as { PublicKeyCredential?: unknown }).PublicKeyCredential;
  });
});
