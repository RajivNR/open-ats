import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { sourcesApi, type BoardFeed, type JobBoards, type TrackingLink, type TrackingLinks as Links } from "../src/api/sources";
import { arrivalFor, arrivalFrom, noteArrival } from "../src/careersArrival";
import { JobBoardFeeds } from "../src/components/JobBoardFeeds";
import { TrackingLinks } from "../src/components/TrackingLinks";

const link: TrackingLink = {
  id: "link-1", job_id: "job-1", label: "LinkedIn post, October", source_id: "src-li", source: "LinkedIn",
  campaign: "autumn", url: "https://ats.example.test/careers/acme/jobs/job-1?src=abcdefghjk", visits: 12,
  applications: 3, hires: 1, created_at: "2026-10-01T09:00:00Z", created_by: "Dev", retired_at: null,
};
const links = (rows: TrackingLink[], canManage = true): Links => ({
  links: rows, can_manage: canManage,
  sources: [{ id: "src-site", name: "Careers site" }, { id: "src-ref", name: "Employee referral" }],
});

function setLocation(path: string) {
  window.history.replaceState(null, "", path);
}

beforeEach(() => {
  vi.restoreAllMocks();
  window.sessionStorage.clear();
  setLocation("/");
});

describe("noting how a visitor arrived", () => {
  it("reads a tracking link, campaign tags and the referring host, and nothing else", () => {
    expect(arrivalFrom("?src=abcdefghjk&utm_source=linkedin&utm_campaign=autumn&q=engineer",
      "https://www.linkedin.com/feed/update/123?x=1", "ats.example.test")).toEqual({
      link: "abcdefghjk", utm_source: "linkedin", utm_campaign: "autumn", referrer_host: "www.linkedin.com",
    });
    // A malformed code is ignored, and a click from our own site is not a referrer.
    expect(arrivalFrom("?src=no!", "https://ats.example.test/careers/acme", "ats.example.test")).toBeNull();
    expect(arrivalFrom("", "not a url", "ats.example.test")).toBeNull();
  });

  it("keeps the arrival for the visit, counts a link once, and lets a newer link replace it", () => {
    const visit = vi.spyOn(sourcesApi, "visit").mockResolvedValue(undefined);
    setLocation("/careers/acme?src=abcdefghjk&utm_source=linkedin");
    noteArrival("acme");
    noteArrival("acme");
    expect(visit).toHaveBeenCalledTimes(1);
    expect(visit).toHaveBeenCalledWith("acme", "abcdefghjk");

    // Moving on to a job page keeps what was noted on arrival.
    setLocation("/careers/acme/jobs/job-1");
    noteArrival("acme");
    expect(arrivalFor("acme")).toEqual({ link: "abcdefghjk", utm_source: "linkedin" });

    setLocation("/careers/acme/jobs/job-1?utm_source=newsletter");
    noteArrival("acme");
    expect(arrivalFor("acme")).toEqual({ utm_source: "newsletter" });
    expect(arrivalFor("other-org")).toBeUndefined();
  });
});

