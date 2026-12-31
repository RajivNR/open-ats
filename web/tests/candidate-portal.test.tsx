import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import * as client from "../src/api/client";
import { ApiError } from "../src/api/client";
import {
  DocumentRequestsCard, PortalHome, PortalLinkButton, PortalLinkExchange, PortalSignIn,
  documentRequests, noticeText, portalApi, type Overview,
} from "../src/components/CandidatePortal";

const overview: Overview = {
  email: "ada@example.test", organization_name: "Acme", name: "Ada Lovelace",
  applications: [
    { application_id: "a1", job_title: "Platform Engineer", applied_at: "2026-09-01T09:00:00Z", status: "Offer made", can_withdraw: true },
    { application_id: "a2", job_title: "Data Engineer", applied_at: "2026-08-01T09:00:00Z", status: "Not progressing", can_withdraw: false },
  ],
  interviews: [{
    interview_id: "i1", job_title: "Platform Engineer", title: "Technical interview", kind: "technical", starts_at: "2026-09-20T10:00:00Z",
    ends_at: "2026-09-20T11:00:00Z", timezone: "Europe/London", location: null, video_url: "https://meet.example.test/abc",
    can_choose_time: false, reschedule_asked_at: null,
  }],
  offers: [{ letter_id: "l1", job_title: "Platform Engineer", status: "sent", sent_at: "2026-09-14T09:00:00Z", expires_at: "2026-10-14T09:00:00Z", signed_at: null, declined_at: null }],
  keep_on_file: false,
  data_requests: [{ kind: "access", status: "received", received_at: "2026-09-10T09:00:00Z", due_at: "2026-10-10T09:00:00Z" }],
  withdrawal_reasons: [
    { id: "timing", label: "Timing or availability", requires_note: false },
    { id: "other", label: "Other", requires_note: true },
  ],
  document_requests: [{
    request_id: "d1", label: "Right to work", note: "A passport page is fine.", kind: "right_to_work",
    job_title: "Platform Engineer", requested_at: "2026-09-15T09:00:00Z", due_at: null,
  }],
  documents: [],
  messages: [],
  can_write: true,
};

afterEach(() => { window.location.hash = ""; });

describe("getting into the portal", () => {
  it("asks for a link and says the same thing whoever asks", async () => {
    vi.spyOn(portalApi, "organization").mockResolvedValue({ name: "Acme" });
    const requestLink = vi.spyOn(portalApi, "requestLink").mockResolvedValue({ message: "If that address has applied to us, we have emailed it a link." });
    render(<MemoryRouter initialEntries={["/careers/acme/portal"]}><Routes><Route path="/careers/:slug/portal" element={<PortalSignIn />} /></Routes></MemoryRouter>);

    expect(await screen.findByText(/applied with to Acme/)).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Email"), { target: { value: "ada@example.test" } });
    fireEvent.click(screen.getByRole("button", { name: "Email me a link" }));
    await waitFor(() => expect(requestLink).toHaveBeenCalledWith("acme", "ada@example.test"));
    expect((await screen.findByRole("status")).textContent).toContain("If that address has applied to us");
  });

  it("exchanges the emailed link, removes it from the address and opens the portal", async () => {
    window.location.hash = "#emailed-token";
    const replace = vi.spyOn(window.history, "replaceState");
    const start = vi.spyOn(portalApi, "startSession").mockResolvedValue(overview);
    vi.spyOn(portalApi, "me").mockResolvedValue(overview);
    render(
      <MemoryRouter initialEntries={["/portal/sign-in"]}>
        <Routes>
          <Route path="/portal/sign-in" element={<PortalLinkExchange />} />
          <Route path="/portal" element={<PortalHome />} />
        </Routes>
      </MemoryRouter>,
    );
    await waitFor(() => expect(start).toHaveBeenCalledWith("emailed-token"));
    expect(replace).toHaveBeenCalled();
    expect(await screen.findByRole("heading", { name: "Hello, Ada" })).toBeTruthy();
  });

  it("explains a link that no longer works", async () => {
    window.location.hash = "#used-token";
    vi.spyOn(portalApi, "startSession").mockRejectedValue(new ApiError(401, "This sign-in link has expired or was already used. Ask for a new one."));
    render(<MemoryRouter><PortalLinkExchange /></MemoryRouter>);
    expect((await screen.findByRole("alert")).textContent).toContain("expired or was already used");
  });
});

