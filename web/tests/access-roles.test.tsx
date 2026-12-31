import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { AccessRoleSettings, MemberAccessRole, accessRoles, describeAccessRole, type AccessRole } from "../src/components/AccessRoles";

const role: AccessRole = {
  id: "r1", name: "Engineering recruiter", description: null, base_role: "recruiter", can_view_eeo: false,
  scope_team_role: "recruiter", departments: [{ id: "d1", name: "Engineering" }], locations: [], members: 2, jobs: 4,
};
const departments = [{ id: "d1", name: "Engineering", is_active: true }, { id: "d2", name: "Sales", is_active: true }];
const locations = [{ id: "l1", name: "Bengaluru", is_active: true }];

beforeEach(() => vi.restoreAllMocks());

describe("custom roles", () => {
  it("describes a role's access in one line", () => {
    expect(describeAccessRole(role)).toBe("Recruiter account. Recruiter on every job in Engineering (4 now).");
    expect(describeAccessRole({ ...role, scope_team_role: null, departments: [], can_view_eeo: true }))
      .toBe("Recruiter account, sees equal opportunity totals. Only the jobs they are added to.");
  });

  it("creates a role scoped to departments and locations", async () => {
    vi.spyOn(accessRoles, "list").mockResolvedValue([]);
    const create = vi.spyOn(accessRoles, "create").mockResolvedValue({ ...role, name: "Bengaluru sales" });
    render(<AccessRoleSettings departments={departments} locations={locations} />);
    fireEvent.click(await screen.findByRole("button", { name: "Create a role" }));
    fireEvent.change(screen.getByLabelText("Role name *"), { target: { value: "Bengaluru sales" } });
    expect(screen.queryByText("Departments")).toBeNull();
    fireEvent.change(screen.getByLabelText("Job access"), { target: { value: "observer" } });
    fireEvent.click(screen.getByLabelText("Sales"));
    fireEvent.click(screen.getByLabelText("Bengaluru"));
    fireEvent.click(screen.getByRole("button", { name: "Save role" }));
    await waitFor(() => expect(create).toHaveBeenCalledWith(expect.objectContaining({
      name: "Bengaluru sales", base_role: "recruiter", scope_team_role: "observer", department_ids: ["d2"], location_ids: ["l1"],
    })));
    expect(await screen.findByText(/Bengaluru sales saved/)).toBeTruthy();
  });

  it("shows the department tree, and which departments a tick already covers", async () => {
    vi.spyOn(accessRoles, "list").mockResolvedValue([]);
    const nested = [
      { id: "eng", name: "Engineering", is_active: true, parent_id: null },
      { id: "plat", name: "Platform", is_active: true, parent_id: "eng" },
      { id: "db", name: "Databases", is_active: true, parent_id: "plat" },
      { id: "sales", name: "Sales", is_active: true, parent_id: null },
    ];
    render(<AccessRoleSettings departments={nested} locations={locations} />);
    fireEvent.click(await screen.findByRole("button", { name: "Create a role" }));
    fireEvent.change(screen.getByLabelText("Job access"), { target: { value: "recruiter" } });

    // Drawn as the tree it is: a child is indented under its parent.
    const box = (name: RegExp) => screen.getByRole("checkbox", { name }).closest("label")!;
    expect(box(/^Engineering/).style.marginLeft).toBe("");
    expect(box(/^Platform/).style.marginLeft).toBe("18px");
    expect(box(/^Databases/).style.marginLeft).toBe("36px");

    // Ticking the top says, on the rows themselves, what came with it -- and
    // says it inside the label, so it is heard as well as seen.
    expect(screen.queryByText(/already included/)).toBeNull();
    fireEvent.click(screen.getByRole("checkbox", { name: "Engineering" }));
    expect(box(/^Platform/).textContent).toContain("already included");
    expect(box(/^Databases/).textContent).toContain("already included");
    expect(box(/^Sales/).textContent).not.toContain("already included");
    // The ticked department is not described as included by itself.
    expect(box(/^Engineering/).textContent).not.toContain("already included");
  });

  it("gives a member a role, and says why owners cannot have one", async () => {
    vi.spyOn(accessRoles, "list").mockResolvedValue([role]);
    const assign = vi.spyOn(accessRoles, "assign").mockResolvedValue({ access_role_id: "r1" });
    const changed = vi.fn();
    const { unmount } = render(<MemberAccessRole userId="u1" name="Priya" current={null} accountRole="interviewer" onChanged={changed} />);
    fireEvent.change(await screen.findByLabelText("Custom role"), { target: { value: "r1" } });
    fireEvent.click(screen.getByRole("button", { name: "Apply role" }));
    await waitFor(() => expect(assign).toHaveBeenCalledWith("u1", "r1"));
    expect(changed).toHaveBeenCalled();
    unmount();
    render(<MemberAccessRole userId="u2" name="Olu" current={null} accountRole="owner" onChanged={changed} />);
    expect(screen.getByText(/custom roles do not apply to Olu/)).toBeTruthy();
  });
});
