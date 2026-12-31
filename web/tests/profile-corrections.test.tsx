import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";
import * as client from "../src/api/client";
import { CandidateProfile } from "../src/pages/CandidateProfile";

const identity = { user_id: "user", role: "admin", org_id: "org", email: "me@example.test", full_name: "Me" };
vi.mock("../src/auth", () => ({ useAuth: () => ({ identity, refresh: () => undefined }) }));

function parsed(): client.Profile {
  return {
    can_edit: true, can_message: true,
    candidate: { id: "candidate", first_name: "Ada", last_name: "Lovelace", preferred_name: null, headline: null,
      current_title: null, current_company: null, city: null, region: null, country_code: null, redacted_at: null },
    emails: [], phones: [], links: [], work_experience: [], applications: [], documents: [], latest_parse: null,
    education: [{ id: "edu", institution: "Univ of Lndn", degree: "BSc", field_of_study: null, start_date: null,
      end_date: null, grade: null, source: "parsed", confirmed_at: null }],
    skills: [
      { id: "python", name: "Python", source: "parsed", confirmed_at: null },
      { id: "sql", name: "SQL", source: "recruiter", confirmed_at: "2026-09-01T00:00:00Z" },
    ],
    unconfirmed: 2,
  } as client.Profile;
}

let requested: string[] = [];
beforeEach(() => {
  vi.restoreAllMocks();
  identity.role = "admin";
  requested = [];
  vi.spyOn(client.api, "profile").mockResolvedValue(parsed());
  vi.spyOn(client.api, "notes").mockResolvedValue([]);
  vi.spyOn(client.api, "messages").mockResolvedValue([]);
  vi.spyOn(client, "request").mockImplementation(async (path: string) => {
    requested.push(path);
    return (path.startsWith("/candidates/") && path.endsWith("/talent-pools")
      ? { consented: false, pools: [] } : []) as never;
  });
});

const open = () => render(<MemoryRouter><CandidateProfile candidateId="candidate" /></MemoryRouter>);

describe("correcting what the resume parser found", () => {
  it("hides editing and messaging when the server gives an administrator view-only access", async () => {
    vi.spyOn(client.api, "profile").mockResolvedValue({ ...parsed(), can_edit: false, can_message: false });
    open();
    await screen.findByRole("heading", { name: "Ada Lovelace" });
    expect(screen.queryByRole("button", { name: "Edit profile" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Confirm reviewed details" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Python looks right" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Messages", exact: true }));
    expect(screen.queryByRole("button", { name: "New message" })).toBeNull();
  });
  it("confirms one parsed skill without renaming it", async () => {
    const amend = vi.spyOn(client.api, "amendSkill").mockResolvedValue(parsed());
    open();
    fireEvent.click(await screen.findByRole("button", { name: "Python looks right" }));
    await waitFor(() => expect(amend).toHaveBeenCalledWith("candidate", "python", {}));
    // Only a machine's unchecked guess asks to be confirmed.
    expect(screen.queryByRole("button", { name: "SQL looks right" })).toBeNull();
  });

  it("renames a skill in place", async () => {
    const amend = vi.spyOn(client.api, "amendSkill").mockResolvedValue(parsed());
    open();
    fireEvent.click(await screen.findByRole("button", { name: "SQL" }));
    const input = screen.getByLabelText("Skill");
    fireEvent.change(input, { target: { value: "PostgreSQL" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(amend).toHaveBeenCalledWith("candidate", "sql", { name: "PostgreSQL" }));
  });

  it("corrects or confirms an education entry", async () => {
    const amend = vi.spyOn(client.api, "amendEducation").mockResolvedValue(parsed());
    open();
    fireEvent.click(await screen.findByRole("button", { name: "Looks right" }));
    await waitFor(() => expect(amend).toHaveBeenCalledWith("candidate", "edu", {}));

    fireEvent.click(screen.getByRole("button", { name: "Correct" }));
    fireEvent.change(screen.getByLabelText("Institution", { selector: "#institution-edu" }), { target: { value: "University of London" } });
    fireEvent.change(screen.getByLabelText("Field of study", { selector: "#field-edu" }), { target: { value: "Mathematics" } });
    fireEvent.click(screen.getByRole("button", { name: "Save correction" }));
    await waitFor(() => expect(amend).toHaveBeenLastCalledWith("candidate", "edu",
      { institution: "University of London", degree: "BSc", field_of_study: "Mathematics" }));
  });

  it("offers an interviewer nothing the server would refuse", async () => {
    identity.role = "interviewer";
    open();
    expect(await screen.findByText("Python")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Correct" })).toBeNull();
    expect(screen.queryByRole("button", { name: /looks right/i })).toBeNull();
    expect(screen.queryByRole("button", { name: "Confirm reviewed details" })).toBeNull();
    // Talent pools are for the roles that manage them, so they are not even asked for.
    expect(requested.some((path) => path.includes("talent-pools"))).toBe(false);
  });

  it("removes a row where it is shown, after a second click to confirm", async () => {
    const remove = vi.spyOn(client.api, "deleteProfileRow").mockResolvedValue(parsed());
    open();
    fireEvent.click(await screen.findByRole("button", { name: "Remove education at Univ of Lndn" }));
    expect(remove).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Confirm remove" }));
    await waitFor(() => expect(remove).toHaveBeenCalledWith("candidate", "education", "edu"));

    fireEvent.click(screen.getByRole("button", { name: "SQL" }));
    fireEvent.click(screen.getByRole("button", { name: "Remove skill SQL" }));
    fireEvent.click(screen.getByRole("button", { name: "Confirm remove" }));
    await waitFor(() => expect(remove).toHaveBeenCalledWith("candidate", "skills", "sql"));
  });
});

describe("a resume on file that was never read", () => {
  const unread = { id: "doc", filename: "grace.pdf", kind: "resume", mime_type: "application/pdf",
    uploaded_at: "2026-11-20T09:00:00Z", from_candidate: false, is_read: false };

  it("offers to read a referral's resume into the profile, and fills it in", async () => {
    vi.spyOn(client.api, "profile").mockResolvedValue({ ...parsed(), documents: [unread] } as client.Profile);
    const read = vi.spyOn(client.api, "readStoredResume").mockResolvedValue({
      document_id: "doc", resume_parse_id: "p", parser: "heuristic@1", status: "partial", error: null,
      profile: { ...parsed(), documents: [{ ...unread, is_read: true }] } as client.Profile,
    });
    open();
    expect(await screen.findByText("Not read into the profile yet.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Read into profile" }));
    await waitFor(() => expect(read).toHaveBeenCalledWith("candidate", "doc"));
    await waitFor(() => expect(screen.queryByRole("button", { name: "Read into profile" })).toBeNull());
  });

  it("is not offered to someone who cannot edit the profile, or for a resume already read", async () => {
    vi.spyOn(client.api, "profile").mockResolvedValue({ ...parsed(), can_edit: false, documents: [unread] } as client.Profile);
    const view = open();
    await screen.findByText("grace.pdf");
    expect(screen.queryByRole("button", { name: "Read into profile" })).toBeNull();
    view.unmount();
    vi.spyOn(client.api, "profile").mockResolvedValue({ ...parsed(), documents: [{ ...unread, is_read: true }] } as client.Profile);
    open();
    await screen.findByText("grace.pdf");
    expect(screen.queryByText("Not read into the profile yet.")).toBeNull();
  });
});
