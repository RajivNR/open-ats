import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { WorkflowForm } from "../src/components/WorkflowForm";

it("removes the saved confirmation when the user makes another unsaved change", async () => {
  const save = vi.fn().mockResolvedValue(undefined);
  render(<WorkflowForm fields={[{ name: "name", label: "Name" }]} submitLabel="Save changes" onSubmit={save} />);
  fireEvent.change(screen.getByLabelText("Name"), { target: { value: "First" } });
  fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
  expect((await screen.findByRole("status")).textContent).toBe("Saved.");
  fireEvent.change(screen.getByLabelText("Name"), { target: { value: "Second" } });
  expect(screen.queryByRole("status")).toBeNull();
  expect(save).toHaveBeenCalledTimes(1);
});
