import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as client from "../src/api/client";
import { communicationApi, orderedTemplates, type ComposerTemplate, type InboxThread } from "../src/api/communication";
import { BulkEmailForm } from "../src/components/BulkEmail";
import { CorrespondenceSection } from "../src/components/Correspondence";
import { MyTemplatesPanel, QuietHoursSettings } from "../src/components/EmailKit";
import { InboxPage, waited } from "../src/pages/Inbox";
import { fillTemplate, unfilledPlaceholders } from "../src/templates";

vi.mock("../src/auth", () => ({
  useAuth: () => ({ identity: { user_id: "me", role: "recruiter", org_id: "org", email: "riley@example.test", full_name: "Riley Recruiter" } }),
  useIdentity: () => ({ user_id: "me", role: "recruiter", org_id: "org", email: "riley@example.test", full_name: "Riley Recruiter" }),
}));

beforeEach(() => {
  vi.spyOn(client.api, "organizations").mockResolvedValue([{ org_id: "org", org_name: "Acme" }] as never);
});
afterEach(() => vi.restoreAllMocks());

const template = (over: Partial<ComposerTemplate>): ComposerTemplate => ({
  id: "t", name: "T", subject: "S", body_md: "B", kind: "other", stage_kind: null, personal: false, ...over,
});

describe("placeholders and templates", () => {
  it("fills the sender too, and names what is left", () => {
    expect(fillTemplate("Hi {{candidate_first_name}}, {{ sender_first_name }}", { candidate_first_name: "Ada", sender_first_name: "Riley" }))
      .toBe("Hi Ada, Riley");
    expect(unfilledPlaceholders("{{a}} and {{ b }}", "{{a}}")).toEqual(["a", "b"]);
  });

  it("offers this stage's templates first, then your own, then shared", () => {
    const rows = [template({ id: "s", name: "Shared" }), template({ id: "p", name: "Mine", personal: true }),
      template({ id: "x", name: "Screen", stage_kind: "screen" })];
    expect(orderedTemplates(rows, "screen").map((t) => t.id)).toEqual(["x", "p", "s"]);
  });
});

