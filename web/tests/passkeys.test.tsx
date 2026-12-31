import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { PasskeySettings } from "../src/components/PasskeySettings";
import { creationOptions, credentialJson, passkeyApi, passkeyProblem, requestOptions } from "../src/passkeys";

const bytes = (...values: number[]) => new Uint8Array(values).buffer;
const text = (buffer: ArrayBuffer) => Array.from(new Uint8Array(buffer));
const row = { id: "p1", name: "MacBook", backed_up: true, created_at: "2026-11-01T10:00:00Z", last_used_at: null };

function supportPasskeys() {
  Object.defineProperty(window, "PublicKeyCredential", { configurable: true, value: function PublicKeyCredential() {} });
  Object.defineProperty(navigator, "credentials", { configurable: true, value: { create: vi.fn(), get: vi.fn() } });
}

beforeEach(() => { vi.restoreAllMocks(); supportPasskeys(); });
afterEach(() => { delete (window as { PublicKeyCredential?: unknown }).PublicKeyCredential; });

describe("passkey data in the browser", () => {
  it("turns the server's base64url into the bytes WebAuthn wants", () => {
    const options = creationOptions({
      challenge: "AQID", rp: { id: "ats.example", name: "openATS" },
      user: { id: "BAU", name: "ada@example.test", displayName: "Ada" },
      excludeCredentials: [{ id: "_-8", type: "public-key", transports: ["internal"] }],
      pubKeyCredParams: [{ type: "public-key", alg: -7 }],
    });
    expect(text(options.challenge as ArrayBuffer)).toEqual([1, 2, 3]);
    expect(text(options.user.id as ArrayBuffer)).toEqual([4, 5]);
    expect(text(options.excludeCredentials![0].id as ArrayBuffer)).toEqual([255, 239]);
    expect(options.rp.id).toBe("ats.example");
    expect(text(requestOptions({ challenge: "AQID", rpId: "ats.example" }).challenge as ArrayBuffer)).toEqual([1, 2, 3]);
  });

  it("turns the device's answer back into base64url, without padding", () => {
    const assertion = {
      id: "cred", rawId: bytes(255, 239), type: "public-key", authenticatorAttachment: "platform",
      getClientExtensionResults: () => ({}),
      response: { clientDataJSON: bytes(1), authenticatorData: bytes(2, 3), signature: bytes(4), userHandle: null },
    } as unknown as PublicKeyCredential;
    expect(credentialJson(assertion)).toEqual({
      id: "cred", rawId: "_-8", type: "public-key", authenticatorAttachment: "platform", clientExtensionResults: {},
      response: { clientDataJSON: "AQ", authenticatorData: "AgM", signature: "BA", userHandle: null },
    });
  });

  it("says what the browser's refusals mean", () => {
    expect(passkeyProblem(new DOMException("x", "NotAllowedError"))).toMatch(/cancelled or timed out/);
    expect(passkeyProblem(new Error("x"))).toBeNull();
  });
});

describe("your passkeys", () => {
  it("adds one with the password and the device, then removes it after asking", async () => {
    vi.spyOn(passkeyApi, "list").mockResolvedValue([]);
    const add = vi.spyOn(passkeyApi, "add").mockResolvedValue(row);
    const remove = vi.spyOn(passkeyApi, "remove").mockResolvedValue(undefined);
    render(<PasskeySettings />);
    expect(await screen.findByText("No passkeys yet.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Add a passkey" }));
    fireEvent.change(screen.getByLabelText("Name it"), { target: { value: "MacBook" } });
    fireEvent.change(screen.getByLabelText("Your password"), { target: { value: "secret" } });
    fireEvent.click(screen.getByRole("button", { name: "Add passkey" }));
    await waitFor(() => expect(add).toHaveBeenCalledWith("secret", "MacBook"));
    expect(await screen.findByText(/Passkey "MacBook" added/)).toBeTruthy();
    expect(screen.getByText(/Synced · added/)).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Remove…" }));
    expect(remove).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Remove MacBook" }));
    await waitFor(() => expect(remove).toHaveBeenCalledWith("p1"));
    expect(await screen.findByText(/Also delete it from the device/)).toBeTruthy();
  });

  it("explains a cancelled device prompt in words", async () => {
    vi.spyOn(passkeyApi, "list").mockResolvedValue([]);
    vi.spyOn(passkeyApi, "add").mockRejectedValue(new DOMException("timed out", "NotAllowedError"));
    render(<PasskeySettings />);
    fireEvent.click(await screen.findByRole("button", { name: "Add a passkey" }));
    fireEvent.change(screen.getByLabelText("Your password"), { target: { value: "secret" } });
    fireEvent.click(screen.getByRole("button", { name: "Add passkey" }));
    expect(await screen.findByText(/cancelled or timed out/)).toBeTruthy();
  });

  it("says when the browser cannot use passkeys", async () => {
    delete (window as { PublicKeyCredential?: unknown }).PublicKeyCredential;
    vi.spyOn(passkeyApi, "list").mockResolvedValue([]);
    render(<PasskeySettings />);
    expect(await screen.findByText(/This browser cannot use passkeys/)).toBeTruthy();
    expect((screen.getByRole("button", { name: "Add a passkey" }) as HTMLButtonElement).disabled).toBe(true);
  });
});
