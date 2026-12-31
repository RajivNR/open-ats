import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { privacy, type ConsentOverview, type DataRequestDetail, type RetentionOverview } from "../src/api/privacy";
import { ConsentPanel } from "../src/components/ConsentPanel";
import { PrivacyPage, RequestPanel } from "../src/pages/Privacy";

const request: DataRequestDetail = {
  id: "request", subject_email: "ada@example.test", kind: "erasure", status: "in_progress",
  received_at: "2026-09-01T09:00:00Z", due_at: "2026-10-01T09:00:00Z", completed_at: null,
  days_remaining: 18, is_overdue: false, candidate_id: null, candidate_name: null, candidate_redacted: false,
  handled_by_name: null, refusal_reason: null, method: null, notes: null,
  matches: [{ candidate_id: "candidate", name: "Ada Lovelace", emails: ["ada@example.test"], applications: 1, redacted: false }],
};

describe("data requests", () => {
  beforeEach(() => vi.restoreAllMocks());

  it("links a verified match, then erases only after the email is typed", async () => {
    vi.spyOn(privacy, "request").mockResolvedValue(request);
    const update = vi.spyOn(privacy, "updateRequest").mockResolvedValue({ ...request, candidate_id: "candidate", candidate_name: "Ada Lovelace" });
    const erase = vi.spyOn(privacy, "erase").mockResolvedValue({ ...request, status: "completed", candidate_id: "candidate", candidate_redacted: true });
    const changed = vi.fn();
    render(<MemoryRouter><RequestPanel id="request" onChanged={changed} onClose={vi.fn()} /></MemoryRouter>);

    fireEvent.click(await screen.findByRole("button", { name: "Link Ada Lovelace" }));
    await waitFor(() => expect(update).toHaveBeenCalledWith("request", { candidate_id: "candidate" }));

    const button = await screen.findByRole("button", { name: "Erase and complete request" });
    expect((button as HTMLButtonElement).disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("Type ada@example.test to confirm"), { target: { value: "ADA@example.test" } });
    expect((button as HTMLButtonElement).disabled).toBe(false);
    fireEvent.click(button);
    await waitFor(() => expect(erase).toHaveBeenCalledWith("request", "ADA@example.test"));
    expect(changed).toHaveBeenCalledTimes(2);
    expect(await screen.findByText(/Linked to a record whose personal data has been erased/)).toBeTruthy();
  });

  it("offers an export only for access requests with a linked record", async () => {
    vi.spyOn(privacy, "request").mockResolvedValue({ ...request, kind: "access", candidate_id: "candidate", candidate_name: "Ada Lovelace" });
    render(<MemoryRouter><RequestPanel id="request" onChanged={vi.fn()} onClose={vi.fn()} /></MemoryRouter>);
    const link = await screen.findByRole("link", { name: "Download their data (JSON)" });
    expect(link.getAttribute("href")).toBe("/api/privacy/requests/request/export");
    expect(screen.queryByRole("button", { name: "Erase and complete request" })).toBeNull();
  });
});

describe("retention", () => {
  it("erases the due list only with the typed phrase and the count that was shown", async () => {
    const overview: RetentionOverview = { auto_erase: false, due_total: 2,
      policies: [{ id: "p", subject: "rejected", retain_days: 365, basis: "Claims", is_active: true }],
      due: [{ candidate_id: "a", candidate_name: "Ada", subjects: ["rejected"], erase_after: "2026-01-01T00:00:00Z" },
        { candidate_id: "b", candidate_name: null, subjects: ["prospect"], erase_after: "2026-02-01T00:00:00Z" }] };
    vi.spyOn(privacy, "retention").mockResolvedValue(overview);
    const eraseDue = vi.spyOn(privacy, "eraseDue").mockResolvedValue({ erased: 2 });
    render(<MemoryRouter initialEntries={["/privacy?tab=retention"]}><PrivacyPage /></MemoryRouter>);
    const button = await screen.findByRole("button", { name: "Erase 2 due records" });
    expect((button as HTMLButtonElement).disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("Type “erase 2” to confirm"), { target: { value: "erase 2" } });
    fireEvent.click(button);
    await waitFor(() => expect(eraseDue).toHaveBeenCalledWith(2));
    expect(await screen.findByText("2 records anonymized.")).toBeTruthy();
  });
});

describe("consent", () => {
  it("records a withdrawal with how the person said so", async () => {
    const state: ConsentOverview = { candidate_id: "candidate", redacted: false, history: [],
      current: [
        { purpose: "application_processing", granted: true, occurred_at: "2026-09-01T00:00:00Z", captured_via: "careers" },
        { purpose: "talent_pool", granted: false, occurred_at: null, captured_via: null },
      ] };
    vi.spyOn(privacy, "consent").mockResolvedValue(state);
    const record = vi.spyOn(privacy, "recordConsent").mockResolvedValue({ ...state, current: [{ ...state.current[0]!, granted: false }, state.current[1]!] });
    render(<ConsentPanel candidateId="candidate" canEdit />);
    fireEvent.change(await screen.findByLabelText("Purpose *"), { target: { value: "application_processing" } });
    fireEvent.change(screen.getByLabelText("How they told you *"), { target: { value: "Email of 12 September" } });
    fireEvent.click(screen.getByRole("button", { name: "Record withdrawal" }));
    await waitFor(() => expect(record).toHaveBeenCalledWith("candidate",
      { purpose: "application_processing", granted: false, note: "Email of 12 September" }));
    expect(await screen.findAllByText("Withdrawn")).toHaveLength(1);
  });

  it("hides the form from people who cannot edit the candidate", async () => {
    vi.spyOn(privacy, "consent").mockResolvedValue({ candidate_id: "c", redacted: false, history: [], current: [] });
    render(<ConsentPanel candidateId="c" canEdit={false} />);
    await screen.findByRole("heading", { name: "Consent" });
    expect(screen.queryByRole("form", { name: "Record a consent change" })).toBeNull();
  });
});
