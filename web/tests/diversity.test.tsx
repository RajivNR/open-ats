import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { DiversityReport, EqualOpportunitySurvey, diversityApi } from "../src/components/Diversity";

beforeEach(() => vi.restoreAllMocks());

describe("diversity", () => {
  it("shows groups under five as fewer than 5, never as a number", async () => {
    vi.spyOn(diversityApi, "report").mockResolvedValue({
      total_applications: 40, answered: 32, declined: 3, smallest_group: 5,
      dimensions: [{ key: "gender", label: "Gender", groups: [
        { group: "Woman", applied: 20, interviewed: 8, offered: 0, hired: null, suppressed: false },
        { group: "Non-binary", applied: null, interviewed: null, offered: null, hired: null, suppressed: true },
      ] }],
    });
    render(<DiversityReport jobs={[]} />);
    expect(await screen.findByText("Woman")).toBeTruthy();
    expect(screen.getByText("8 (40%)")).toBeTruthy();
    const small = screen.getByText("Non-binary").closest("tr")!;
    expect(small.textContent).toContain("fewer than 5");
    expect(small.textContent!.replace(/fewer than 5/g, "")).not.toMatch(/\d/);
  });

  it("lets a candidate answer or decline the survey after applying", async () => {
    vi.spyOn(diversityApi, "survey").mockResolvedValue({ intro: null, questions: [{ key: "gender", label: "Your gender", options: ["Woman", "Man"] }] });
    const answer = vi.spyOn(diversityApi, "answer").mockResolvedValue(undefined);
    render(<EqualOpportunitySurvey slug="dev" token="tok" />);
    fireEvent.click(await screen.findByLabelText("Prefer not to say"));
    fireEvent.click(screen.getByRole("button", { name: "Send my answers" }));
    await waitFor(() => expect(answer).toHaveBeenCalledWith("tok", false, { gender: "Prefer not to say" }));
    expect(await screen.findByText(/kept apart from your application/)).toBeTruthy();
  });
});
