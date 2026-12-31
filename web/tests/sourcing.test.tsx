import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "../src/api/client";
import { sourcing, type SourceableJob } from "../src/api/sourcing";
import { SourcingPage } from "../src/pages/Sourcing";

const job = (over: Partial<SourceableJob> = {}): SourceableJob => ({
  job_id: "j1", title: "Backend Engineer", reference: "ENG-001", department: "Engineering",
  is_remote: false, locations: ["London"], ...over,
});

const page = () => render(<MemoryRouter><SourcingPage /></MemoryRouter>);

function fill() {
  fireEvent.change(screen.getByLabelText("First name"), { target: { value: " Grace " } });
  fireEvent.change(screen.getByLabelText("Last name"), { target: { value: "Hopper" } });
  fireEvent.change(screen.getByLabelText("Email"), { target: { value: "grace@example.test" } });
}

afterEach(() => vi.restoreAllMocks());

describe("sourcing page", () => {
  it("says plainly when there is no role to source for", async () => {
    vi.spyOn(sourcing, "jobs").mockResolvedValue([]);
    page();
    expect(await screen.findByText("No roles to source for")).toBeTruthy();
    expect(screen.queryByRole("form", { name: "Put someone forward" })).toBeNull();
  });

  it("picks the only role, puts someone forward and clears for the next", async () => {
    vi.spyOn(sourcing, "jobs").mockResolvedValue([job()]);
    const submit = vi.spyOn(sourcing, "submit").mockResolvedValue({
      candidate_id: "c1", application_id: "a1", already_on_role: false, known_before: false,
    });
    page();
    const role = await screen.findByLabelText("Role") as HTMLSelectElement;
    expect(role.value).toBe("j1");
    fill();
    fireEvent.change(screen.getByLabelText("Why they are worth a look (optional)"), { target: { value: "Wrote the first compiler." } });
    fireEvent.click(screen.getByRole("button", { name: "Put them forward" }));
    expect(await screen.findByRole("status")).toHaveProperty("textContent",
      "Grace Hopper is now on Backend Engineer at the first stage. The recruiter takes it from here.");
    expect(submit).toHaveBeenCalledWith(expect.objectContaining({
      job_id: "j1", first_name: "Grace", email: "grace@example.test", phone: null, note: "Wrote the first compiler.",
    }));
    expect((screen.getByLabelText("First name") as HTMLInputElement).value).toBe("");
  });

  it("asks for a role when there are several, and says when someone is already on it", async () => {
    vi.spyOn(sourcing, "jobs").mockResolvedValue([job(), job({ job_id: "j2", title: "Data Engineer", reference: "DATA-1", is_remote: true })]);
    vi.spyOn(sourcing, "submit").mockResolvedValue({ candidate_id: "c1", application_id: "a1", already_on_role: true, known_before: true });
    page();
    const role = await screen.findByLabelText("Role") as HTMLSelectElement;
    expect(role.value).toBe("");
    expect((screen.getByRole("button", { name: "Put them forward" }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.change(role, { target: { value: "j2" } });
    fill();
    fireEvent.click(screen.getByRole("button", { name: "Put them forward" }));
    expect((await screen.findByRole("status")).textContent).toMatch(/already on Data Engineer, so nothing was added/);
  });

  it("shows the server's refusal", async () => {
    vi.spyOn(sourcing, "jobs").mockResolvedValue([job()]);
    vi.spyOn(sourcing, "submit").mockRejectedValue(new ApiError(403, "You are not sourcing for that role."));
    page();
    await screen.findByLabelText("Role");
    fill();
    fireEvent.click(screen.getByRole("button", { name: "Put them forward" }));
    await waitFor(() => expect(screen.getByRole("alert").textContent).toBe("You are not sourcing for that role."));
  });
});
