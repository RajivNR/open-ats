import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { stagesApi, type JobStages, type PipelineTemplateRow } from "../src/api/stages";
import { JobStagesEditor, PipelineSettings } from "../src/components/HiringStages";

const standard: PipelineTemplateRow = {
  id: "p1", name: "Standard", description: "Six-stage default pipeline.", is_default: true, jobs: 3,
  stages: [
    { id: "s1", name: "Applied", kind: "applied" },
    { id: "s2", name: "Screen", kind: "screen" },
    { id: "s3", name: "Hired", kind: "hired" },
  ],
};

const jobStages = (canEdit = true): JobStages => ({
  can_edit: canEdit, reason: canEdit ? null : "This job is closed, so its stages stay as they were.",
  pipeline_name: "Standard",
  stages: [
    { id: "j1", name: "Applied", kind: "applied", current: 2, ever: 5 },
    { id: "j2", name: "Review", kind: "review", current: 0, ever: 0 },
    { id: "j3", name: "Interview", kind: "interview", current: 0, ever: 0 },
    { id: "j4", name: "Hired", kind: "hired", current: 0, ever: 1 },
  ],
});

describe("pipelines in Settings", () => {
  it("lists pipelines and adds one from the default's stages with an extra stage", async () => {
    vi.spyOn(stagesApi, "pipelines").mockResolvedValue([standard]);
    const create = vi.spyOn(stagesApi, "createPipeline").mockResolvedValue({ ...standard, id: "p2", name: "Engineering", is_default: false });
    render(<PipelineSettings />);

    const flow = await screen.findByRole("list", { name: "Stages of Standard" });
    expect(within(flow).getAllByRole("listitem").map((item) => item.textContent)).toEqual(["Applied", "Screen", "Hired"]);
    expect(screen.getByText("3 open jobs started from it")).toBeTruthy();
    // The default cannot be deleted or re-made default.
    expect(screen.queryByRole("button", { name: "Remove Standard" })).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "New pipeline" }));
    fireEvent.change(screen.getByLabelText("Name *"), { target: { value: "Engineering" } });
    fireEvent.click(screen.getByRole("button", { name: "+ Add a stage before Hired" }));
    // A blank stage cannot be saved.
    expect(screen.getByText("Every stage needs a name.")).toBeTruthy();
    expect((screen.getByRole("button", { name: "Add pipeline" }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("Name of stage 3"), { target: { value: "Take-home" } });
    fireEvent.change(screen.getByLabelText("Kind of Take-home"), { target: { value: "assessment" } });
    // Hired stays last, so the new stage cannot move below it.
    expect((screen.getByRole("button", { name: "Move Take-home down" }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "Move Take-home up" }));
    fireEvent.click(screen.getByRole("button", { name: "Add pipeline" }));

    await waitFor(() => expect(create).toHaveBeenCalledWith({
      name: "Engineering", description: null,
      stages: [
        { id: null, name: "Applied", kind: "applied" },
        { id: null, name: "Take-home", kind: "assessment" },
        { id: null, name: "Screen", kind: "screen" },
        { id: null, name: "Hired", kind: "hired" },
      ],
    }));
    expect(await screen.findByText("Added Engineering.")).toBeTruthy();
  });

  it("refuses two stages with the same name before asking the server", async () => {
    vi.spyOn(stagesApi, "pipelines").mockResolvedValue([standard]);
    render(<PipelineSettings />);
    fireEvent.click(await screen.findByRole("button", { name: "Edit" }));
    fireEvent.change(screen.getByLabelText("Name of stage 2"), { target: { value: "applied" } });
    expect(screen.getByText("Two stages are called applied.")).toBeTruthy();
    expect((screen.getByRole("button", { name: "Save pipeline" }) as HTMLButtonElement).disabled).toBe(true);
  });
});

describe("a job's own stages", () => {
  it("keeps stages people have been in, removes an unused one and saves the order", async () => {
    vi.spyOn(stagesApi, "forJob").mockResolvedValue(jobStages());
    const save = vi.spyOn(stagesApi, "saveForJob").mockResolvedValue(jobStages());
    const saved = vi.fn();
    render(<JobStagesEditor jobId="job" onSaved={saved} />);

    expect(await screen.findByText(/It started from the Standard pipeline/)).toBeTruthy();
    expect(screen.getByText("so far", { exact: false }).textContent).toBe("2 here now · 5 so far");
    expect(document.querySelector(".stage-row.pinned .stage-usage")?.textContent).toBe("1 hired");
    // Applied has history: its kind is fixed and it cannot be removed.
    expect((screen.getByLabelText("Kind of Applied") as HTMLSelectElement).disabled).toBe(true);
    expect(screen.queryByRole("button", { name: "Remove Applied" })).toBeNull();
    expect((screen.getByRole("button", { name: "Save stages" }) as HTMLButtonElement).disabled).toBe(true);

    fireEvent.click(screen.getByRole("button", { name: "Remove Review" }));
    fireEvent.click(screen.getByRole("button", { name: "Confirm remove" }));
    fireEvent.change(screen.getByLabelText("Name of stage 1"), { target: { value: "New" } });
    fireEvent.click(screen.getByRole("button", { name: "Save stages" }));

    await waitFor(() => expect(save).toHaveBeenCalledWith("job", [
      { id: "j1", name: "New", kind: "applied" },
      { id: "j3", name: "Interview", kind: "interview" },
      { id: "j4", name: "Hired", kind: "hired" },
    ]));
    expect(await screen.findByText("Stages saved. The board shows them now.")).toBeTruthy();
    expect(saved).toHaveBeenCalled();
  });

  it("shows a closed job's stages without controls, and says why", async () => {
    vi.spyOn(stagesApi, "forJob").mockResolvedValue(jobStages(false));
    render(<JobStagesEditor jobId="job" />);
    expect(await screen.findByText("This job is closed, so its stages stay as they were.")).toBeTruthy();
    expect((screen.getByLabelText("Name of stage 2") as HTMLInputElement).disabled).toBe(true);
    expect(screen.queryByRole("button", { name: "Save stages" })).toBeNull();
    expect(screen.queryByRole("button", { name: "+ Add a stage before Hired" })).toBeNull();
  });
});