describe("the candidate's view", () => {
  it("shows statuses, interviews, offers waiting and open data requests", async () => {
    vi.spyOn(portalApi, "me").mockResolvedValue(overview);
    render(<MemoryRouter><PortalHome /></MemoryRouter>);

    const applications = await screen.findByRole("region", { name: "Applications" });
    expect(within(applications).getByText("Offer made")).toBeTruthy();
    expect(within(applications).getByText("Not progressing")).toBeTruthy();
    expect(within(applications).getAllByRole("button", { name: "Withdraw" })).toHaveLength(1);
    const interviews = screen.getByRole("region", { name: "Upcoming interviews" });
    expect(within(interviews).getByRole("link", { name: "Join video call" }).getAttribute("href")).toBe("https://meet.example.test/abc");
    expect(within(screen.getByRole("region", { name: "Offers" })).getByRole("button", { name: "Read and sign" })).toBeTruthy();
    const data = screen.getByRole("region", { name: "Your data" });
    expect((within(data).getByRole("button", { name: "Request a copy of my data" }) as HTMLButtonElement).disabled).toBe(true);
    expect(within(data).getByText(/Copy of your data: requested/)).toBeTruthy();
  });

  it("withdraws an application with a reason", async () => {
    vi.spyOn(portalApi, "me").mockResolvedValue(overview);
    const withdraw = vi.spyOn(portalApi, "withdraw").mockResolvedValue({
      ...overview,
      applications: [{ ...overview.applications[0]!, status: "Withdrawn", can_withdraw: false }, overview.applications[1]!],
    });
    render(<MemoryRouter><PortalHome /></MemoryRouter>);

    fireEvent.click(await screen.findByRole("button", { name: "Withdraw" }));
    const form = screen.getByRole("form", { name: "Withdraw from Platform Engineer" });
    fireEvent.change(within(form).getByLabelText("Why are you withdrawing?"), { target: { value: "timing" } });
    fireEvent.click(within(form).getByRole("button", { name: "Withdraw application" }));
    await waitFor(() => expect(withdraw).toHaveBeenCalledWith("a1", "timing", ""));
    expect((await screen.findByRole("status")).textContent).toBe("Your application has been withdrawn.");
    expect(screen.getByText("Withdrawn")).toBeTruthy();
  });

  it("opens an offer letter in the portal", async () => {
    vi.spyOn(portalApi, "me").mockResolvedValue(overview);
    const letter = JSON.stringify({
      organization_name: "Acme", candidate_name: "Ada Lovelace", job_title: "Platform Engineer", body: "Dear Ada,",
      status: "sent", document_sha256: "a".repeat(64), expires_at: "2026-10-14T09:00:00Z",
      terms: { base_salary: "85000", currency: "GBP", pay_interval: "year", bonus: null, equity: null, start_date: null },
      signed_at: null, signer_name: null, declined_at: null, decline_reasons: [],
    });
    // The portal also asks whether references are wanted; none are.
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (url) => new Response(
      String(url) === "/api/portal/references" ? "[]" : letter,
      { status: 200, headers: { "Content-Type": "application/json" } }));
    render(<MemoryRouter><PortalHome /></MemoryRouter>);

    fireEvent.click(await screen.findByRole("button", { name: "Read and sign" }));
    expect(await screen.findByRole("heading", { name: "Your offer for Platform Engineer" })).toBeTruthy();
    expect(fetchMock.mock.calls.map((call) => String(call[0]))).toContain("/api/portal/offers/l1/view");
    expect(screen.getByText(/You can sign until/)).toBeTruthy();
  });

  it("asks before sending a request to delete everything", async () => {
    vi.spyOn(portalApi, "me").mockResolvedValue(overview);
    const ask = vi.spyOn(portalApi, "requestData").mockResolvedValue(overview);
    render(<MemoryRouter><PortalHome /></MemoryRouter>);
    const data = await screen.findByRole("region", { name: "Your data" });
    fireEvent.click(within(data).getByRole("button", { name: "Ask us to delete my data" }));
    expect(ask).not.toHaveBeenCalled();
    const confirm = within(data).getByRole("group", { name: "Confirm deleting your data" });
    fireEvent.click(within(confirm).getByRole("button", { name: "Keep my data" }));
    expect(within(data).queryByRole("group", { name: "Confirm deleting your data" })).toBeNull();
    fireEvent.click(within(data).getByRole("button", { name: "Ask us to delete my data" }));
    fireEvent.click(within(data).getByRole("button", { name: "Yes, delete my data" }));
    await waitFor(() => expect(ask).toHaveBeenCalledWith("erasure"));
    expect(await screen.findByText("We have your request to delete your data.")).toBeTruthy();
  });

  it("says when the session has ended", async () => {
    vi.spyOn(portalApi, "me").mockRejectedValue(new ApiError(401, "Sign in to the candidate portal again."));
    render(<MemoryRouter><PortalHome /></MemoryRouter>);
    expect(await screen.findByText(/Your session has ended/)).toBeTruthy();
  });
});

