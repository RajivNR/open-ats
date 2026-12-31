import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { describe, expect, it } from "vitest";
import { RoleWorkspacePanel, roleLabel } from "../src/components/RoleWorkspacePanel";

describe("role workspace panels", () => {
  it.each([
    ["owner", "Organization owner workspace", "Organization & team"],
    ["admin", "Admin panel", "Settings & team"],
    ["recruiter", "Recruiter panel", "Add a candidate"],
    ["hiring_manager", "Hiring Manager panel", "Review pipelines"],
    ["interviewer", "Interviewer panel", "My interviews"],
  ])("shows the %s workspace actions", (role, panel, action) => {
    render(<MemoryRouter><RoleWorkspacePanel role={role} /></MemoryRouter>);
    expect(screen.getByRole("heading", { name: panel })).toBeTruthy();
    expect(screen.getByRole("link", { name: action })).toBeTruthy();
  });

  it("presents the owner role as an organization owner", () => {
    expect(roleLabel("owner")).toBe("Organization owner");
  });
});
