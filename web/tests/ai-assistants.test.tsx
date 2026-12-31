import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { integrations } from "../src/api/integrations";
import { AiAssistants, setupText } from "../src/components/AiAssistants";

const url = "https://ats.example.com/api/mcp";

beforeEach(() => vi.restoreAllMocks());

describe("Connect an AI assistant", () => {
  it("makes a read-only key and puts it in each assistant's setup", async () => {
    const issue = vi.spyOn(integrations, "issueKey").mockResolvedValue({
      id: "k", name: "AI assistant", prefix: "atsk_abc123", access: "read_only",
      created_at: "2026-12-05T09:00:00Z", created_by_name: "Owner", expires_at: null,
      last_used_at: null, revoked_at: null, status: "active", token: "atsk_secret",
    });
    render(<MemoryRouter><AiAssistants origin="https://ats.example.com" /></MemoryRouter>);

    const setup = () => document.querySelector(".ai-setup")!.textContent ?? "";
    expect(setup()).toContain("YOUR_KEY");
    fireEvent.click(screen.getByRole("button", { name: "Make a read-only key" }));
    await waitFor(() => expect(setup()).toContain("Bearer atsk_secret"));
    expect(issue).toHaveBeenCalledWith({ name: "AI assistant", access: "read_only", expires_in_days: null });
    expect(screen.queryByRole("button", { name: "Make a read-only key" })).toBeNull();
    expect(setup()).toBe(`claude mcp add --transport http openats ${url} --header "Authorization: Bearer atsk_secret"`);

    fireEvent.click(screen.getByRole("button", { name: "Cursor" }));
    expect(screen.getByRole("button", { name: "Cursor" }).getAttribute("aria-pressed")).toBe("true");
    expect(JSON.parse(setup())).toEqual({ mcpServers: { openats: { url, headers: { Authorization: "Bearer atsk_secret" } } } });
  });

  it("writes valid setup for every assistant", () => {
    const vscode = JSON.parse(setupText("vscode", url, "k"));
    expect(vscode.servers.openats).toEqual({ type: "http", url, headers: { Authorization: "Bearer k" } });
    const desktop = JSON.parse(setupText("claude-desktop", url, "k")).mcpServers.openats;
    expect(desktop.args).toEqual(["-y", "mcp-remote", url, "--header", "Authorization:${OPENATS_AUTH}"]);
    expect(desktop.env).toEqual({ OPENATS_AUTH: "Bearer k" });
  });

  it("says when a key could not be made", async () => {
    vi.spyOn(integrations, "issueKey").mockRejectedValue(new Error("Only administrators can make keys."));
    render(<MemoryRouter><AiAssistants origin="https://ats.example.com" /></MemoryRouter>);
    fireEvent.click(screen.getByRole("button", { name: "Make a read-only key" }));
    expect(await screen.findByRole("alert")).toBeTruthy();
  });
});