describe("the team's portal link", () => {
  it("shows a full address to share", async () => {
    vi.spyOn(portalApi, "teamLink").mockResolvedValue({ url: "/portal/sign-in#team-token", email: "ada@example.test", expires_at: "2026-09-17T09:00:00Z" });
    render(<PortalLinkButton candidateId="c1" />);
    fireEvent.click(screen.getByRole("button", { name: "Candidate portal link" }));
    const status = await screen.findByRole("status");
    expect(status.textContent).toContain("Share this with ada@example.test.");
    expect(within(status).getByText(`${window.location.origin}/portal/sign-in#team-token`)).toBeTruthy();
  });

  it("emails the link to the candidate instead", async () => {
    const emailLink = vi.spyOn(portalApi, "emailTeamLink").mockResolvedValue({ email: "ada@example.test", expires_at: "2026-09-17T09:00:00Z" });
    render(<PortalLinkButton candidateId="c1" />);
    fireEvent.click(screen.getByRole("button", { name: "Email portal link" }));
    await waitFor(() => expect(emailLink).toHaveBeenCalledWith("c1"));
    expect((await screen.findByRole("status")).textContent).toContain("Emailed a sign-in link to ada@example.test.");
    expect(screen.queryByRole("button", { name: "Email portal link" })).toBeNull();
  });
});

