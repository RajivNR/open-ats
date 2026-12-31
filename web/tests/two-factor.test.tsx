import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { api, ApiError, type Identity } from "../src/api/client";
import { AuthProvider } from "../src/auth";
import { Login } from "../src/pages/Login";
import {
  OrganizationTwoFactor, ResetMemberTwoFactor, TwoFactorSettings, twoFactorApi,
  type TwoFactorStatus,
} from "../src/components/TwoFactorSettings";

const identity = {
  user_id: "u1", email: "dev@example.test", full_name: "Dev", org_id: "o1", role: "admin",
  can_view_eeo: false, expires_at: "2026-10-14T00:00:00Z",
} as Identity;

const off: TwoFactorStatus = {
  available: true, unavailable_reason: null, has_password: true, enabled: false, enabled_at: null, recovery_codes_remaining: 0,
};
const on: TwoFactorStatus = { ...off, enabled: true, enabled_at: "2026-09-14T10:00:00Z", recovery_codes_remaining: 10 };
const codes = Array.from({ length: 10 }, (_, i) => `abcde-fgh${String(i).padStart(2, "0")}`);

async function reachCodeStep() {
  vi.spyOn(api, "login").mockRejectedValue(new ApiError(401, "Enter the code from your authenticator app.", "two_factor_required"));
  render(<AuthProvider><Login /></AuthProvider>);
  fireEvent.change(screen.getByLabelText("Work email"), { target: { value: "dev@example.test" } });
  fireEvent.click(screen.getByRole("button", { name: "Continue" }));
  fireEvent.change(await screen.findByLabelText("Password"), { target: { value: "development-password" } });
  fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
  return screen.findByLabelText("Authentication code");
}

describe("signing in with two-factor", () => {
  beforeEach(() => {
    vi.spyOn(api, "me").mockRejectedValue(new ApiError(401, "Not signed in."));
    vi.spyOn(api, "discoverSso").mockResolvedValue({ single_sign_on: false });
  });

  it("asks for a code after the password and signs in with it", async () => {
    const finish = vi.spyOn(api, "completeTwoFactorLogin").mockResolvedValue(identity);
    const input = await reachCodeStep();
    expect(screen.getByRole("heading", { name: "Two-factor sign-in" })).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(input.getAttribute("autocomplete")).toBe("one-time-code");

    fireEvent.change(input, { target: { value: "123456" } });
    fireEvent.click(screen.getByRole("button", { name: "Verify" }));
    await waitFor(() => expect(finish).toHaveBeenCalledWith("123456"));
  });

  it("offers a recovery code, and shows why a code was refused", async () => {
    vi.spyOn(api, "completeTwoFactorLogin").mockRejectedValue(new ApiError(401, "That code is not valid."));
    await reachCodeStep();
    fireEvent.click(screen.getByRole("button", { name: "Lost your device? Use a recovery code" }));
    const input = screen.getByLabelText("Recovery code");
    fireEvent.change(input, { target: { value: "abcde-fghjk" } });
    fireEvent.click(screen.getByRole("button", { name: "Verify" }));
    expect((await screen.findByRole("alert")).textContent).toBe("That code is not valid.");
    expect(screen.getByLabelText("Recovery code")).toBeTruthy();
  });

  it("returns to the password when the pending sign-in expired", async () => {
    vi.spyOn(api, "completeTwoFactorLogin").mockRejectedValue(
      new ApiError(401, "That sign-in expired. Enter your password again.", "two_factor_expired"),
    );
    const input = await reachCodeStep();
    fireEvent.change(input, { target: { value: "123456" } });
    fireEvent.click(screen.getByRole("button", { name: "Verify" }));
    expect((await screen.findByRole("alert")).textContent).toBe("That sign-in expired. Enter your password again.");
    expect((screen.getByLabelText("Password") as HTMLInputElement).value).toBe("");
  });
});

