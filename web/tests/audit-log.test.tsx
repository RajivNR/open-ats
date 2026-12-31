import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { AuditLog, actionLabel, auditApi, type AuditEntry } from "../src/components/AuditLog";

const entry = (over: Partial<AuditEntry> = {}): AuditEntry => ({
  id: "e1", occurred_at: "2026-09-19T10:00:00Z", actor_kind: "user", actor_name: "Dev Recruiter",
  action: "update", entity_type: "application", entity_label: "Application", entity_id: "a1",
  subject: "Ada Lovelace · Engineer", link: "/candidates/c1", before: null,
  after: { fields: ["current_stage_id", "last_activity_at"] }, ip_address: null, ...over,
});

beforeEach(() => {
  vi.restoreAllMocks();
  vi.spyOn(auditApi, "facets").mockResolvedValue({
    entity_types: [{ value: "application", label: "Application" }], actions: ["update"],
    actors: [{ id: "u1", name: "Dev Recruiter" }],
  });
});

function open() {
  render(<MemoryRouter><AuditLog /></MemoryRouter>);
}

describe("the audit log", () => {
  it("shows who changed what, linked to the record, with the fields changed", async () => {
    vi.spyOn(auditApi, "page").mockResolvedValue({ entries: [entry(), entry({ id: "e2", actor_name: null, actor_kind: "automation", action: "insert" })], next_time: null, next_id: null });
    open();
    const rows = await screen.findAllByRole("row");
    expect(rows[1]!.textContent).toContain("Dev Recruiter");
    expect(rows[1]!.textContent).toContain("Updated");
    expect(within(rows[1]!).getByRole("link", { name: "Ada Lovelace · Engineer" }).getAttribute("href")).toBe("/candidates/c1");
    expect(rows[2]!.textContent).toContain("Automation");
    expect(rows[2]!.textContent).toContain("Created");

    fireEvent.click(within(rows[1]!).getByRole("button", { name: "Details" }));
    expect(screen.getByText("Changed: current stage id, last activity at")).toBeTruthy();
  });

  it("narrows by the filters, and clears them", async () => {
    const page = vi.spyOn(auditApi, "page").mockResolvedValue({ entries: [], next_time: null, next_id: null });
    open();
    await screen.findByText("Nothing has been recorded yet.");
    fireEvent.change(screen.getByLabelText("Record"), { target: { value: "application" } });
    await waitFor(() => expect(page).toHaveBeenLastCalledWith(expect.objectContaining({ entity_type: "application" })));
    expect(await screen.findByText("No entries match these filters.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Clear filters" }));
    await waitFor(() => expect(page).toHaveBeenLastCalledWith(expect.objectContaining({ entity_type: "" })));
  });

  it("loads older entries from where the list stopped", async () => {
    const page = vi.spyOn(auditApi, "page")
      .mockResolvedValueOnce({ entries: [entry()], next_time: "2026-09-19T10:00:00Z", next_id: "e1" })
      .mockResolvedValueOnce({ entries: [entry({ id: "e0", subject: "Grace Hopper · Engineer" })], next_time: null, next_id: null });
    open();
    fireEvent.click(await screen.findByRole("button", { name: "Load older entries" }));
    expect(await screen.findByText("Grace Hopper · Engineer")).toBeTruthy();
    expect(page).toHaveBeenLastCalledWith(expect.anything(), { time: "2026-09-19T10:00:00Z", id: "e1" });
    expect(screen.queryByRole("button", { name: "Load older entries" })).toBeNull();
  });

  it("words actions for people", () => {
    expect([actionLabel("insert"), actionLabel("delete"), actionLabel("consent_withdrawn")]).toEqual(["Created", "Deleted", "Consent withdrawn"]);
  });
});
