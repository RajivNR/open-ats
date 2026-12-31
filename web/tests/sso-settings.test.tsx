import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { SsoSettings, ssoApi, type Provider } from "../src/components/SsoSettings";

const provider = (over: Partial<Provider> = {}): Provider => ({
  id: "p1", name: "Company Entra", protocol: "oidc", is_active: false, issuer: "https://login.example.test/v2.0",
  client_id: "ats", secret_saved: true, client_secret_env: null, scopes: "openid email profile",
  entity_id: null, sso_url: null, certificate_saved: false, claim_email: "email", claim_name: "name",
  jit_provisioning: false, default_role: "interviewer", saml_metadata_url: null,
  domains: [{ id: "d1", domain: "acme.test", verified_at: null, record_name: "_ats-verification.acme.test", record_value: "ats-verification=abc" }],
  ...over,
});
const settings = (providers: Provider[]) => ({ providers, oidc_redirect_uri: "https://ats.example.test/api/auth/sso/callback", saml_acs_url: "https://ats.example.test/api/auth/sso/saml/callback" });

beforeEach(() => vi.restoreAllMocks());

describe("single sign-on settings", () => {
  it("shows the DNS record to add, and only lets a verified provider switch on", async () => {
    vi.spyOn(ssoApi, "load").mockResolvedValue(settings([provider()]));
    const verify = vi.spyOn(ssoApi, "verify").mockResolvedValue(settings([provider({ domains: [{ ...provider().domains[0]!, verified_at: "2026-09-19T10:00:00Z" }] })]));
    render(<SsoSettings />);
    const card = await screen.findByRole("article", { name: "Company Entra" });
    expect(within(card).getByText("_ats-verification.acme.test")).toBeTruthy();
    expect(within(card).getByText("ats-verification=abc")).toBeTruthy();
    expect((within(card).getByRole("button", { name: "Switch on" }) as HTMLButtonElement).disabled).toBe(true);

    fireEvent.click(within(card).getByRole("button", { name: "Check now" }));
    await waitFor(() => expect(verify).toHaveBeenCalledWith("d1"));
    expect(await screen.findByText("acme.test is verified.")).toBeTruthy();
    expect((within(screen.getByRole("article", { name: "Company Entra" })).getByRole("button", { name: "Switch on" }) as HTMLButtonElement).disabled).toBe(false);
  });

  it("never shows a saved secret, and keeps it when editing with the field left blank", async () => {
    vi.spyOn(ssoApi, "load").mockResolvedValue(settings([provider()]));
    const update = vi.spyOn(ssoApi, "update").mockResolvedValue(settings([provider()]));
    render(<SsoSettings />);
    fireEvent.click(await screen.findByRole("button", { name: "Edit" }));
    const form = screen.getByRole("form", { name: "Edit Company Entra" });
    const secret = within(form).getByLabelText("Secret") as HTMLInputElement;
    expect(secret.value).toBe("");
    expect(secret.placeholder).toContain("Saved");
    fireEvent.click(within(form).getByRole("button", { name: "Save provider" }));
    await waitFor(() => expect(update).toHaveBeenCalled());
    expect(update.mock.calls[0]![1]).toMatchObject({ client_secret: null, client_secret_env: null, issuer: "https://login.example.test/v2.0" });
  });

  it("recommends keeping a new secret in the environment, and never offers admin to new people", async () => {
    vi.spyOn(ssoApi, "load").mockResolvedValue(settings([]));
    const create = vi.spyOn(ssoApi, "create").mockResolvedValue(settings([provider()]));
    render(<SsoSettings />);
    fireEvent.click(await screen.findByRole("button", { name: "Add an identity provider" }));
    const form = screen.getByRole("form", { name: "New identity provider" });
    expect((within(form).getByRole("radio", { name: /environment variable/ }) as HTMLInputElement).checked).toBe(true);
    fireEvent.click(within(form).getByLabelText(/Create an account the first time/));
    const roles = [...(within(form).getByLabelText("Their role") as HTMLSelectElement).options].map((o) => o.value);
    expect(roles).not.toContain("admin");
    expect(roles).not.toContain("owner");

    fireEvent.change(within(form).getByLabelText("Name"), { target: { value: "Okta" } });
    fireEvent.change(within(form).getByLabelText("Issuer URL"), { target: { value: "https://acme.okta.test" } });
    fireEvent.change(within(form).getByLabelText("Client ID"), { target: { value: "abc" } });
    fireEvent.change(within(form).getByLabelText("Variable name"), { target: { value: "okta_secret" } });
    fireEvent.click(within(form).getByRole("button", { name: "Add provider" }));
    await waitFor(() => expect(create).toHaveBeenCalled());
    expect(create.mock.calls[0]![0]).toMatchObject({ name: "Okta", client_secret: null, client_secret_env: "OKTA_SECRET", jit_provisioning: true, default_role: "interviewer" });
  });
});