describe("two-factor settings", () => {
  it("sets up with the password, a first code, and saved recovery codes", async () => {
    const status = vi.spyOn(twoFactorApi, "status").mockResolvedValueOnce(off).mockResolvedValue(on);
    const start = vi.spyOn(twoFactorApi, "start").mockResolvedValue({
      secret: "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP", otpauth_uri: "otpauth://totp/openATS:dev", qr_code: "data:image/svg+xml,qr",
    });
    const confirm = vi.spyOn(twoFactorApi, "confirm").mockResolvedValue({ recovery_codes: codes });
    render(<TwoFactorSettings />);

    fireEvent.click(await screen.findByRole("button", { name: "Set up two-factor sign-in" }));
    fireEvent.change(screen.getByLabelText("Confirm your password"), { target: { value: "development-password" } });
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    await waitFor(() => expect(start).toHaveBeenCalledWith("development-password"));

    const qr = await screen.findByRole("img", { name: "QR code to add openATS to your authenticator app" });
    expect(qr.getAttribute("src")).toBe("data:image/svg+xml,qr");
    expect(screen.getByText("JBSW Y3DP EHPK 3PXP JBSW Y3DP EHPK 3PXP")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Code from the app"), { target: { value: "654321" } });
    fireEvent.click(screen.getByRole("button", { name: "Turn on" }));
    await waitFor(() => expect(confirm).toHaveBeenCalledWith("654321"));

    const list = await screen.findByRole("list", { name: "Recovery codes" });
    expect(within(list).getAllByRole("listitem")).toHaveLength(10);
    const done = screen.getByRole("button", { name: "Done" }) as HTMLButtonElement;
    expect(done.disabled).toBe(true);
    fireEvent.click(screen.getByLabelText("I have saved these codes somewhere safe"));
    fireEvent.click(done);
    expect(await screen.findByText(/10 of 10 recovery codes left/)).toBeTruthy();
    expect(status).toHaveBeenCalledTimes(2);
  });

  it("turns off only with the password and a code", async () => {
    vi.spyOn(twoFactorApi, "status").mockResolvedValueOnce({ ...on, recovery_codes_remaining: 2 }).mockResolvedValue(off);
    const disable = vi.spyOn(twoFactorApi, "disable").mockResolvedValue(undefined);
    render(<TwoFactorSettings />);

    expect((await screen.findByText(/2 of 10 recovery codes left/)).textContent).toContain("Replace them before you run out.");
    fireEvent.click(screen.getByRole("button", { name: "Turn off" }));
    const submit = screen.getByRole("button", { name: "Turn off two-factor sign-in" }) as HTMLButtonElement;
    expect(submit.disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "development-password" } });
    fireEvent.change(screen.getByLabelText("Code from your app, or a recovery code"), { target: { value: "111111" } });
    fireEvent.click(submit);
    await waitFor(() => expect(disable).toHaveBeenCalledWith("development-password", "111111"));
    expect((await screen.findByRole("status")).textContent).toMatch(/Two-factor sign-in is off/);
    expect(await screen.findByRole("button", { name: "Set up two-factor sign-in" })).toBeTruthy();
  });

  it("points people who use single sign-on to their identity provider", async () => {
    vi.spyOn(twoFactorApi, "status").mockResolvedValue({ ...off, has_password: false });
    render(<TwoFactorSettings />);
    expect(await screen.findByText(/your identity provider is where two-factor sign-in is set up/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Set up two-factor sign-in" })).toBeNull();
  });

  it("explains when the server is not configured", async () => {
    vi.spyOn(twoFactorApi, "status").mockResolvedValue({ ...off, available: false, unavailable_reason: "TWO_FACTOR_SECRET_KEYS is not set." });
    render(<TwoFactorSettings />);
    expect(await screen.findByText(/not set up on this server yet/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Set up two-factor sign-in" })).toBeNull();
  });

  it("lets an administrator reset a member after confirming", async () => {
    const reset = vi.spyOn(twoFactorApi, "resetMember").mockResolvedValue({ status: "reset" });
    const onReset = vi.fn();
    render(<ResetMemberTwoFactor userId="m1" name="Grace" onReset={onReset} />);
    fireEvent.click(screen.getByRole("button", { name: "Reset two-factor sign-in" }));
    expect(screen.getByText(/Grace will be signed out everywhere/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Confirm reset" }));
    await waitFor(() => expect(reset).toHaveBeenCalledWith("m1"));
    expect(onReset).toHaveBeenCalled();
  });
});

describe("an organization that requires two-factor sign-in", () => {
  beforeEach(() => {
    vi.spyOn(api, "me").mockRejectedValue(new ApiError(401, "Not signed in."));
    vi.spyOn(api, "discoverSso").mockResolvedValue({ single_sign_on: false });
  });

  async function reachSetupStep() {
    vi.spyOn(api, "login").mockRejectedValue(
      new ApiError(401, "Test requires two-factor sign-in. Set it up to finish signing in.", "two_factor_setup_required"));
    vi.spyOn(api, "startRequiredTwoFactor").mockResolvedValue({
      secret: "ABCDEFGHIJKLMNOP", otpauth_uri: "otpauth://totp/openATS", qr_code: "data:image/png;base64,AAA",
    });
    render(<AuthProvider><Login /></AuthProvider>);
    fireEvent.change(screen.getByLabelText("Work email"), { target: { value: "dev@example.test" } });
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    fireEvent.change(await screen.findByLabelText("Password"), { target: { value: "development-password" } });
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
    return screen.findByLabelText("Code from the app");
  }

  it("sets one up during the sign-in, then shows the recovery codes", async () => {
    const enrol = vi.spyOn(api, "enrolTwoFactor").mockResolvedValue({ ...identity, recovery_codes: codes });
    const input = await reachSetupStep();
    expect(screen.getByText(/Your organization requires two-factor sign-in/)).toBeTruthy();
    expect(screen.getByAltText(/QR code/).getAttribute("src")).toBe("data:image/png;base64,AAA");
    expect(screen.getByText("ABCD EFGH IJKL MNOP")).toBeTruthy();

    fireEvent.change(input, { target: { value: "123456" } });
    fireEvent.click(screen.getByRole("button", { name: "Turn on and sign in" }));
    await waitFor(() => expect(enrol).toHaveBeenCalledWith("123456"));
    expect(await screen.findByText(codes[0]!)).toBeTruthy();
    // The workspace waits until the codes have been saved.
    const open = screen.getByRole("button", { name: "Continue to openATS" }) as HTMLButtonElement;
    expect(open.disabled).toBe(true);
    fireEvent.click(screen.getByLabelText("I have saved these codes somewhere safe"));
    expect(open.disabled).toBe(false);
    vi.mocked(api.me).mockRejectedValueOnce(new ApiError(503, "Session check unavailable"));
    fireEvent.click(open);
    await waitFor(() => expect(open.disabled).toBe(false));
    expect(screen.getByText(codes[0]!)).toBeTruthy();
  });

  it("says why a code was refused, and goes back when the sign-in expired", async () => {
    vi.spyOn(api, "enrolTwoFactor").mockRejectedValue(new ApiError(401, "That code does not match."));
    const input = await reachSetupStep();
    fireEvent.change(input, { target: { value: "000000" } });
    fireEvent.click(screen.getByRole("button", { name: "Turn on and sign in" }));
    expect((await screen.findByRole("alert")).textContent).toBe("That code does not match.");

    vi.spyOn(api, "enrolTwoFactor").mockRejectedValue(
      new ApiError(401, "That sign-in expired. Enter your password again.", "two_factor_expired"));
    fireEvent.click(screen.getByRole("button", { name: "Turn on and sign in" }));
    expect(await screen.findByLabelText("Password")).toBeTruthy();
    expect((await screen.findByRole("alert")).textContent).toContain("expired");
  });
});

describe("requiring two-factor sign-in for everyone", () => {
  const adoption = { members: 5, password_members: 4, with_two_factor: 1, without_two_factor: 3, required: false };

  it("shows who is covered and confirms before requiring it", async () => {
    vi.spyOn(twoFactorApi, "organization").mockResolvedValue(adoption);
    const set = vi.spyOn(twoFactorApi, "requireTwoFactor").mockResolvedValue({ ...adoption, required: true });
    render(<OrganizationTwoFactor />);

    const card = await screen.findByRole("region", { name: "Two-factor sign-in for everyone" });
    // The sentence is built from several expressions, so it is read as a whole.
    expect(card.textContent).toContain("1 of 4 people who sign in with a password has two-factor sign-in on");
    expect(card.textContent).toContain("1 sign in through single sign-on");
    fireEvent.click(within(card).getByRole("button", { name: "Require two-factor sign-in" }));
    expect(card.textContent).toContain("3 people will be asked to set it up the next time they sign in");
    fireEvent.click(screen.getByRole("button", { name: "Require it" }));
    await waitFor(() => expect(set).toHaveBeenCalledWith(true));
    expect((await screen.findByRole("status")).textContent).toContain("now required");
    expect(screen.getByRole("button", { name: "Stop requiring it" })).toBeTruthy();
  });

  it("explains a refusal from someone who has not set it up themselves", async () => {
    vi.spyOn(twoFactorApi, "organization").mockResolvedValue(adoption);
    vi.spyOn(twoFactorApi, "requireTwoFactor").mockRejectedValue(
      new ApiError(409, "Turn on your own two-factor sign-in before requiring it of everyone else."));
    render(<OrganizationTwoFactor />);

    fireEvent.click(await screen.findByRole("button", { name: "Require two-factor sign-in" }));
    fireEvent.click(screen.getByRole("button", { name: "Require it" }));
    expect((await screen.findByRole("alert")).textContent).toContain("your own two-factor sign-in");
  });

  it("stays out of the way of people who cannot change it", async () => {
    vi.spyOn(twoFactorApi, "organization").mockRejectedValue(new ApiError(403, "Only owners and administrators can see this."));
    const { container } = render(<OrganizationTwoFactor />);
    await waitFor(() => expect(container.innerHTML).toBe(""));
  });
});