describe("sending things in", () => {
  it("sends the document that was asked for", async () => {
    vi.spyOn(portalApi, "me").mockResolvedValue(overview);
    const upload = vi.spyOn(portalApi, "uploadDocument").mockResolvedValue({
      ...overview, document_requests: [],
      documents: [{ filename: "passport.pdf", kind: "right_to_work", uploaded_at: "2026-09-16T09:00:00Z" }],
    });
    render(<MemoryRouter><PortalHome /></MemoryRouter>);

    const documents = await screen.findByRole("region", { name: "Documents" });
    expect(within(documents).getByText("Right to work")).toBeTruthy();
    expect(within(documents).getByText(/A passport page is fine/)).toBeTruthy();
    const file = new File(["%PDF-1.7"], "passport.pdf", { type: "application/pdf" });
    fireEvent.change(within(documents).getByLabelText("Send Right to work"), { target: { files: [file] } });
    await waitFor(() => expect(upload).toHaveBeenCalledWith(file, "d1", null));
    expect((await screen.findByRole("status")).textContent).toBe("We have passport.pdf. Thank you.");
    expect(screen.getByText("passport.pdf")).toBeTruthy();
  });

  it("offers something unasked, under a kind the candidate chooses", async () => {
    vi.spyOn(portalApi, "me").mockResolvedValue({ ...overview, document_requests: [] });
    const upload = vi.spyOn(portalApi, "uploadDocument").mockResolvedValue(overview);
    render(<MemoryRouter><PortalHome /></MemoryRouter>);

    const documents = await screen.findByRole("region", { name: "Documents" });
    expect(within(documents).getByText("Nothing is outstanding.")).toBeTruthy();
    fireEvent.click(within(documents).getByRole("button", { name: "Send us something else" }));
    fireEvent.change(within(documents).getByLabelText("What is it?"), { target: { value: "portfolio" } });
    const file = new File(["%PDF-1.7"], "folio.pdf", { type: "application/pdf" });
    fireEvent.change(within(documents).getByLabelText("Send a document"), { target: { files: [file] } });
    await waitFor(() => expect(upload).toHaveBeenCalledWith(file, null, "portfolio"));
  });

  it("writes to the hiring team and shows the thread", async () => {
    vi.spyOn(portalApi, "me").mockResolvedValue({
      ...overview,
      messages: [{ direction: "outbound", subject: "Your application", body: "Thanks for applying.", job_title: "Platform Engineer", at: "2026-09-02T09:00:00Z" }],
    });
    const send = vi.spyOn(portalApi, "sendMessage").mockResolvedValue(overview);
    render(<MemoryRouter><PortalHome /></MemoryRouter>);

    const messages = await screen.findByRole("region", { name: "Messages" });
    expect(within(messages).getByText("Thanks for applying.")).toBeTruthy();
    fireEvent.click(within(messages).getByRole("button", { name: "Write to the hiring team" }));
    fireEvent.change(screen.getByLabelText("Your message"), { target: { value: "Could I start later?" } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    await waitFor(() => expect(send).toHaveBeenCalledWith("a1", "Could I start later?"));
    expect((await screen.findByRole("status")).textContent).toBe("Your message is with the team.");
  });
});

describe("moving an interview", () => {
  it("asks for a different time when self-scheduling was not offered", async () => {
    vi.spyOn(portalApi, "me").mockResolvedValue(overview);
    const ask = vi.spyOn(portalApi, "askReschedule").mockResolvedValue({
      ...overview,
      interviews: [{ ...overview.interviews[0]!, reschedule_asked_at: "2026-09-16T09:00:00Z" }],
    });
    render(<MemoryRouter><PortalHome /></MemoryRouter>);

    const interviews = await screen.findByRole("region", { name: "Upcoming interviews" });
    expect(within(interviews).queryByRole("button", { name: "Choose another time" })).toBeNull();
    fireEvent.click(within(interviews).getByRole("button", { name: "Ask for a different time" }));
    fireEvent.change(screen.getByLabelText("When would suit you better? (optional)"), { target: { value: "I am away that week." } });
    fireEvent.click(screen.getByRole("button", { name: "Send the request" }));
    await waitFor(() => expect(ask).toHaveBeenCalledWith("i1", "I am away that week."));
    expect((await screen.findByRole("status")).textContent).toBe("We have passed that on. Nothing has changed yet.");
    expect(screen.getByText(/You asked for a different time/)).toBeTruthy();
  });

  it("opens the scheduling page when the team offered one", async () => {
    vi.spyOn(portalApi, "me").mockResolvedValue({
      ...overview, interviews: [{ ...overview.interviews[0]!, can_choose_time: true }],
    });
    const link = vi.spyOn(portalApi, "schedulingLink").mockResolvedValue({ url: "/schedule/fresh-token" });
    render(
      <MemoryRouter initialEntries={["/portal"]}>
        <Routes>
          <Route path="/portal" element={<PortalHome />} />
          <Route path="/schedule/:token" element={<p>Pick a time</p>} />
        </Routes>
      </MemoryRouter>,
    );

    fireEvent.click(await screen.findByRole("button", { name: "Choose another time" }));
    await waitFor(() => expect(link).toHaveBeenCalledWith("i1"));
    expect(await screen.findByText("Pick a time")).toBeTruthy();
  });

  it("says so when the time can no longer be changed from here", async () => {
    vi.spyOn(portalApi, "me").mockResolvedValue({
      ...overview, interviews: [{ ...overview.interviews[0]!, can_choose_time: true }],
    });
    vi.spyOn(portalApi, "schedulingLink").mockRejectedValue(
      new ApiError(409, "This interview cannot be moved from here. Ask the team for a different time."));
    render(<MemoryRouter><PortalHome /></MemoryRouter>);

    fireEvent.click(await screen.findByRole("button", { name: "Choose another time" }));
    expect((await screen.findByRole("alert")).textContent).toContain("Ask the team for a different time");
  });
});

describe("documents the team asked for", () => {
  it("asks for one, and stops asking", async () => {
    const asked = {
      id: "d1", kind: "right_to_work", label: "Right to work", note: null, application_id: null,
      job_title: null, requested_by_name: "Rae", requested_at: "2026-09-15T09:00:00Z", due_at: null,
      fulfilled_at: null, cancelled_at: null, document_id: null, filename: null,
    };
    const list = vi.spyOn(documentRequests, "list").mockResolvedValue([]);
    const create = vi.spyOn(documentRequests, "create").mockResolvedValue([asked]);
    const cancel = vi.spyOn(documentRequests, "cancel").mockResolvedValue([{ ...asked, cancelled_at: "2026-09-16T09:00:00Z" }]);
    render(<DocumentRequestsCard candidateId="c1" />);

    await waitFor(() => expect(list).toHaveBeenCalledWith("c1"));
    expect(screen.getByText("Nothing asked for.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Ask for a document" }));
    fireEvent.change(screen.getByLabelText("What to ask for"), { target: { value: "right_to_work" } });
    fireEvent.click(screen.getByRole("button", { name: "Ask for it" }));
    // No label typed: the kind's own words stand in, rather than an empty ask.
    await waitFor(() => expect(create).toHaveBeenCalledWith("c1", "right_to_work", "Right to work", ""));
    expect(await screen.findByText("Right to work")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Stop asking" }));
    await waitFor(() => expect(cancel).toHaveBeenCalledWith("c1", "d1"));
    expect(screen.queryByRole("button", { name: "Stop asking" })).toBeNull();
  });

  it("says whether the candidate was emailed, and when mail is not set up", async () => {
    const asked = {
      id: "d1", kind: "right_to_work", label: "Right to work", note: null, application_id: null,
      job_title: null, requested_by_name: "Rae", requested_at: "2026-09-15T09:00:00Z", due_at: null,
      fulfilled_at: null, cancelled_at: null, document_id: null, filename: null,
      notice_status: "queued", notice_sent_at: null,
    };
    for (const [backend, said] of [
      ["smtp", "We have emailed them a link to their portal to send it."],
      ["disabled", "Saved. The email to them waits until email is set up; they can also see it in their portal."],
    ] as const) {
      vi.spyOn(client, "request").mockResolvedValue({ backend, incoming: "disabled" } as never);
      vi.spyOn(documentRequests, "list").mockResolvedValue([]);
      vi.spyOn(documentRequests, "create").mockResolvedValue([asked]);
      const { unmount } = render(<DocumentRequestsCard candidateId="c1" />);
      fireEvent.click(await screen.findByRole("button", { name: "Ask for a document" }));
      fireEvent.click(screen.getByRole("button", { name: "Ask for it" }));
      expect(await screen.findByText(said)).toBeTruthy();
      expect(screen.getByText("Email waiting to send")).toBeTruthy();
      expect(!!screen.queryByText(/Email is not set up on this workspace yet/)).toBe(backend === "disabled");
      unmount();
      vi.restoreAllMocks();
    }
    expect(noticeText({ notice_status: "sent", notice_sent_at: "2026-09-15T09:00:00Z" })).toMatch(/^Emailed /);
    expect(noticeText({ notice_status: null, notice_sent_at: null })).toBe("Not emailed: it waits in their portal");
  });

  it("stays out of the way of roles that cannot see it", async () => {
    vi.spyOn(documentRequests, "list").mockRejectedValue(new ApiError(403, "You cannot see this candidate."));
    const { container } = render(<DocumentRequestsCard candidateId="c1" />);
    await waitFor(() => expect(container.innerHTML).toBe(""));
  });
});
