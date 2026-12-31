import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { sourceImports, SourceImport } from "../src/components/SourceImport";

const running = {
  id: "i1", source: "greenhouse" as const, account: "", include_cvs: true, status: "running" as const, pages: 1,
  imported: 40, duplicates: 3, skipped: 1, cvs: 38, failed: 0, last_error: null, created_by_name: "Ada",
  created_at: "2026-10-25T10:00:00Z", finished_at: null,
};

beforeEach(() => vi.restoreAllMocks());

describe("importing from another system", () => {
  it("requires a new preview when the Workable account changes", async () => {
    vi.spyOn(sourceImports, "list").mockResolvedValue([]);
    const preview = vi.spyOn(sourceImports, "preview").mockResolvedValue({ source: "workable", people: [], more: false });
    const start = vi.spyOn(sourceImports, "start");
    render(<MemoryRouter><SourceImport /></MemoryRouter>);
    fireEvent.change(screen.getByLabelText("System"), { target: { value: "workable" } });
    fireEvent.change(screen.getByLabelText("Workable account name"), { target: { value: "first-team" } });
    fireEvent.change(screen.getByLabelText("API key"), { target: { value: "workable-key-1" } });
    fireEvent.click(screen.getByRole("button", { name: "Preview" }));
    await screen.findByRole("button", { name: "Import everyone from Workable" });
    fireEvent.change(screen.getByLabelText("Workable account name"), { target: { value: "second-team" } });
    expect(screen.queryByRole("button", { name: "Import everyone from Workable" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Preview" }));
    await waitFor(() => expect(preview).toHaveBeenLastCalledWith({ source: "workable", api_key: "workable-key-1", account: "second-team" }));
    expect(start).not.toHaveBeenCalled();
  });
  it("previews what would happen to each person, then starts and forgets the key", async () => {
    vi.spyOn(sourceImports, "list").mockResolvedValue([]);
    const preview = vi.spyOn(sourceImports, "preview").mockResolvedValue({
      source: "greenhouse", more: true, people: [
        { name: "Grace Hopper", email: "grace@example.test", title: "Engineer at Remington Rand", has_cv: true, status: "new" },
        { name: "Ada Lovelace", email: "ada@example.test", title: null, has_cv: false, status: "in_ats" },
      ],
    });
    const start = vi.spyOn(sourceImports, "start").mockResolvedValue(running);
    render(<MemoryRouter><SourceImport /></MemoryRouter>);
    fireEvent.change(screen.getByLabelText("API key"), { target: { value: "harvest-key-1" } });
    fireEvent.click(screen.getByRole("button", { name: "Preview" }));
    await screen.findByText("Grace Hopper");
    expect(preview).toHaveBeenCalledWith({ source: "greenhouse", api_key: "harvest-key-1", account: "" });
    expect(screen.getByText("Already in openATS")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Import everyone from Greenhouse" }));
    await waitFor(() => expect(start).toHaveBeenCalledWith({ source: "greenhouse", api_key: "harvest-key-1", account: "", include_cvs: true }));
    await waitFor(() => expect((screen.getByLabelText("API key") as HTMLInputElement).value).toBe(""));
  });

  it("asks Workable for its account name, and shows a running import with a way to stop it", async () => {
    vi.spyOn(sourceImports, "list").mockResolvedValue([running]);
    const cancel = vi.spyOn(sourceImports, "cancel").mockResolvedValue({ ...running, status: "cancelled" });
    render(<MemoryRouter><SourceImport /></MemoryRouter>);
    expect(await screen.findByText(/40 added, 3 already in openATS, 1 skipped, 38 CVs/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Stop import" }));
    await waitFor(() => expect(cancel).toHaveBeenCalledWith("i1"));
  });

  it("needs an account name for Workable", async () => {
    vi.spyOn(sourceImports, "list").mockResolvedValue([]);
    render(<MemoryRouter><SourceImport /></MemoryRouter>);
    fireEvent.change(screen.getByLabelText("System"), { target: { value: "workable" } });
    expect((screen.getByLabelText("Workable account name") as HTMLInputElement).required).toBe(true);
  });
});