describe("tracking links", () => {
  it("lists a job's links with what each brought, and copies one", async () => {
    vi.spyOn(sourcesApi, "links").mockResolvedValue(links([link]));
    const write = vi.fn().mockResolvedValue(undefined);
    Object.assign(navigator, { clipboard: { writeText: write } });
    render(<TrackingLinks jobId="job-1" />);
    const row = (await screen.findByText("LinkedIn post, October")).closest("li")!;
    expect(row.textContent).toContain("LinkedIn · autumn");
    const counts = within(row).getAllByRole("definition").map((cell) => cell.textContent);
    expect(counts).toEqual(["12", "3", "1"]);
    fireEvent.click(within(row).getByRole("button", { name: "Copy link" }));
    expect(write).toHaveBeenCalledWith(link.url);
    expect(await within(row).findByRole("button", { name: "Copied" })).toBeTruthy();
  });

  it("makes a link for a board the organization has no source for yet", async () => {
    vi.spyOn(sourcesApi, "links").mockResolvedValue(links([]));
    const make = vi.spyOn(sourcesApi, "makeLink").mockResolvedValue(links([link]));
    render(<TrackingLinks jobId="job-1" live={false} />);
    expect(await screen.findByText(/not on the careers site yet/)).toBeTruthy();
    fireEvent.click(await screen.findByRole("button", { name: "New link" }));
    const form = screen.getByRole("form", { name: "New tracking link" });
    const where = within(form).getByLabelText("Where it will be shared") as HTMLSelectElement;
    expect([...where.options].map((option) => option.textContent)).toEqual(
      ["LinkedIn", "Indeed", "Glassdoor", "Careers site", "Employee referral"]);
    fireEvent.change(within(form).getByLabelText("Name"), { target: { value: " LinkedIn post, October " } });
    fireEvent.change(within(form).getByLabelText("Campaign (optional)"), { target: { value: "autumn" } });
    fireEvent.click(within(form).getByRole("button", { name: "Make link" }));
    await waitFor(() => expect(make).toHaveBeenCalledWith({
      job_id: "job-1", label: "LinkedIn post, October", campaign: "autumn", board: "linkedin",
    }));
    expect(await screen.findByText("LinkedIn post, October")).toBeTruthy();
    expect(screen.queryByRole("form", { name: "New tracking link" })).toBeNull();
  });

  it("retires a link, and offers no changes to someone who cannot manage them", async () => {
    const list = vi.spyOn(sourcesApi, "links").mockResolvedValue(links([link]));
    const change = vi.spyOn(sourcesApi, "changeLink").mockResolvedValue(links([]));
    const { unmount } = render(<TrackingLinks jobId="job-1" />);
    fireEvent.click(await screen.findByRole("button", { name: "Retire LinkedIn post, October" }));
    await waitFor(() => expect(change).toHaveBeenCalledWith("link-1", { retired: true }));
    await waitFor(() => expect(list).toHaveBeenCalledTimes(2));
    unmount();

    list.mockResolvedValue(links([link], false));
    render(<TrackingLinks jobId={null} />);
    expect(await screen.findByRole("heading", { name: "Links to your careers site" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "New link" })).toBeNull();
    expect(screen.queryByRole("button", { name: /^Retire/ })).toBeNull();
  });
});

const indeed: BoardFeed = {
  board: "indeed", enabled: false, contact_email: null, linkedin_company_id: null,
  feed_url: "https://ats.example.test/api/careers/acme/feeds/indeed.xml", included: 3,
  skipped: [{ job_id: "job-9", title: "Remote Designer", reason: "It has no place with a country." }], problem: null,
};
const linkedin: BoardFeed = {
  ...indeed, board: "linkedin", feed_url: "https://ats.example.test/api/careers/acme/feeds/linkedin.xml", skipped: [],
  problem: "LinkedIn accepts only https job addresses.",
};

describe("job board feeds", () => {
  it("shows what each feed holds and what it leaves out, and switches a feed on", async () => {
    vi.spyOn(sourcesApi, "jobBoards").mockResolvedValue({ boards: [indeed, linkedin] });
    const saved: JobBoards = { boards: [{ ...indeed, enabled: true, contact_email: "talent@acme.test" }, linkedin] };
    const change = vi.spyOn(sourcesApi, "changeFeed").mockResolvedValue(saved);
    render(<MemoryRouter><JobBoardFeeds defaultEmail="me@acme.test" /></MemoryRouter>);

    const card = await screen.findByRole("region", { name: "Indeed feed" });
    expect(within(card).getByText("Off")).toBeTruthy();
    expect(within(card).getByText(indeed.feed_url)).toBeTruthy();
    const left = within(card).getByRole("list", { name: "Left out of the Indeed feed" });
    expect(left.textContent).toBe("Remote Designer: It has no place with a country.");
    expect(within(left).getByRole("link").getAttribute("href")).toBe("/jobs/job-9/settings");

    const email = within(card).getByLabelText("Email Indeed contacts about these jobs") as HTMLInputElement;
    expect(email.value).toBe("me@acme.test");
    fireEvent.change(email, { target: { value: "talent@acme.test" } });
    fireEvent.click(within(card).getByLabelText("List our jobs on Indeed"));
    fireEvent.click(within(card).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(change).toHaveBeenCalledWith("indeed", { enabled: true, contact_email: "talent@acme.test" }));
    expect(await within(card).findByText("Your jobs are in the Indeed feed.")).toBeTruthy();
    expect(within(card).getByText("On")).toBeTruthy();

    const other = screen.getByRole("region", { name: "LinkedIn feed" });
    expect(within(other).getByText("LinkedIn accepts only https job addresses.")).toBeTruthy();
    expect(within(other).getByLabelText(/LinkedIn company id/)).toBeTruthy();
  });
});
