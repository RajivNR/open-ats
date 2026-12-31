import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, useLocation } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { api, type Profile, type SearchHit } from "../src/api/client";
import { CandidateTable } from "../src/components/CandidateTable";
import { PinnedViews, SavedWorkspaceViews } from "../src/components/WorkspaceViews";
import { ScreeningWorkspace } from "../src/components/ScreeningWorkspace";
import { useWorkspacePreference } from "../src/workspacePreferences";
import { browseListUrl, saveBrowse, useCandidateBrowse } from "../src/candidateBrowse";
import { Board } from "../src/pages/Board";

const auth = vi.hoisted(() => ({ user: "recruiter", org: "team" }));
vi.mock("../src/auth", () => ({ useAuth: () => ({ identity: { user_id: auth.user, org_id: auth.org, role: "recruiter" } }) }));
// Decision behaviour is exercised by candidate-profile and hiring-journey tests.
vi.mock("../src/components/ApplicationWorkflows", () => ({ ApplicationWorkflows: ({ profile }: { profile: Profile }) =>
  <output data-testid="selected-decision">{profile.applications.map(a => a.application_id).join(",")}</output> }));

const hit = (id: string, name: string): SearchHit => ({ candidate_id: id, name, email: `${id}@example.test`, current_title: "Engineer", current_company: "Example", headline: null,
  city: "London", skills: ["Python"], active_applications: 1, last_activity_at: null, unreviewed: 0, rank: 0 });
const profile = {
  can_edit: true, can_message: true,
  candidate: { id: "person" },
  documents: [{ id: "resume", filename: "resume.pdf", kind: "resume", mime_type: "application/pdf" }, { id: "letter", filename: "letter.docx", kind: "other", mime_type: "application/vnd.openxmlformats-officedocument.wordprocessingml.document" }],
  applications: [{ application_id: "a1", job_id: "j1", job_title: "Engineer", stage_name: "Screen", status: "active", answers: [] },
    { application_id: "a2", job_id: "j2", job_title: "Designer", stage_name: "Review", status: "active", answers: [] }],
} as unknown as Profile;

beforeEach(() => { localStorage.clear(); sessionStorage.clear(); auth.user = "recruiter"; auth.org = "team"; });

describe("screening context", () => {
  it("previews a CV alongside only the selected job's decisions and keeps selection in the address", () => {
    function Address() { return <output data-testid="address">{useLocation().search}</output>; }
    render(<MemoryRouter initialEntries={["/candidates/person?tab=screening&job=j2"]}>
      <ScreeningWorkspace profile={profile} onChanged={vi.fn()} /><Address />
    </MemoryRouter>);
    expect(screen.getByTestId("selected-decision").textContent).toBe("a2");
    expect(screen.getByTitle("Review resume.pdf").getAttribute("src")).toContain("inline=true");
    fireEvent.change(screen.getByLabelText("Application"), { target: { value: "a1" } });
    expect(screen.getByTestId("selected-decision").textContent).toBe("a1");
    expect(screen.getByTestId("address").textContent).toContain("job=j1");
    fireEvent.change(screen.getByLabelText("Review document"), { target: { value: "letter" } });
    expect(screen.queryByTitle("Review resume.pdf")).toBeNull();
    expect(screen.getByText(/Download this document to read it/)).toBeTruthy();
  });

  it("explains absent documents and applications without presenting a decision", () => {
    render(<MemoryRouter><ScreeningWorkspace profile={{ ...profile, documents: [], applications: [] }} onChanged={vi.fn()} /></MemoryRouter>);
    expect(screen.getByText(/No document to preview/)).toBeTruthy();
    expect(screen.getByText(/no application to review/)).toBeTruthy();
    expect(screen.queryByTestId("selected-decision")).toBeNull();
  });

  it("returns to the candidate's page and sorts newly fetched review pages consistently", async () => {
    saveBrowse({ q: "Python", unreviewed: false, total: 30, start: 0, ids: Array.from({ length: 25 }, (_, i) => String(i)), pageOrder: "name" });
    vi.spyOn(api, "searchCandidates").mockResolvedValue({ query: "Python", total: 30, offset: 25, limit: 25, hits: [hit("z", "Zoe"), hit("a", "Ada")] });
    function Queue() {
      const browse = useCandidateBrowse("24");
      return <button onClick={() => void browse.next().then(id => { document.body.dataset.nextCandidate = id!; })}>Next page</button>;
    }
    render(<Queue />);
    fireEvent.click(screen.getByRole("button", { name: "Next page" }));
    await waitFor(() => expect(document.body.dataset.nextCandidate).toBe("a"));
    expect(browseListUrl({ q: "Python", unreviewed: false, total: 60, start: 0, ids: [] }, 28)).toBe("/candidates?q=Python&offset=25");
  });
});

