import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "../src/api/client";
import type { Offer } from "../src/api/workflows";
import {
  OfferLetterPanel, OfferLetterTemplates, OfferSigningPage, OfferSigningView, lettersApi,
  type LetterState, type OfferToSign,
} from "../src/components/OfferLetters";
import { formatDate } from "../src/dates";

const sha = "a".repeat(64);
const toSign: OfferToSign = {
  organization_name: "Acme", candidate_name: "Ada Lovelace", job_title: "Platform Engineer",
  body: "Dear Ada,\n\nWe are delighted to offer you the role.", status: "sent", document_sha256: sha,
  expires_at: "2026-10-01T12:00:00Z",
  terms: { base_salary: "85000", currency: "GBP", pay_interval: "year", bonus: null, equity: null, start_date: "2026-10-01" },
  signed_at: null, signer_name: null, declined_at: null,
  awaiting_countersignature: false, countersigned_at: null, countersigner_name: null,
  decline_reasons: [
    { id: "comp", label: "Compensation", requires_note: false },
    { id: "other", label: "Other", requires_note: true },
  ],
};

describe("the candidate's signing page", () => {
  beforeEach(() => { window.location.hash = "#secret-token-from-the-email"; });
  afterEach(() => { window.location.hash = ""; });

  it("shows the letter and signs only once the candidate confirms", async () => {
    const view = vi.spyOn(lettersApi, "view").mockResolvedValue(toSign);
    const sign = vi.spyOn(lettersApi, "sign").mockResolvedValue({ status: "signed", message: "Signed. You can download your signed copy now." });
    render(<OfferSigningPage />);

    expect(await screen.findByRole("heading", { name: "Your offer for Platform Engineer" })).toBeTruthy();
    expect(view).toHaveBeenCalledWith("secret-token-from-the-email");
    expect(within(screen.getByRole("article", { name: "Offer letter" })).getByText("We are delighted to offer you the role.")).toBeTruthy();
    expect(screen.getByText("GBP 85,000 per year")).toBeTruthy();

    const form = screen.getByRole("form", { name: "Sign the offer letter" });
    expect((within(form).getByLabelText("Your full name") as HTMLInputElement).value).toBe("Ada Lovelace");
    const submit = within(form).getByRole("button", { name: "Sign and accept" }) as HTMLButtonElement;
    expect(submit.disabled).toBe(true);
    fireEvent.click(within(form).getByLabelText(/typing my name signs it electronically/));
    fireEvent.click(submit);
    await waitFor(() => expect(sign).toHaveBeenCalledWith("secret-token-from-the-email", "Ada Lovelace", sha));
    expect((await screen.findByRole("status")).textContent).toContain("Signed. You can download your signed copy now.");
    expect(screen.getByRole("button", { name: "Download your signed copy" })).toBeTruthy();
  });

  it("declines with a reason, asking for more only where the reason needs it", async () => {
    vi.spyOn(lettersApi, "view").mockResolvedValue(toSign);
    const decline = vi.spyOn(lettersApi, "decline").mockResolvedValue({ status: "declined", message: "Thank you for letting us know." });
    render(<OfferSigningPage />);

    fireEvent.click(await screen.findByRole("button", { name: "Decline the offer" }));
    const form = screen.getByRole("form", { name: "Decline the offer" });
    fireEvent.change(within(form).getByLabelText("Main reason"), { target: { value: "other" } });
    expect((within(form).getByLabelText("Anything you would like to add") as HTMLTextAreaElement).required).toBe(true);
    fireEvent.change(within(form).getByLabelText("Main reason"), { target: { value: "comp" } });
    fireEvent.change(within(form).getByLabelText("Anything you would like to add (optional)"), { target: { value: "Below my current pay" } });
    fireEvent.click(within(form).getByRole("button", { name: "Decline the offer" }));
    await waitFor(() => expect(decline).toHaveBeenCalledWith("secret-token-from-the-email", "comp", "Below my current pay"));
    expect((await screen.findByRole("status")).textContent).toContain("Thank you for letting us know.");
  });

  it("explains a letter that is no longer available, and one already signed", async () => {
    vi.spyOn(lettersApi, "view").mockRejectedValueOnce(new ApiError(404, "This offer letter is no longer available."));
    const first = render(<OfferSigningPage />);
    expect(await screen.findByText("This offer letter is no longer available.")).toBeTruthy();
    first.unmount();

    vi.spyOn(lettersApi, "view").mockResolvedValue({ ...toSign, status: "signed", signer_name: "Ada Lovelace", signed_at: "2026-09-14T10:00:00Z" });
    render(<OfferSigningPage />);
    expect((await screen.findByRole("status")).textContent).toMatch(/You signed this letter as Ada Lovelace/);
    expect(screen.queryByRole("form", { name: "Sign the offer letter" })).toBeNull();
  });
});

