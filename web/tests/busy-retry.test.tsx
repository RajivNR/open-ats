import { afterEach, describe, expect, it, vi } from "vitest";
import { api, request } from "../src/api/client";

function reply(status: number, body: unknown, headers: Record<string, string> = {}) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json", ...headers } });
}

afterEach(() => { vi.unstubAllGlobals(); });

describe("reads the server calls busy", () => {
  it("are tried again after Retry-After", async () => {
    const fetch = vi.fn()
      .mockResolvedValueOnce(reply(503, { detail: "busy" }, { "Retry-After": "0.01" }))
      .mockResolvedValueOnce(reply(200, { ok: true }));
    vi.stubGlobal("fetch", fetch);
    await expect(request("/analytics")).resolves.toEqual({ ok: true });
    expect(fetch).toHaveBeenCalledTimes(2);
  });

  it("give up after two more tries, and writes are never repeated", async () => {
    const fetch = vi.fn().mockImplementation(async () => reply(503, { detail: "Search and reports are busy." }, { "Retry-After": "0.01" }));
    vi.stubGlobal("fetch", fetch);
    await expect(request("/analytics")).rejects.toThrow("busy");
    expect(fetch).toHaveBeenCalledTimes(3);
    fetch.mockClear();
    await expect(request("/jobs", { method: "POST", body: "{}" })).rejects.toThrow();
    expect(fetch).toHaveBeenCalledTimes(1);
  });

  it("stop waiting when the search is cancelled", async () => {
    const fetch = vi.fn().mockImplementation(async () => reply(503, { detail: "busy" }, { "Retry-After": "5" }));
    vi.stubGlobal("fetch", fetch);
    const controller = new AbortController();
    const pending = api.searchCandidates({ q: "ada" }, controller.signal);
    await vi.waitFor(() => expect(fetch).toHaveBeenCalledTimes(1));
    controller.abort();
    await expect(pending).rejects.toBeDefined();
    expect(fetch).toHaveBeenCalledTimes(1);
    expect(fetch.mock.calls[0]![1].signal).toBe(controller.signal);
  });
});
