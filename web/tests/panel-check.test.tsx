import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { interviewsApi } from "../src/api/interviews";
import { PanelCheck } from "../src/components/PanelCheck";

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

const ivy = { user_id: "ivy", name: "Ivy", that_week: 5, weekly_limit: 5, over: true, clash: true };

it("says who is already busy at that time and who is past their limit", async () => {
  const check = vi.spyOn(interviewsApi, "checkLoad").mockResolvedValue([ivy]);
  render(<PanelCheck panel={["ivy"]} start="2026-12-08T10:00" end="2026-12-08T11:00" ignoreInterview="int-1" />);
  expect((await screen.findByText(/Already busy at that time/)).textContent).toContain("Ivy");
  expect(screen.getByText(/weekly interview limit/).textContent).toContain("5 of 5");
  expect(check.mock.calls[0]?.[2]).toEqual({ until: new Date("2026-12-08T11:00").toISOString(), ignoreInterview: "int-1" });
});

it("asks nothing until there is a panel and a time", async () => {
  const check = vi.spyOn(interviewsApi, "checkLoad").mockResolvedValue([ivy]);
  render(<PanelCheck panel={[]} start="2026-12-08T10:00" end="" />);
  await waitFor(() => expect(check).not.toHaveBeenCalled());
});