const offer = { id: "offer", application_id: "app", status: "approved" } as Offer;
const template = { id: "t1", name: "Standard", body: "Dear {{candidate_first_name}}", is_active: true, requires_countersignature: false, updated_at: "2026-09-14T00:00:00Z" };
const draft: LetterState = {
  letter: {
    id: "l1", offer_id: "offer", template_id: "t1", body: "Dear Ada,\n\nWelcome.", status: "draft", created_at: "2026-09-14T09:00:00Z",
    sent_at: null, sent_to: null, expires_at: null, viewed_at: null, signed_at: null, signer_name: null, signer_ip: null,
    document_sha256: null, declined_at: null, decline_reason: null, decline_note: null, voided_at: null, void_reason: null,
    requires_countersignature: false, awaiting_countersignature: false, countersigned_at: null,
    countersigner_name: null, countersigned_by_name: null, signed_document_sha256: null, reminded_at: null,
  },
  voided: [],
};

describe("the hiring team's offer letter", () => {
  beforeEach(() => {
    vi.spyOn(lettersApi, "templates").mockResolvedValue({ templates: [template], placeholders: [], standard_body: "Dear {{candidate_first_name}}," });
  });

  it("prepares a letter from a template, saves the wording and sends it", async () => {
    vi.spyOn(lettersApi, "letter").mockResolvedValue({ letter: null, voided: [] });
    const prepare = vi.spyOn(lettersApi, "prepare").mockResolvedValue(draft);
    const edit = vi.spyOn(lettersApi, "edit").mockImplementation(async (_a, _o, body) => ({ ...draft, letter: { ...draft.letter!, body } }));
    const sentState: LetterState = { ...draft, letter: { ...draft.letter!, status: "sent", sent_at: "2026-09-14T10:00:00Z", sent_to: "ada@example.test", document_sha256: sha, expires_at: "2026-10-14T10:00:00Z" } };
    const send = vi.spyOn(lettersApi, "send").mockResolvedValue({ state: sentState, signing_url: "https://ats.example/offer/sign#tok", emailed_to: "ada@example.test" });
    const onChanged = vi.fn();
    render(<OfferLetterPanel applicationId="app" offer={offer} canAct onChanged={onChanged} />);

    fireEvent.click(await screen.findByRole("button", { name: "Prepare letter" }));
    await waitFor(() => expect(prepare).toHaveBeenCalledWith("app", "offer", "t1"));
    const wording = await screen.findByLabelText("Wording");
    fireEvent.change(wording, { target: { value: "Dear Ada,\n\nWelcome aboard." } });
    // Nothing unsaved is sent.
    expect((screen.getByRole("button", { name: "Send for signature" }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "Save wording" }));
    await waitFor(() => expect(edit).toHaveBeenCalledWith("app", "offer", "Dear Ada,\n\nWelcome aboard."));
    expect(screen.getByRole("link", { name: "Preview PDF" }).getAttribute("href")).toBe("/api/applications/app/offers/offer/letter/pdf");

    fireEvent.click(screen.getByRole("button", { name: "Send for signature" }));
    await waitFor(() => expect(send).toHaveBeenCalledWith("app", "offer"));
    const notice = await screen.findByRole("status");
    expect(notice.textContent).toContain("Sent to ada@example.test.");
    expect(within(notice).getByText("https://ats.example/offer/sign#tok")).toBeTruthy();
    expect(onChanged).toHaveBeenCalled();
    expect(screen.getByText(/Offer letter · Waiting for signature/)).toBeTruthy();
    expect(screen.getByText(sha)).toBeTruthy();
  });

  it("says when and why each earlier letter was voided", async () => {
    vi.spyOn(lettersApi, "letter").mockResolvedValue({ ...draft, voided: [
      { ...draft.letter!, id: "old1", status: "void", sent_at: "2026-09-10T10:00:00Z", sent_to: "ada@example.test",
        voided_at: "2026-09-12T10:00:00Z", void_reason: "Start date changed" },
      { ...draft.letter!, id: "old2", status: "void", voided_at: "2026-09-13T10:00:00Z", void_reason: null },
    ] });
    render(<OfferLetterPanel applicationId="app" offer={offer} canAct onChanged={vi.fn()} />);
    const history = (await screen.findByText("2 earlier letters were voided")).closest("details")!;
    const items = within(history).getAllByRole("listitem").map(item => item.textContent);
    expect(items[0]).toBe(`Voided ${formatDate("2026-09-12T10:00:00Z")}, after it was sent to ada@example.test: Start date changed`);
    expect(items[1]).toBe(`Voided ${formatDate("2026-09-13T10:00:00Z")}, before it was sent.`);
  });

  it("waits for approval before offering to send", async () => {
    vi.spyOn(lettersApi, "letter").mockResolvedValue(draft);
    render(<OfferLetterPanel applicationId="app" offer={{ ...offer, status: "pending_approval" }} canAct onChanged={vi.fn()} />);
    expect(await screen.findByText("The letter can be sent once the offer is approved.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Send for signature" })).toBeNull();
  });

  it("shows a signature to people who cannot act, with the signed copy", async () => {
    vi.spyOn(lettersApi, "letter").mockResolvedValue({
      ...draft,
      letter: { ...draft.letter!, status: "signed", sent_at: "2026-09-14T10:00:00Z", signed_at: "2026-09-15T10:00:00Z", signer_name: "Ada Lovelace", signer_ip: "203.0.113.9", document_sha256: sha },
    });
    render(<OfferLetterPanel applicationId="app" offer={{ ...offer, status: "accepted" }} canAct={false} onChanged={vi.fn()} />);
    expect(await screen.findByText(/by Ada Lovelace from 203\.0\.113\.9/)).toBeTruthy();
    expect(screen.getByRole("link", { name: "Signed copy" }).getAttribute("href")).toBe("/api/applications/app/offers/offer/letter/pdf?signed=true");
    expect(screen.queryByRole("button", { name: /Void/ })).toBeNull();
  });
});

