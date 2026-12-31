import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { describe, expect, it, vi } from "vitest";
import { api, ApiError } from "../src/api/client";
import { AuthProvider } from "../src/auth";
import { referrals, type MyReferral, type ReceivedReferral } from "../src/api/referrals";
import { ReferralsPage } from "../src/pages/Referrals";

const job = {
  job_id: "job", title: "Engineer", reference: "ENG-1", department: "Platform", is_remote: true,
  employment_type: "full_time", locations: ["Bengaluru"], is_published: true, opened_at: "2026-09-01T09:00:00Z",
};
const referral: MyReferral = {
  referral_id: "r1", job_id: "job", job_title: "Engineer", candidate_name: "Grace Hopper",
  submitted_at: "2026-09-10T09:00:00Z", progress: "in_process",
};

function fill() {
  fireEvent.change(screen.getByLabelText("Role"), { target: { value: "job" } });
  fireEvent.change(screen.getByLabelText("First name"), { target: { value: " Ada " } });
  fireEvent.change(screen.getByLabelText("Last name"), { target: { value: "Lovelace" } });
  fireEvent.change(screen.getByLabelText("Email"), { target: { value: "ada@example.test" } });
  fireEvent.change(screen.getByLabelText("How you know them (optional)"), { target: { value: "Worked together" } });
}

