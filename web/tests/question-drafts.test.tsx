import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import * as client from "../src/api/client";
import { QuestionDrafts } from "../src/components/QuestionDrafts";

vi.mock("../src/auth", () => ({
  useAuth: () => ({ identity: { user_id: "user", role: "admin", org_id: "org" } }),
}));

const draft = {
  id: "d1",
  prompt: "Walk me through a system you designed.",
  guidance: "Listen for the tradeoffs they name.",
  tags: ["system design"],
  rationale: "The role is mostly design work.",
  job_id: "job", job_title: "Engineer",
  suggested_attribute_id: null, suggested_attribute_name: "Technical depth",
};

const enabled = { drafts: [draft], jobs: [{ id: "job", title: "Engineer" }], enabled: true };

describe("question drafts", () => {
  it("explains the switch rather than offering a dead button when drafting is off", async () => {
    vi.spyOn(client, "request").mockResolvedValue({ drafts: [], jobs: [], enabled: false });
    render(<QuestionDrafts onChanged={() => {}} />);
    expect(await screen.findByText(/QUESTION_DRAFTING=true/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Draft questions" })).toBeNull();
  });

  it("says up front when drafting is on but the server cannot run it", async () => {
    vi.spyOn(client, "request").mockResolvedValue({
      ...enabled, problem: "No Anthropic API key is set on the server.",
    });
    render(<QuestionDrafts onChanged={() => {}} />);
    expect((await screen.findByRole("status")).textContent).toMatch(/No Anthropic API key/);
  });

  it("shows no notice when the server can draft", async () => {
    vi.spyOn(client, "request").mockResolvedValue({ ...enabled, problem: null });
    render(<QuestionDrafts onChanged={() => {}} />);
    await screen.findByText(/The role is mostly design work/);
    expect(screen.queryByText(/API key/)).toBeNull();
  });

  it("shows the model's rationale to the reviewer", async () => {
    vi.spyOn(client, "request").mockResolvedValue(enabled);
    render(<QuestionDrafts onChanged={() => {}} />);
    expect(await screen.findByText(/The role is mostly design work/)).toBeTruthy();
    expect(screen.getByText(/Drafted from Engineer/)).toBeTruthy();
  });

  it("approves a draft unchanged, sending the drafted wording", async () => {
    const request = vi.spyOn(client, "request").mockResolvedValue(enabled);
    render(<QuestionDrafts onChanged={() => {}} />);
    fireEvent.click(await screen.findByRole("button", { name: "Approve into the bank" }));
    await waitFor(() => {
      const call = request.mock.calls.find(([url]) => String(url).includes("/approve"));
      expect(call).toBeTruthy();
      expect(JSON.parse(call![1]!.body as string).prompt)
        .toBe("Walk me through a system you designed.");
    });
  });

  it("warns that editing the wording is recorded as an override", async () => {
    vi.spyOn(client, "request").mockResolvedValue(enabled);
    render(<QuestionDrafts onChanged={() => {}} />);
    const prompt = await screen.findByLabelText("Question");
    expect(screen.queryByText(/recorded as an override/)).toBeNull();
    fireEvent.change(prompt, { target: { value: "Walk me through a system you scaled." } });
    expect(screen.getByText(/recorded as an override/)).toBeTruthy();
  });

  it("will not discard a draft without a reason", async () => {
    vi.spyOn(client, "request").mockResolvedValue(enabled);
    render(<QuestionDrafts onChanged={() => {}} />);
    const discard = await screen.findByRole("button", { name: "Discard" });
    expect((discard as HTMLButtonElement).disabled).toBe(true);
    fireEvent.change(screen.getByLabelText(/^Note/), { target: { value: "Too close to one we ask" } });
    expect((discard as HTMLButtonElement).disabled).toBe(false);
  });

  it("sends the discard reason", async () => {
    const request = vi.spyOn(client, "request").mockResolvedValue(enabled);
    render(<QuestionDrafts onChanged={() => {}} />);
    await screen.findByLabelText(/^Note/);
    fireEvent.change(screen.getByLabelText(/^Note/), { target: { value: "Duplicates an existing question" } });
    fireEvent.click(screen.getByRole("button", { name: "Discard" }));
    await waitFor(() => {
      const call = request.mock.calls.find(([url]) => String(url).includes("/discard"));
      expect(JSON.parse(call![1]!.body as string).note).toBe("Duplicates an existing question");
    });
  });

  it("reports a refusal instead of leaving the button spinning", async () => {
    const request = vi.spyOn(client, "request").mockResolvedValue(enabled);
    render(<QuestionDrafts onChanged={() => {}} />);
    await screen.findByRole("button", { name: "Draft questions" });
    request.mockRejectedValueOnce(new Error("No active, approved AI register entry"));
    fireEvent.click(screen.getByRole("button", { name: "Draft questions" }));
    expect(await screen.findByRole("alert")).toBeTruthy();
  });
});
