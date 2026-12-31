import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as client from "../src/api/client";
import { RevealIdentity, aliasFor, resetBlindReview, useBlindReview } from "../src/blind";

function Name({ id, name }: { id: string; name: string }) {
  const blind = useBlindReview();
  return <><h1>{blind.name(id, name)}</h1><RevealIdentity candidateId={id} /></>;
}

const ID = "01a0b57d-f82a-7b5e-a4fc-3ccdc4035a45";

beforeEach(() => { vi.restoreAllMocks(); resetBlindReview(); });
afterEach(() => resetBlindReview());

describe("blind review", () => {
  it("shows an alias until the reviewer reveals, and records the reveal", async () => {
    const request = vi.spyOn(client, "request").mockImplementation(async (path: string) =>
      (path === "/blind-review" ? { applies: true, revealed: [] } : undefined) as never);
    render(<Name id={ID} name="Ada Lovelace" />);
    expect(await screen.findByRole("heading", { name: aliasFor(ID) })).toBeTruthy();
    expect(aliasFor(ID)).toBe("Candidate 5A45");
    expect(screen.queryByText("Ada Lovelace")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Show who this is" }));
    await waitFor(() => expect(request).toHaveBeenCalledWith(`/candidates/${ID}/reveal`, { method: "POST" }));
    expect(await screen.findByRole("heading", { name: "Ada Lovelace" })).toBeTruthy();
  });

  it("changes nothing for someone who does not review blind", async () => {
    vi.spyOn(client, "request").mockResolvedValue({ applies: false, revealed: [] } as never);
    render(<Name id={ID} name="Ada Lovelace" />);
    expect(await screen.findByRole("heading", { name: "Ada Lovelace" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Show who this is" })).toBeNull();
  });
});
