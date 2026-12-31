import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { libraryApi, QuestionLibrary, type LibraryQuestion } from "../src/components/ApplicationQuestions";
import { DocumentViewer } from "../src/components/DocumentViewer";

describe("reading a document in place", () => {
  it("shows a PDF in a frame, offers the download, and closes on Escape", () => {
    const close = vi.fn();
    render(<DocumentViewer url="/api/candidates/c1/documents/d1/download" filename="Ada CV.pdf" mimeType="application/pdf" onClose={close} />);
    const frame = document.querySelector("iframe[title=\"Ada CV.pdf\"]")!;
    expect(frame.tagName).toBe("IFRAME");
    expect(frame.getAttribute("src")).toBe("/api/candidates/c1/documents/d1/download?inline=true");
    expect(screen.getByRole("link", { name: "Download" }).getAttribute("href")).toBe("/api/candidates/c1/documents/d1/download");
    fireEvent.keyDown(window, { key: "Escape" });
    expect(close).toHaveBeenCalled();
  });

  it("shows an image as an image", () => {
    render(<DocumentViewer url="/d" filename="scan.png" mimeType="image/png" onClose={() => {}} />);
    expect(screen.getByRole("img", { name: "scan.png" }).getAttribute("src")).toBe("/d?inline=true");
  });
});

const question = (id: string, prompt: string, retired: string | null = null): LibraryQuestion => ({
  id, prompt, help_text: null, kind: "yes_no", is_required: false, options: [], accepted_answers: [],
  minimum_number: null, required_answer: null, used_by_jobs: 2, retired_at: retired,
} as unknown as LibraryQuestion);

describe("questions taken out of the library", () => {
  it("lists them apart and puts one back", async () => {
    vi.spyOn(libraryApi, "list").mockResolvedValue([question("q1", "Live question"), question("q2", "Old question", "2026-09-01T00:00:00Z")]);
    const restore = vi.spyOn(libraryApi, "restore").mockResolvedValue(question("q2", "Old question"));
    render(<QuestionLibrary />);

    expect(await screen.findByText("Live question")).toBeTruthy();
    expect(screen.queryByText("Old question")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Show 1 taken out of the library" }));
    expect(screen.getByText(/still asked by 2 jobs/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Put back" }));
    await waitFor(() => expect(restore).toHaveBeenCalledWith("q2"));
    expect(await screen.findByText("Back in the library.")).toBeTruthy();
    expect(screen.getByText("Old question")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /taken out of the library/ })).toBeNull();
  });
});
