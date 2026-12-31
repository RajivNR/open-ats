import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { OfferSigningView, type LetterSource } from "../src/components/OfferLetters";
import { EsignSettings, esignApi } from "../src/components/EsignSettings";

const offer = {
  organization_name: "Dev Co", brand: null, candidate_name: "Ada Lovelace", job_title: "Engineer", body: "We are pleased…",
  status: "sent", document_sha256: "a".repeat(64), expires_at: "2099-11-20T17:00:00Z",
  terms: { base_salary: "2400000", currency: "INR", pay_interval: "year", bonus: null, equity: null, start_date: null },
  signed_at: null, signer_name: null, declined_at: null, decline_reasons: [], awaiting_countersignature: false,
  countersigned_at: null, countersigner_name: null, esign: true,
};

function source(overrides: Partial<LetterSource> = {}): LetterSource {
  return {
    load: vi.fn().mockResolvedValue(offer), sign: vi.fn(), decline: vi.fn(), document: vi.fn(),
    esign: vi.fn().mockResolvedValue({ url: "https://docuseal.com/s/abc123" }), ...overrides,
  };
}

beforeEach(() => vi.restoreAllMocks());

describe("signing an offer with DocuSeal", () => {
  it("sends the candidate to DocuSeal instead of asking them to type their name", async () => {
    const assign = vi.fn();
    Object.defineProperty(window, "location", { configurable: true, value: { ...window.location, assign } });
    const from = source();
    render(<OfferSigningView source={from} />);
    fireEvent.click(await screen.findByRole("button", { name: "Sign with DocuSeal" }));
    expect(screen.queryByLabelText("Your full name")).toBeNull();
    await waitFor(() => expect(assign).toHaveBeenCalledWith("https://docuseal.com/s/abc123"));
  });

  it("keeps the typed signature where DocuSeal is not on", async () => {
    render(<OfferSigningView source={source({ load: vi.fn().mockResolvedValue({ ...offer, esign: false }) })} />);
    expect(await screen.findByLabelText("Your full name")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Sign with DocuSeal" })).toBeNull();
  });
});

describe("e-signature settings", () => {
  it("saves the DocuSeal key once checked, and never shows it again", async () => {
    vi.spyOn(esignApi, "load").mockResolvedValue({ provider: null, base_url: "https://api.docuseal.com", status: "ok", last_error: null, updated_at: null });
    const save = vi.spyOn(esignApi, "save").mockResolvedValue({ provider: "docuseal", base_url: "https://api.docuseal.eu", status: "ok", last_error: null, updated_at: null });
    render(<EsignSettings />);
    fireEvent.change(await screen.findByLabelText("DocuSeal API address"), { target: { value: "https://api.docuseal.eu" } });
    fireEvent.change(screen.getByLabelText("API key"), { target: { value: "ds-key" } });
    fireEvent.click(screen.getByRole("button", { name: "Save DocuSeal" }));
    await waitFor(() => expect(save).toHaveBeenCalledWith("https://api.docuseal.eu", "ds-key"));
    expect(await screen.findByText("Saved. DocuSeal accepted the key.")).toBeTruthy();
    expect((screen.getByLabelText("API key") as HTMLInputElement).value).toBe("");
  });
});
