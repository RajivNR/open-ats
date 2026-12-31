import { StrictMode } from "react";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { App } from "../src/App";
import { api, ApiError, type Identity } from "../src/api/client";
import { AuthProvider, useAuth } from "../src/auth";

const identity: Identity = {
  user_id: "user", email: "recruiter@example.test", full_name: "Recruiter",
  org_id: "org", role: "recruiter", can_view_eeo: false,
  expires_at: "2027-01-01T00:00:00Z",
};

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>(done => { resolve = done; });
  return { promise, resolve };
}

function Probe() {
  const auth = useAuth();
  return <>
    <span>{auth.loading ? "Checking" : auth.identity?.full_name ?? "Signed out"}</span>
    {auth.error && <p role="alert">{auth.error}</p>}
    <button onClick={() => { void auth.refresh().catch(() => {}); }}>Refresh</button>
    <button onClick={() => { void auth.signOut(); }}>Sign out</button>
    <button onClick={() => { void auth.signIn("recruiter@example.test", "password"); }}>Sign in</button>
  </>;
}

describe("session recovery", () => {
  it("shows a retryable outage instead of a login form when the initial session check fails", async () => {
    vi.spyOn(api, "me").mockRejectedValueOnce(new ApiError(503, "Temporarily unavailable"))
      .mockRejectedValueOnce(new ApiError(401, "Sign in first."));
    render(<AuthProvider><App /></AuthProvider>);
    expect((await screen.findByRole("alert")).textContent).toContain("Temporarily unavailable");
    expect(screen.queryByLabelText("Work email")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await screen.findByLabelText("Work email");
    expect(screen.queryByRole("alert")).toBeNull();
    expect(api.me).toHaveBeenCalledTimes(2);
  });

  it("can recover from a network failure without discarding the known identity", async () => {
    vi.spyOn(api, "me").mockResolvedValueOnce(identity)
      .mockRejectedValueOnce(new TypeError("Failed to fetch"))
      .mockResolvedValueOnce(identity);
    render(<AuthProvider><Probe /></AuthProvider>);
    await screen.findByText("Recruiter");
    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    await screen.findByRole("alert");
    expect(screen.getByText("Recruiter")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
    await screen.findByText("Recruiter");
  });

  it("ignores an older initial check under StrictMode", async () => {
    const older = deferred<Identity>();
    vi.spyOn(api, "me").mockReturnValueOnce(older.promise).mockResolvedValueOnce(identity);
    render(<StrictMode><AuthProvider><Probe /></AuthProvider></StrictMode>);
    await screen.findByText("Recruiter");
    await act(async () => { older.resolve({ ...identity, full_name: "Old workspace" }); });
    expect(screen.queryByText("Old workspace")).toBeNull();
    expect(screen.getByText("Recruiter")).toBeTruthy();
  });

  it("does not restore an old session when a check finishes after sign-out", async () => {
    const pending = deferred<Identity>();
    vi.spyOn(api, "me").mockResolvedValueOnce(identity).mockReturnValueOnce(pending.promise);
    vi.spyOn(api, "logout").mockResolvedValue();
    render(<AuthProvider><Probe /></AuthProvider>);
    await screen.findByText("Recruiter");
    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    fireEvent.click(screen.getByRole("button", { name: "Sign out" }));
    await screen.findByText("Signed out");
    await act(async () => { pending.resolve(identity); });
    expect(screen.getByText("Signed out")).toBeTruthy();
  });

  it("does not overwrite a successful sign-in with an older session response", async () => {
    const pending = deferred<Identity>();
    vi.spyOn(api, "me").mockReturnValueOnce(pending.promise);
    vi.spyOn(api, "login").mockResolvedValue(identity);
    render(<AuthProvider><Probe /></AuthProvider>);
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
    await screen.findByText("Recruiter");
    await act(async () => { pending.resolve({ ...identity, full_name: "Old workspace" }); });
    expect(screen.getByText("Recruiter")).toBeTruthy();
    expect(screen.queryByText("Old workspace")).toBeNull();
  });
});