describe("writing to a candidate", () => {
  beforeEach(() => {
    vi.spyOn(client, "request").mockResolvedValue({ backend: "smtp", incoming: "none", ready: true, problem: null });
    vi.spyOn(communicationApi, "templates").mockResolvedValue([
      template({ id: "t1", name: "Screen invite", subject: "A call, {{candidate_first_name}}?", body_md: "Hi {{candidate_first_name}}, about {{job_title}}. {{sender_first_name}}", stage_kind: "screen" }),
    ]);
    vi.spyOn(communicationApi, "snippets").mockResolvedValue([{ id: "n1", name: "Directions", body: "We are at 2 Market Street.", shared: true, editable: false }]);
  });

  const compose = (about = { candidate_first_name: "Ada", candidate_name: "Ada Lovelace", job_title: "Engineer" }) =>
    render(<CorrespondenceSection canSend candidateId="c1" messages={[]} defaultTo="ada@example.test" onSent={async () => undefined}
      about={about} stageKind="screen" />);

  it("says when a late message will go, and can send it anyway", async () => {
    vi.spyOn(communicationApi, "sendTime").mockResolvedValue({ timezone: "Asia/Kolkata", local_now: "2026-10-17T22:10:00+05:30",
      would_send_at: "2026-10-19T02:30:00Z", quiet_hours: true });
    const send = vi.spyOn(client.api, "sendMessage").mockResolvedValue({} as never);
    compose();
    fireEvent.click(await screen.findByRole("button", { name: /New message/ }));
    expect(await screen.findByText(/inside quiet hours/)).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Use an email template"), { target: { value: "t1" } });
    expect((screen.getByLabelText("Message") as HTMLTextAreaElement).value).toBe("Hi Ada, about Engineer. Riley");
    fireEvent.change(screen.getByLabelText("Insert a snippet"), { target: { value: "n1" } });
    expect((screen.getByLabelText("Message") as HTMLTextAreaElement).value).toContain("\n\nWe are at 2 Market Street.");
    expect(screen.getByRole("button", { name: "Schedule" })).toBeTruthy();
    fireEvent.click(screen.getByRole("checkbox", { name: "Send it straight away instead" }));
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    await waitFor(() => expect(send).toHaveBeenCalledWith("c1", expect.objectContaining({ send_now: true, send_at_local: null })));
  });

  it("will not send with a placeholder it cannot fill", async () => {
    vi.spyOn(communicationApi, "sendTime").mockResolvedValue({ timezone: "UTC", local_now: "2026-10-17T10:00:00Z", would_send_at: null, quiet_hours: false });
    compose({ candidate_first_name: "Ada", candidate_name: "Ada Lovelace", job_title: "" });
    fireEvent.click(await screen.findByRole("button", { name: /New message/ }));
    await screen.findByLabelText("Use an email template");
    fireEvent.change(screen.getByLabelText("Use an email template"), { target: { value: "t1" } });
    expect(screen.getByText(/Fill in or remove \{\{job_title\}\} before sending/)).toBeTruthy();
    expect((screen.getByRole("button", { name: "Send" }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("schedules for a time in their own timezone, and cancels a waiting message", async () => {
    vi.spyOn(communicationApi, "sendTime").mockResolvedValue({ timezone: "Asia/Kolkata", local_now: "2026-10-17T10:00:00+05:30", would_send_at: null, quiet_hours: false });
    const send = vi.spyOn(client.api, "sendMessage").mockResolvedValue({} as never);
    const cancel = vi.spyOn(communicationApi, "cancel").mockResolvedValue({});
    render(<CorrespondenceSection canSend candidateId="c1" defaultTo="ada@example.test" onSent={async () => undefined} stageKind={null}
      about={{ candidate_first_name: "Ada", candidate_name: "Ada Lovelace", job_title: "Engineer" }}
      messages={[{ id: "m1", direction: "outbound", status: "queued", from_address: "riley@example.test", to_addresses: ["ada@example.test"],
        subject: "Hello", body_text: "Hi", sent_by_name: "Riley", sent_at: null, created_at: "2026-10-17T09:00:00Z",
        send_after: "2026-10-18T03:30:00Z", cancelled_at: null }]} />);
    expect(screen.getByText(/scheduled/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Cancel it" }));
    await waitFor(() => expect(cancel).toHaveBeenCalledWith("c1", "m1"));
    fireEvent.click(screen.getByRole("button", { name: /New message/ }));
    fireEvent.change(screen.getByLabelText("Message"), { target: { value: "See you tomorrow" } });
    fireEvent.click(screen.getByRole("radio", { name: "Send later" }));
    expect(await screen.findByText(/At, their time \(India Standard Time\)/)).toBeTruthy();
    fireEvent.change(screen.getByLabelText(/At, their time/), { target: { value: "2026-10-18T09:00" } });
    fireEvent.click(screen.getByRole("button", { name: "Schedule" }));
    await waitFor(() => expect(send).toHaveBeenCalledWith("c1", expect.objectContaining({ send_at_local: "2026-10-18T09:00", send_now: false })));
  });
});

const thread = (over: Partial<InboxThread> = {}): InboxThread => ({
  conversation_id: "v1", candidate_id: "c1", candidate_name: "Ada Lovelace", job_title: "Engineer", subject: "Hello",
  preview: "Is the role hybrid?", from_candidate: true, last_at: "2026-10-15T10:00:00Z", waiting_since: "2026-10-15T10:00:00Z",
  messages: 2, assignee_id: "me", assignee_name: "Riley Recruiter", assigned: false, handled_at: null, handled_by_name: null, ...over,
});

describe("the team inbox", () => {
  it("counts how long a reply has waited", () => {
    const now = new Date("2026-10-17T10:00:00Z");
    expect(waited("2026-10-17T09:30:00Z", now)).toBe("30 minutes");
    expect(waited("2026-10-15T10:00:00Z", now)).toBe("2 days");
  });

  it("lists what waits on me and marks it handled", async () => {
    vi.spyOn(communicationApi, "inbox").mockResolvedValue([thread()]);
    vi.spyOn(communicationApi, "inboxCount").mockResolvedValue({ mine: 1, everyone: 3 });
    vi.spyOn(client.api, "members").mockResolvedValue([{ user_id: "me", full_name: "Riley Recruiter", email: "r@example.test", role: "recruiter" }]);
    const handled = vi.spyOn(communicationApi, "handled").mockResolvedValue(thread({ waiting_since: null, handled_at: "2026-10-17T10:00:00Z", handled_by_name: "Riley Recruiter" }));
    render(<MemoryRouter><InboxPage /></MemoryRouter>);
    expect(await screen.findByText("Ada Lovelace")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Waiting on anyone 3" })).toBeTruthy();
    expect(screen.getByText("Is the role hybrid?")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Mark handled" }));
    await waitFor(() => expect(handled).toHaveBeenCalledWith("v1", true));
    expect(await screen.findByText("Handled by Riley Recruiter")).toBeTruthy();
  });

  it("replies in place to the address they wrote from", async () => {
    vi.spyOn(communicationApi, "inbox").mockResolvedValue([thread()]);
    vi.spyOn(communicationApi, "inboxCount").mockResolvedValue({ mine: 1, everyone: 1 });
    vi.spyOn(client.api, "members").mockResolvedValue([]);
    vi.spyOn(client.api, "messages").mockResolvedValue([{ id: "m1", direction: "inbound", status: "received", from_address: "ada.home@example.test",
      to_addresses: ["jobs@example.test"], subject: "Hello", body_text: "Is the role hybrid?", sent_by_name: null, sent_at: null, created_at: "2026-10-15T10:00:00Z" }]);
    const send = vi.spyOn(client.api, "sendMessage").mockResolvedValue({} as never);
    render(<MemoryRouter><InboxPage /></MemoryRouter>);
    fireEvent.click(await screen.findByRole("button", { name: "Read and reply" }));
    fireEvent.change(await screen.findByLabelText("Reply to ada.home@example.test"), { target: { value: "Yes, three days in." } });
    fireEvent.click(screen.getByRole("button", { name: "Send reply" }));
    await waitFor(() => expect(send).toHaveBeenCalledWith("c1", { to: ["ada.home@example.test"], subject: "Re: Hello", body_text: "Yes, three days in." }));
  });
});

describe("one email to many, and the settings", () => {
  it("previews each copy and who is left out, then sends", async () => {
    vi.spyOn(communicationApi, "templates").mockResolvedValue([]);
    vi.spyOn(communicationApi, "placeholders").mockResolvedValue([{ name: "candidate_first_name", description: "First name" }]);
    vi.spyOn(communicationApi, "bulkPreview").mockResolvedValue({ ready: 1, samples: [{ candidate_id: "a", name: "Ada", to: "ada@example.test", subject: "News", body_text: "Hi Ada" }],
      skipped: [{ candidate_id: "c", name: "Cy Dee", reason: "They asked not to be contacted." }] });
    const sent = vi.spyOn(communicationApi, "bulkSend").mockResolvedValue({ batch_id: "b", sent: 1, scheduled: 0,
      skipped: [{ candidate_id: "c", name: "Cy Dee", reason: "They asked not to be contacted." }] });
    const done = vi.fn();
    render(<BulkEmailForm candidateIds={["a", "c"]} onDone={done} onCancel={() => undefined} />);
    fireEvent.change(screen.getByLabelText("Subject"), { target: { value: "News" } });
    fireEvent.change(screen.getByLabelText("Message"), { target: { value: "Hi {{candidate_first_name}}" } });
    fireEvent.click(screen.getByRole("button", { name: "Preview" }));
    expect(await screen.findByText("1 of 2")).toBeTruthy();
    expect(screen.getByText(/They asked not to be contacted/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Send to 1" }));
    await waitFor(() => expect(sent).toHaveBeenCalledWith(expect.objectContaining({ candidate_ids: ["a", "c"], subject: "News" })));
    expect(done).toHaveBeenCalledWith({ said: "Emailed 1 person. Each copy is in their own thread.", skipped: [{ name: "Cy Dee", reason: "They asked not to be contacted." }] });
  });

  it("saves quiet hours", async () => {
    vi.spyOn(communicationApi, "settings").mockResolvedValue({ quiet_hours: false, quiet_start: 19, quiet_end: 8, skip_weekends: true });
    const save = vi.spyOn(communicationApi, "saveSettings").mockResolvedValue({ quiet_hours: true, quiet_start: 18, quiet_end: 8, skip_weekends: true });
    render(<QuietHoursSettings />);
    fireEvent.click(await screen.findByRole("checkbox", { name: "Hold email outside working hours" }));
    fireEvent.change(screen.getByLabelText("Quiet from"), { target: { value: "18" } });
    fireEvent.click(screen.getByRole("button", { name: "Save quiet hours" }));
    await waitFor(() => expect(save).toHaveBeenCalledWith({ quiet_hours: true, quiet_start: 18, quiet_end: 8, skip_weekends: true }));
  });

  it("makes a template of your own for a stage", async () => {
    vi.spyOn(communicationApi, "templates").mockResolvedValue([]);
    vi.spyOn(communicationApi, "placeholders").mockResolvedValue([]);
    const create = vi.spyOn(communicationApi, "createTemplate").mockResolvedValue({ id: "n", name: "Mine", subject: "S", body_md: "B", kind: "other", stage_kind: "interview" });
    render(<MyTemplatesPanel />);
    fireEvent.click(await screen.findByRole("button", { name: "New template" }));
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "Mine" } });
    fireEvent.change(screen.getByLabelText("For a stage (optional)"), { target: { value: "interview" } });
    fireEvent.change(screen.getByLabelText("Subject"), { target: { value: "S" } });
    fireEvent.change(screen.getByLabelText("Message"), { target: { value: "B" } });
    fireEvent.click(screen.getByRole("button", { name: "Save template" }));
    await waitFor(() => expect(create).toHaveBeenCalledWith({ name: "Mine", subject: "S", body_md: "B", kind: "other", stage_kind: "interview" }));
  });
});