describe("configurable candidate table", () => {
  it("keeps column choices on remount and selects the correct person", () => {
    const select = vi.fn();
    const props = { hits: [hit("ada", "Ada")], canSelect: true, selected: new Map<string, string>(), onSelect: select, busy: false, order: "name" as const };
    const first = render(<MemoryRouter><CandidateTable {...props} /></MemoryRouter>);
    fireEvent.click(screen.getByText("Columns", { selector: "summary" }));
    fireEvent.click(screen.getByLabelText("Email"));
    fireEvent.click(screen.getByLabelText("Tick Ada"));
    expect(select).toHaveBeenCalledWith([props.hits[0]], true);
    first.unmount();
    render(<MemoryRouter><CandidateTable {...props} /></MemoryRouter>);
    expect(screen.getByRole("columnheader", { name: "Email" })).toBeTruthy();
    expect(screen.getByRole("columnheader", { name: "Candidate" }).getAttribute("aria-sort")).toBe("ascending");
    expect(screen.getByRole("link", { name: "Ada" }).getAttribute("href")).toBe("/candidates/ada");
  });

  it("does not offer bulk selection to a viewer", () => {
    render(<MemoryRouter><CandidateTable hits={[hit("ada", "Ada")]} canSelect={false} selected={new Map()} onSelect={vi.fn()} busy={false} order="relevance" /></MemoryRouter>);
    expect(within(screen.getByRole("table")).queryByRole("checkbox")).toBeNull();
  });
});

describe("workspace preferences", () => {
  it("reads pipeline filters from the URL and clears them together", async () => {
    const board = vi.spyOn(api, "board").mockResolvedValue({ job_id: "job", columns: [], cards: [], can_manage: false } as never);
    function Address() { return <output data-testid="pipeline-address">{useLocation().search}</output>; }
    render(<MemoryRouter initialEntries={["/jobs/job?board_q=Ada&board_waiting=true"]}><Board jobId="job" /><Address /></MemoryRouter>);
    await waitFor(() => expect(board).toHaveBeenLastCalledWith("job", expect.objectContaining({ query: "Ada", waiting_only: true })));
    expect((await screen.findByLabelText("Find a candidate") as HTMLInputElement).value).toBe("Ada");
    fireEvent.click(screen.getByRole("button", { name: "Clear filters" }));
    await waitFor(() => expect(board).toHaveBeenLastCalledWith("job"));
    expect(screen.getByTestId("pipeline-address").textContent).toBe("");
  });

  function Preference() {
    const [value, setValue] = useWorkspacePreference("test", "default", (v): v is string => typeof v === "string");
    return <button onClick={() => setValue("personal")}>{value}</button>;
  }
  it("isolates preferences across both users and organizations", () => {
    const view = render(<Preference />);
    fireEvent.click(screen.getByRole("button", { name: "default" }));
    auth.user = "someone-else"; view.rerender(<Preference />);
    expect(screen.getByRole("button").textContent).toBe("default");
    auth.user = "recruiter"; auth.org = "another-team"; view.rerender(<Preference />);
    expect(screen.getByRole("button").textContent).toBe("default");
    auth.org = "team"; view.rerender(<Preference />);
    expect(screen.getByRole("button").textContent).toBe("personal");
  });
  it("still changes the view when browser storage writes fail", () => {
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new Error("quota"); });
    render(<Preference />);
    fireEvent.click(screen.getByRole("button", { name: "default" }));
    expect(screen.getByRole("button").textContent).toBe("personal");
  });
  it("pins the current filters and updates navigation immediately", () => {
    render(<MemoryRouter initialEntries={["/jobs?status=open&q=Engineer&sort=attention"]}>
      <SavedWorkspaceViews scope="jobs" /><PinnedViews sidebar />
    </MemoryRouter>);
    fireEvent.click(screen.getByRole("button", { name: "Pin this view" }));
    fireEvent.change(screen.getByLabelText("View name"), { target: { value: "Engineering jobs" } });
    fireEvent.click(screen.getByRole("button", { name: "Pin view" }));
    const navigation = screen.getByRole("navigation", { name: "Pinned views" });
    expect(within(navigation).getByRole("link").getAttribute("href")).toBe("/jobs?status=open&q=Engineer&sort=attention");
    fireEvent.click(screen.getByRole("button", { name: "Unpin Engineering jobs" }));
    expect(screen.queryByRole("navigation", { name: "Pinned views" })).toBeNull();
  });
  it("ignores malformed preferences and external pinned destinations", () => {
    localStorage.setItem("ats.ui.team.recruiter.pinned-views", JSON.stringify([{ name: "Bad link", scope: "jobs", href: "https://example.test" }]));
    render(<MemoryRouter><PinnedViews /></MemoryRouter>);
    expect(screen.queryByRole("link")).toBeNull();
  });
});
