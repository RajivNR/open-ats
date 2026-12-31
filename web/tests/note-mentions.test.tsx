import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";
import * as client from "../src/api/client";
import { automation } from "../src/api/automation";
import {
  NoteComposer, NoteText, insertMention, matchPeople, mentionQuery, noteParts, stillMentioned,
} from "../src/components/Notes";
import { Dashboard, overviewApi, type WorkspaceOverview } from "../src/pages/Dashboard";

vi.mock("../src/auth", () => ({
  useAuth: () => ({ identity: { user_id: "me", role: "recruiter", org_id: "org", email: "me@example.test", full_name: "Me" } }),
}));

const riley: client.Mentionable = { user_id: "riley", full_name: "Riley Recruiter", email: "riley@example.test", role: "recruiter" };
const hana: client.Mentionable = { user_id: "hana", full_name: "Hana Manager", email: "hana@example.test", role: "hiring_manager" };
const ruth: client.Mentionable = { user_id: "ruth", full_name: "Ruth Owen", email: "r.owen@example.test", role: "admin" };

describe("writing a mention", () => {
  it("finds the name being typed after an @, and not inside an email address", () => {
    expect(mentionQuery("@ri", 3)).toEqual({ start: 0, query: "ri" });
    expect(mentionQuery("Ask @Riley Rec", 14)).toEqual({ start: 4, query: "Riley Rec" });
    expect(mentionQuery("mail ada@example", 16)).toBeNull();
    expect(mentionQuery("@ri\nmore", 8)).toBeNull();
    expect(mentionQuery("@one two three four", 19)).toBeNull();
    expect(mentionQuery("no mention", 10)).toBeNull();
  });

  it("puts the chosen name in place of what was typed", () => {
    expect(insertMention("Ask @ri today", { start: 4, query: "ri" }, "Riley Recruiter")).toEqual({
      text: "Ask @Riley Recruiter  today", caret: 21,
    });
  });

  it("offers people by any word of their name or their email", () => {
    expect(matchPeople([riley, hana, ruth], "r").map((p) => p.user_id)).toEqual(["riley", "ruth"]);
    expect(matchPeople([riley, hana, ruth], "man").map((p) => p.user_id)).toEqual(["hana"]);
    expect(matchPeople([riley, hana, ruth], "r.ow").map((p) => p.user_id)).toEqual(["ruth"]);
  });

  it("sends only the people the note still names", () => {
    expect(stillMentioned("Thanks @Hana Manager", [riley, hana])).toEqual(["hana"]);
  });

  it("marks the names a note mentions", () => {
    expect(noteParts("@Riley Recruiter and @Riley can call", [{ full_name: "Riley Recruiter" }])).toEqual([
      { text: "@Riley Recruiter", mention: true }, { text: " and @Riley can call", mention: false },
    ]);
    const { container } = render(<NoteText note={{ body_md: "Ask @Hana Manager.", mentions: [{ user_id: "hana", full_name: "Hana Manager" }] }} />);
    expect(container.querySelector(".mention")?.textContent).toBe("@Hana Manager");
  });
});

