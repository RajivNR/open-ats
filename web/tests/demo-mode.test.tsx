import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { api, ApiError } from "../src/api/client";
import { AuthProvider } from "../src/auth";
import { DemoBanner, resetDemoCache } from "../src/demo";
import { Login } from "../src/pages/Login";

const demo = {
  enabled: true, password: "development-password", reset_hour_utc: 3,
  personas: [{ email: "recruiter@example.test", name: "Riley Recruiter", role: "recruiter", description: "Runs jobs." }],
};

function serveDemo(body: unknown) {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    if (String(input).endsWith("/api/demo")) {
      return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
    }
    return new Response("{}", { status: 404, headers: { "Content-Type": "application/json" } });
  });
}

beforeEach(() => {
  vi.restoreAllMocks();
  resetDemoCache();
  vi.spyOn(api, "me").mockRejectedValue(new ApiError(401, "Not signed in."));
});

describe("demo mode", () => {
  it("signs in as a demo person in one click", async () => {
    serveDemo(demo);
    const login = vi.spyOn(api, "login").mockRejectedValue(new ApiError(401, "Those credentials are not valid."));
    render(<AuthProvider><Login /></AuthProvider>);
    fireEvent.click(await screen.findByRole("button", { name: "Sign in as Riley Recruiter" }));
    await waitFor(() => expect(login.mock.calls[0]?.slice(0, 2)).toEqual(["recruiter@example.test", "development-password"]));
    expect(screen.getByText(/resets every night at 03:00 UTC/)).toBeTruthy();
  });

  it("shows nothing when the installation is not a demo", async () => {
    serveDemo({ enabled: false, password: null, personas: [], reset_hour_utc: null });
    const { container } = render(<DemoBanner />);
    await waitFor(() => expect(fetch).toHaveBeenCalled());
    expect(container.textContent).toBe("");
  });

  it("says so in a banner inside the workspace", async () => {
    serveDemo(demo);
    render(<DemoBanner />);
    expect(await screen.findByText(/Changes are switched off/)).toBeTruthy();
  });
});
