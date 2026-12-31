import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import * as client from "../src/api/client";
import { AiAssist, resetAiAssist } from "../src/components/AiAssist";

beforeEach(() => { vi.restoreAllMocks(); resetAiAssist(); });

describe("AI help with writing", () => {
  it("offers a draft only when the assistant is approved, and hands it over to use", async () => {
    vi.spyOn(client, "request").mockImplementation(async (path: string) =>
      (path === "/ai/assist" ? { purposes: ["job_description"] } : undefined) as never);
    const use = vi.fn();
    const { rerender } = render(<AiAssist ask={{ purpose: "notes_summary", candidate_id: "c1" }} />);
    await waitFor(() => expect(client.request).toHaveBeenCalled());
    expect(screen.queryByRole("button")).toBeNull();

    vi.spyOn(client, "request").mockImplementation(async (path: string, init?: RequestInit) =>
      (init?.method === "POST" ? { text: "We are hiring.", model_run_id: "r1" } : { purposes: ["job_description"] }) as never);
    rerender(<AiAssist ask={{ purpose: "job_description", job_id: "j1" }} onUse={use} useLabel="Put it in" />);
    fireEvent.click(await screen.findByRole("button", { name: "Draft the description with AI" }));
    fireEvent.click(screen.getByRole("button", { name: "Draft it" }));
    expect(await screen.findByText(/Written by AI/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Put it in" }));
    expect(use).toHaveBeenCalledWith("We are hiring.");
  });
});