describe("offer letter templates", () => {
  it("starts a new template from the standard letter", async () => {
    vi.spyOn(lettersApi, "templates").mockResolvedValue({
      templates: [], standard_body: "Dear {{candidate_first_name}},", reminder_days: null,
      placeholders: [{ name: "candidate_first_name", description: "The candidate's first name" }],
    });
    const create = vi.spyOn(lettersApi, "createTemplate").mockResolvedValue(template);
    render(<OfferLetterTemplates />);

    fireEvent.click(await screen.findByRole("button", { name: "New template" }));
    const form = screen.getByRole("form", { name: "New template" });
    expect((within(form).getByLabelText("Letter") as HTMLTextAreaElement).value).toBe("Dear {{candidate_first_name}},");
    expect(within(form).getByText("{{candidate_first_name}}")).toBeTruthy();
    fireEvent.change(within(form).getByLabelText("Name"), { target: { value: "Standard" } });
    fireEvent.click(within(form).getByRole("button", { name: "Save template" }));
    await waitFor(() => expect(create).toHaveBeenCalledWith({ name: "Standard", body: "Dear {{candidate_first_name}},", is_active: true, requires_countersignature: false }));
    expect(await screen.findByText("Standard")).toBeTruthy();
  });
});

describe("signing a letter back", () => {
  const signed: LetterState = {
    letter: {
      ...draft.letter!, status: "signed", sent_at: "2026-09-14T10:00:00Z",
      signed_at: "2026-09-15T10:00:00Z", signer_name: "Ada Lovelace", document_sha256: sha,
      requires_countersignature: true, awaiting_countersignature: true,
      signed_document_sha256: "b".repeat(64),
    },
    voided: [],
  };

  it("asks whoever manages the job to sign back, and says the offer waits on it", async () => {
    vi.spyOn(lettersApi, "letter").mockResolvedValue(signed);
    const countersign = vi.spyOn(lettersApi, "countersign").mockResolvedValue({
      ...signed,
      letter: {
        ...signed.letter!, awaiting_countersignature: false,
        countersigned_at: "2026-09-16T09:00:00Z", countersigner_name: "Rae Recruiter",
        countersigned_by_name: "Rae Recruiter",
      },
    });
    const changed = vi.fn();
    render(<OfferLetterPanel applicationId="app" offer={{ ...offer, status: "extended" }} canAct onChanged={changed} />);

    expect(await screen.findByText(/Offer letter · Signed, waiting for us/)).toBeTruthy();
    const form = screen.getByRole("form", { name: "Counter-sign the offer letter" });
    expect(within(form).getByText(/Ada Lovelace has signed/)).toBeTruthy();
    const button = within(form).getByRole("button", { name: "Counter-sign and accept" }) as HTMLButtonElement;
    expect(button.disabled).toBe(true);

    fireEvent.change(within(form).getByLabelText("Your full name"), { target: { value: "Rae Recruiter" } });
    fireEvent.click(within(form).getByRole("checkbox"));
    fireEvent.click(button);
    // The hash of the copy being signed goes back with it.
    await waitFor(() => expect(countersign).toHaveBeenCalledWith("app", "offer", "Rae Recruiter", "b".repeat(64)));
    expect(changed).toHaveBeenCalled();
    expect(await screen.findByText(/by Rae Recruiter/)).toBeTruthy();
    expect(screen.getByRole("link", { name: "Executed copy" })).toBeTruthy();
  });

  it("tells someone who cannot act who they are waiting for", async () => {
    vi.spyOn(lettersApi, "letter").mockResolvedValue(signed);
    render(<OfferLetterPanel applicationId="app" offer={{ ...offer, status: "extended" }} canAct={false} onChanged={vi.fn()} />);
    expect(await screen.findByText(/Someone who manages this job signs it back/)).toBeTruthy();
    expect(screen.queryByRole("form", { name: "Counter-sign the offer letter" })).toBeNull();
  });

  it("tells the candidate their signature is not the end of it", async () => {
    const source = {
      load: vi.fn().mockResolvedValue({ ...toSign, status: "signed", signed_at: "2026-09-15T10:00:00Z", signer_name: "Ada Lovelace", awaiting_countersignature: true }),
      sign: vi.fn(), decline: vi.fn(), document: vi.fn(),
    };
    render(<OfferSigningView source={source} />);
    expect(await screen.findByText(/Acme signs it back to complete it/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Download your signed copy" })).toBeTruthy();
  });

  it("shows the candidate both signatures once it is complete", async () => {
    const source = {
      load: vi.fn().mockResolvedValue({
        ...toSign, status: "signed", signed_at: "2026-09-15T10:00:00Z", signer_name: "Ada Lovelace",
        awaiting_countersignature: false, countersigned_at: "2026-09-16T09:00:00Z", countersigner_name: "Rae Recruiter",
      }),
      sign: vi.fn(), decline: vi.fn(), document: vi.fn(),
    };
    render(<OfferSigningView source={source} />);
    expect(await screen.findByText(/Acme signed it back on/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Download your completed copy" })).toBeTruthy();
  });
});

describe("reminding a candidate", () => {
  it("saves how long before the deadline to write", async () => {
    vi.spyOn(lettersApi, "templates").mockResolvedValue({
      templates: [template], standard_body: "Dear {{candidate_first_name}},", reminder_days: null,
      placeholders: [],
    });
    const reminders = vi.spyOn(lettersApi, "reminders").mockResolvedValue({ reminder_days: 3 });
    render(<OfferLetterTemplates />);

    const choice = await screen.findByLabelText("Remind the candidate once, before the letter expires");
    expect((choice as HTMLSelectElement).value).toBe("");
    fireEvent.change(choice, { target: { value: "3" } });
    await waitFor(() => expect(reminders).toHaveBeenCalledWith(3));
    expect((choice as HTMLSelectElement).value).toBe("3");

    fireEvent.change(choice, { target: { value: "" } });
    await waitFor(() => expect(reminders).toHaveBeenCalledWith(null));
  });
});