describe("the note box", () => {
  beforeEach(() => {
    vi.spyOn(client.api, "mentionable").mockResolvedValue([riley, hana]);
  });

  it("offers colleagues after @, takes one by keyboard and sends them with the note", async () => {
    const add = vi.spyOn(client.api, "addNote").mockResolvedValue({} as client.NoteRow);
    const onAdded = vi.fn().mockResolvedValue(undefined);
    render(<NoteComposer candidateId="c1" onAdded={onAdded} />);
    const box = screen.getByLabelText("New note") as HTMLTextAreaElement;

    fireEvent.change(box, { target: { value: "Can @h", selectionStart: 6 } });
    const list = await screen.findByRole("listbox", { name: "People to mention" });
    expect(within(list).getAllByRole("option").map((o) => o.textContent)).toEqual(["Hana ManagerHiring manager"]);
    expect(box.getAttribute("aria-activedescendant")).toBe(within(list).getByRole("option").id);
    fireEvent.keyDown(box, { key: "Enter" });
    expect(box.value).toBe("Can @Hana Manager ");
    expect(screen.queryByRole("listbox")).toBeNull();
    expect(screen.getByText(/Hana Manager will be told on their Overview/)).toBeTruthy();

    fireEvent.change(box, { target: { value: "Can @Hana Manager call her?", selectionStart: 27 } });
    fireEvent.click(screen.getByRole("button", { name: "Add note" }));
    await waitFor(() => expect(add).toHaveBeenCalledWith("c1", {
      body_md: "Can @Hana Manager call her?", visibility: "team", mentions: ["hana"],
    }));
    expect(onAdded).toHaveBeenCalled();
    expect(box.value).toBe("");
  });

  it("will not keep a note to the people mentioned when it mentions nobody", async () => {
    const add = vi.spyOn(client.api, "addNote");
    render(<NoteComposer candidateId="c1" onAdded={vi.fn()} />);
    fireEvent.change(screen.getByLabelText("New note"), { target: { value: "Between us", selectionStart: 10 } });
    fireEvent.change(screen.getByLabelText("Who can see it"), { target: { value: "restricted" } });
    fireEvent.click(screen.getByRole("button", { name: "Add note" }));
    expect(await screen.findByText("Mention someone with @, or choose who else can see this note.")).toBeTruthy();
    expect(add).not.toHaveBeenCalled();
  });

  it("chooses with the mouse, and closes on Escape", async () => {
    render(<NoteComposer candidateId="c1" onAdded={vi.fn()} />);
    const box = screen.getByLabelText("New note") as HTMLTextAreaElement;
    fireEvent.change(box, { target: { value: "@", selectionStart: 1 } });
    fireEvent.keyDown(box, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("listbox")).toBeNull());
    fireEvent.change(box, { target: { value: "@r", selectionStart: 2 } });
    fireEvent.mouseDown(await screen.findByRole("option", { name: /Riley Recruiter/ }));
    expect(box.value).toBe("@Riley Recruiter ");
  });
});

describe("mentions on the Overview", () => {
  const overview = (): WorkspaceOverview => ({
    stalled_after_days: 7,
    this_week: { applications: 0, applications_previous: 0, interviews_upcoming: 0, waiting: 0, hires_this_month: 0, offers_out: 0 },
    upcoming: [], upcoming_total: 0, feedback_due: [], feedback_due_total: 0, waiting: [], waiting_total: 0,
    mentions: [{ note_id: "n1", candidate_id: "c9", candidate_name: "Ada Lovelace", author_name: "Riley Recruiter",
      excerpt: "@Me can you call her?", created_at: new Date().toISOString() }],
    mentions_total: 3,
  });

  beforeEach(() => {
    vi.spyOn(client.api, "jobs").mockResolvedValue([]);
    vi.spyOn(client.api, "searchCandidates").mockResolvedValue({ query: "", total: 0, limit: 4, offset: 0, hits: [] });
    vi.spyOn(automation, "followUps").mockResolvedValue([]);
    vi.spyOn(client, "request").mockResolvedValue([] as never);
  });

  it("lists notes that mention you, each linked to the candidate's notes", async () => {
    vi.spyOn(overviewApi, "load").mockResolvedValue(overview());
    render(<MemoryRouter><Dashboard /></MemoryRouter>);
    const group = (await screen.findByRole("heading", { name: /Mentioned you/ })).closest(".attention-group")!;
    expect(within(group as HTMLElement).getByText("Riley Recruiter · Ada Lovelace")).toBeTruthy();
    expect(within(group as HTMLElement).getByRole("link", { name: "Read note" }).getAttribute("href")).toBe("/candidates/c9?tab=notes");
    expect(within(group as HTMLElement).getByText("and 2 more in the last two weeks")).toBeTruthy();
    const attention = screen.getByRole("heading", { name: "Needs your attention" }).closest("section")!;
    expect(within(attention).queryByText("Nothing waiting here")).toBeNull();
  });
});
