import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { CustomFieldsCard, customFieldsApi } from "../src/components/CustomFields";

const fields = [
  { id: "f1", key: "notice_period_days", entity: "candidate" as const, label: "Notice period (days)", kind: "number" as const, options: [], help_text: null, position: 0, archived: false },
  { id: "f2", key: "work_mode", entity: "candidate" as const, label: "Work mode", kind: "choice" as const, options: ["Office", "Hybrid"], help_text: null, position: 1, archived: false },
];

beforeEach(() => vi.restoreAllMocks());

describe("custom fields", () => {
  it("shows values, and saves edits as the organization's fields", async () => {
    vi.spyOn(customFieldsApi, "values").mockResolvedValue({ fields, values: { notice_period_days: 30 } });
    const save = vi.spyOn(customFieldsApi, "save").mockResolvedValue({ fields, values: { notice_period_days: 60, work_mode: "Hybrid" } });
    render(<CustomFieldsCard entity="candidate" id="c1" canEdit />);
    expect(await screen.findByText("30")).toBeTruthy();
    expect(screen.getByText("Not recorded")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    fireEvent.change(screen.getByLabelText("Notice period (days)"), { target: { value: "60" } });
    fireEvent.change(screen.getByLabelText("Work mode"), { target: { value: "Hybrid" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(save).toHaveBeenCalledWith("candidate", "c1", { notice_period_days: "60", work_mode: "Hybrid" }));
    expect(await screen.findByText("60")).toBeTruthy();
  });

  it("shows nothing when the organization has no fields", async () => {
    vi.spyOn(customFieldsApi, "values").mockResolvedValue({ fields: [], values: {} });
    const { container } = render(<CustomFieldsCard entity="job" id="j1" canEdit />);
    await waitFor(() => expect(customFieldsApi.values).toHaveBeenCalled());
    expect(container.textContent).toBe("");
  });
});
