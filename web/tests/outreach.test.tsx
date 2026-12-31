import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { describe, expect, it, vi } from "vitest";
import * as client from "../src/api/client";
import { enrollmentStatus, outreachApi, type OutreachEnrollmentRow, type OutreachSequenceRow } from "../src/api/outreach";
import { OutreachCard, OutreachPage } from "../src/components/Outreach";
import { OutreachStopPage } from "../src/pages/OutreachStop";

vi.mock("../src/auth", () => ({
  useAuth: () => ({ identity: { user_id: "me", role: "recruiter", org_id: "org", email: "me@example.test", full_name: "Me" } }),
}));

const sequence = (over: Partial<OutreachSequenceRow> = {}): OutreachSequenceRow => ({
  id: "s1", name: "Senior engineers", description: null, is_active: true, names_job: true, active_people: 2,
  steps: [{ position: 0, wait_days: 0, subject: "{{job_title}}", body: "Hi {{first_name}}" },
    { position: 1, wait_days: 4, subject: "Following up", body: "Hi again" }],
  ...over,
});

const enrollment = (over: Partial<OutreachEnrollmentRow> = {}): OutreachEnrollmentRow => ({
  id: "e1", candidate_id: "c1", candidate_name: "Lin Sourced", sequence_id: "s1", sequence_name: "Senior engineers",
  job_title: "Engineer", sender_name: "Riley Recruiter", status: "active", stop_reason: null, emails_sent: 1, steps: 2,
  next_send_at: "2026-10-06T09:00:00Z", started_at: "2026-10-02T09:00:00Z", ended_at: null, ...over,
});

describe("where someone is in a sequence", () => {
  it("says it in words", () => {
    expect(enrollmentStatus(enrollment())).toBe("1 of 2 sent");
    expect(enrollmentStatus(enrollment({ status: "finished", emails_sent: 2 }))).toBe("Finished: all 2 emails sent");
    expect(enrollmentStatus(enrollment({ status: "stopped", stop_reason: "replied" }))).toBe("Stopped: they replied after 1 of 2");
  });
});

describe("the Outreach page", () => {
  it("lists sequences and people, writes a new sequence and stops someone", async () => {
    vi.spyOn(outreachApi, "sequences").mockResolvedValue([sequence()]);
    vi.spyOn(outreachApi, "enrollments").mockResolvedValue([enrollment()]);
    const create = vi.spyOn(outreachApi, "createSequence").mockResolvedValue(sequence({ id: "s2", name: "Designers" }));
    const stop = vi.spyOn(outreachApi, "stop").mockResolvedValue(enrollment({ status: "stopped", stop_reason: "stopped_by_team" }));
    render(<MemoryRouter><OutreachPage /></MemoryRouter>);
    expect(await screen.findByText(/2 emails over 4 days · 2 in it now/)).toBeTruthy();
    const people = await screen.findByRole("table", { name: "People in outreach" });
    expect(within(people).getByText("1 of 2 sent")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "New sequence" }));
    const editor = screen.getByRole("form", { name: "New sequence" });
    fireEvent.change(within(editor).getByLabelText("Name"), { target: { value: "Designers" } });
    fireEvent.change(within(editor).getByLabelText("Subject"), { target: { value: "Hello {{first_name}}" } });
    fireEvent.change(within(editor).getByLabelText("Message"), { target: { value: "A note about a role." } });
    fireEvent.click(within(editor).getByRole("button", { name: "Add a follow-up email" }));
    const subjects = within(editor).getAllByLabelText("Subject");
    fireEvent.change(subjects[1]!, { target: { value: "Following up" } });
    fireEvent.change(within(editor).getAllByLabelText("Message")[1]!, { target: { value: "Just checking in." } });
    fireEvent.click(within(editor).getByRole("button", { name: "Save sequence" }));
    await waitFor(() => expect(create).toHaveBeenCalledWith({ name: "Designers", is_active: true, steps: [
      { wait_days: 0, subject: "Hello {{first_name}}", body: "A note about a role." },
      { wait_days: 3, subject: "Following up", body: "Just checking in." },
    ] }));

    fireEvent.click(within(people).getByRole("button", { name: "Stop" }));
    await waitFor(() => expect(stop).toHaveBeenCalledWith("e1"));
  });
});

describe("outreach on a profile", () => {
  it("starts someone, asking for the job when the sequence names it", async () => {
    vi.spyOn(outreachApi, "forCandidate").mockResolvedValue({ blocked: null, enrollments: [] });
    vi.spyOn(outreachApi, "sequences").mockResolvedValue([sequence(), sequence({ id: "s3", name: "Off", is_active: false })]);
    vi.spyOn(client.api, "jobs").mockResolvedValue([{ job_id: "j1", reference: "ENG-1", title: "Engineer", status: "open" } as client.JobSummary]);
    const start = vi.spyOn(outreachApi, "start").mockResolvedValue({ blocked: null, enrollments: [enrollment({ emails_sent: 0 })] });
    render(<MemoryRouter><OutreachCard candidateId="c1" /></MemoryRouter>);
    fireEvent.click(await screen.findByRole("button", { name: "Start outreach" }));
    const sequenceField = screen.getByLabelText("Sequence") as HTMLSelectElement;
    await waitFor(() => expect([...sequenceField.options].map((o) => o.textContent)).toEqual(["Choose one…", "Senior engineers"]));
    fireEvent.change(sequenceField, { target: { value: "s1" } });
    const startButton = screen.getByRole("button", { name: "Start" }) as HTMLButtonElement;
    expect(startButton.disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("About the role"), { target: { value: "j1" } });
    fireEvent.click(startButton);
    await waitFor(() => expect(start).toHaveBeenCalledWith("c1", "s1", "j1"));
    expect(await screen.findByText(/0 of 2 sent · from Riley Recruiter/)).toBeTruthy();
  });

  it("says why someone cannot be contacted", async () => {
    vi.spyOn(outreachApi, "forCandidate").mockResolvedValue({ blocked: "This person asked not to be contacted about roles.",
      enrollments: [enrollment({ status: "stopped", stop_reason: "opted_out", ended_at: "2026-10-03T09:00:00Z" })] });
    render(<MemoryRouter><OutreachCard candidateId="c1" /></MemoryRouter>);
    expect(await screen.findByText("This person asked not to be contacted about roles.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Start outreach" })).toBeNull();
    expect(screen.getByText(/They asked to stop/)).toBeTruthy();
  });
});

function openStop() {
  return render(<MemoryRouter initialEntries={["/outreach/stop/tok"]}>
    <Routes><Route path="/outreach/stop/:token" element={<OutreachStopPage />} /></Routes></MemoryRouter>);
}

describe("stopping the emails", () => {
  it("stops them with one button", async () => {
    vi.spyOn(outreachApi, "stopPage").mockResolvedValue({ organization: "Acme", stopped: false });
    const stop = vi.spyOn(outreachApi, "stopEmails").mockResolvedValue({ organization: "Acme", stopped: true });
    openStop();
    fireEvent.click(await screen.findByRole("button", { name: "Stop emailing me" }));
    await waitFor(() => expect(stop).toHaveBeenCalledWith("tok"));
    expect(await screen.findByRole("heading", { name: "You will not hear from us again" })).toBeTruthy();
  });

  it("says when a link does not exist", async () => {
    vi.spyOn(outreachApi, "stopPage").mockRejectedValue(new client.ApiError(404, "No such link."));
    openStop();
    expect((await screen.findByRole("alert")).textContent).toBe("This link does not exist. Check the address in the email.");
  });
});
