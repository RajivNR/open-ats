import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { expect, it } from "vitest";
import { CareersPage } from "../src/components/CareersSite";

it("offers candidates the source code, even when the careers site cannot be loaded", () => {
  render(<MemoryRouter><CareersPage org={null}><p>Careers site unavailable</p></CareersPage></MemoryRouter>);
  expect(screen.getByRole("link", { name: "Source code" }).getAttribute("href")).toBe("/api/source");
});