describe("referrals", () => {
  it("offers a first referral from the empty state and refuses to send until the person agreed", async () => {
    vi.spyOn(referrals, "mine").mockResolvedValueOnce([]).mockResolvedValue([{ ...referral, candidate_name: "Ada Lovelace", progress: "submitted" }]);
    vi.spyOn(referrals, "jobs").mockResolvedValue([job]);
    const submit = vi.spyOn(referrals, "submit").mockResolvedValue({ referral_id: "new", already_referred: false });
    const attach = vi.spyOn(referrals, "attachResume").mockRejectedValue(new ApiError(415, "That file is not a PDF, DOCX or text document."));
    render(<MemoryRouter><ReferralsPage canReview={false} /></MemoryRouter>);

    expect(await screen.findByText("You haven't referred anyone yet")).toBeTruthy();
    expect(screen.queryByRole("form", { name: "Refer someone" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Refer someone" }));
    await screen.findByRole("form", { name: "Refer someone" });
    fill();
    const file = new File(["cv"], "ada.pdf", { type: "application/pdf" });
    fireEvent.change(screen.getByLabelText("Resume (optional)"), { target: { files: [file] } });
    fireEvent.click(screen.getByRole("button", { name: "Send referral" }));
    expect(await screen.findByRole("alert")).toHaveProperty("textContent", "Check with them first, then tick the box to confirm they agreed.");
    expect(submit).not.toHaveBeenCalled();

    fireEvent.click(screen.getByLabelText(/agreed to be contacted/));
    fireEvent.click(screen.getByRole("button", { name: "Send referral" }));
    await waitFor(() => expect(submit).toHaveBeenCalledWith({
      job_id: "job", first_name: "Ada", last_name: "Lovelace", email: "ada@example.test", phone: null,
      linkedin_url: null, relationship: "Worked together", note: null, candidate_agreed: true,
    }));
    expect(attach).toHaveBeenCalledWith("new", file);
    expect(await screen.findByText(/Ada Lovelace has been referred for Engineer\. Their resume was not attached: That file is not a PDF/)).toBeTruthy();
    const table = await screen.findByRole("table");
    expect(within(table).getByText("Submitted")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Referred to your roles" })).toBeNull();
  });

  it("tells a referrer the broad outcome and offers the hiring team's view only to reviewers", async () => {
    vi.spyOn(referrals, "mine").mockResolvedValue([referral, { ...referral, referral_id: "r2", candidate_name: null, progress: "not_progressing" }]);
    const received: ReceivedReferral = {
      referral_id: "r1", candidate_id: "c1", candidate_name: "Grace Hopper", job_id: "job", job_title: "Engineer",
      application_status: "active", stage_name: "Phone screen", referred_by_name: "Ivy", relationship: "Worked together",
      note: "Wrote the first compiler", candidate_agreed: true, submitted_at: "2026-09-10T09:00:00Z",
    };
    vi.spyOn(referrals, "received").mockResolvedValue([received]);
    render(<MemoryRouter><ReferralsPage canReview /></MemoryRouter>);

    const table = await screen.findByRole("table");
    expect(within(table).getByText("In process")).toBeTruthy();
    expect(within(table).getByText("Not progressing")).toBeTruthy();
    expect(within(table).getByText("Removed at their request")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Refer someone" })).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Referred to your roles" }));
    expect((await screen.findByRole("link", { name: "Grace Hopper" })).getAttribute("href")).toBe("/candidates/c1");
    expect(screen.getByText("“Wrote the first compiler”")).toBeTruthy();
    expect(screen.getByText(/Phone screen/)).toBeTruthy();
  });

  it("says so when no role is open for referrals", async () => {
    vi.spyOn(referrals, "mine").mockResolvedValue([]);
    vi.spyOn(referrals, "jobs").mockResolvedValue([]);
    render(<MemoryRouter><ReferralsPage canReview={false} /></MemoryRouter>);
    fireEvent.click(await screen.findByRole("button", { name: "Refer someone" }));
    expect(await screen.findByText("No open roles to refer to")).toBeTruthy();
  });

  it("narrows the referrals a hiring team received by role, outcome and search", async () => {
    vi.spyOn(referrals, "mine").mockResolvedValue([]);
    const row = (over: Partial<ReceivedReferral>): ReceivedReferral => ({
      referral_id: "r", candidate_id: "c", candidate_name: "Grace Hopper", job_id: "job", job_title: "Engineer",
      application_status: "active", stage_name: "Screen", referred_by_name: "Ivy", relationship: null,
      note: null, candidate_agreed: true, submitted_at: "2026-09-10T09:00:00Z", ...over,
    });
    vi.spyOn(referrals, "received").mockResolvedValue([
      row({}),
      row({ referral_id: "r2", candidate_id: "c2", candidate_name: "Alan Turing", job_title: "Designer", application_status: "hired" }),
      row({ referral_id: "r3", candidate_id: "c3", candidate_name: "Ada Lovelace", application_status: "rejected", referred_by_name: "Sam" }),
    ]);
    render(<MemoryRouter initialEntries={["/referrals?tab=received"]}><ReferralsPage canReview /></MemoryRouter>);
    await screen.findByRole("link", { name: "Grace Hopper" });
    expect(screen.getAllByRole("row")).toHaveLength(4);

    fireEvent.click(screen.getByRole("button", { name: /^Not progressing/ }));
    expect(screen.getByRole("link", { name: "Ada Lovelace" })).toBeTruthy();
    expect(screen.queryByRole("link", { name: "Grace Hopper" })).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: /^All/ }));
    fireEvent.change(screen.getByLabelText("Role"), { target: { value: "Designer" } });
    expect(screen.getAllByRole("row")).toHaveLength(2);
    expect(screen.getByRole("link", { name: "Alan Turing" })).toBeTruthy();

    fireEvent.change(screen.getByLabelText("Role"), { target: { value: "" } });
    fireEvent.change(screen.getByLabelText("Search referrals"), { target: { value: "sam" } });
    expect(screen.getAllByRole("row")).toHaveLength(2);
    expect(screen.getByRole("link", { name: "Ada Lovelace" })).toBeTruthy();
  });

  it("lists the open roles for an employee, with the public post to read and a referral that starts on that role", async () => {
    vi.spyOn(api, "me").mockResolvedValue({ org_id: "org", user_id: "u", role: "limited", email: "e@example.test", full_name: "Erin" } as Awaited<ReturnType<typeof api.me>>);
    vi.spyOn(api, "organizations").mockResolvedValue([{ org_id: "org", org_name: "Dev Co", org_slug: "dev" }] as Awaited<ReturnType<typeof api.organizations>>);
    vi.spyOn(referrals, "mine").mockResolvedValue([]);
    vi.spyOn(referrals, "jobs").mockResolvedValue([
      job,
      { ...job, job_id: "quiet", title: "Chief of Staff", reference: "COS-1", department: null, is_remote: false, locations: [], is_published: false },
    ]);
    render(<AuthProvider><MemoryRouter initialEntries={["/referrals?tab=roles"]}><ReferralsPage canReview={false} /></MemoryRouter></AuthProvider>);

    const list = await screen.findByRole("list", { name: "Open roles" });
    const [engineer, quiet] = within(list).getAllByRole("listitem");
    expect(within(engineer!).getByText("Platform · Bengaluru, Remote · Full time")).toBeTruthy();
    expect(within(engineer!).getByText(/^ENG-1 · Open since/)).toBeTruthy();
    const post = await within(engineer!).findByRole("link", { name: /^Read the post/ });
    expect(post.getAttribute("href")).toMatch(/\/careers\/dev\/jobs\/job$/);
    // A role with no public post offers nothing to share.
    expect(within(quiet!).queryByRole("link")).toBeNull();
    expect(within(quiet!).queryByRole("button", { name: /^Copy link/ })).toBeNull();

    fireEvent.click(within(quiet!).getByRole("button", { name: /^Refer someone/ }));
    await screen.findByRole("form", { name: "Refer someone" });
    expect((screen.getByLabelText("Role") as HTMLSelectElement).value).toBe("quiet");
    expect(screen.queryByRole("button", { name: "Referred to your roles" })).toBeNull();
  });
});
