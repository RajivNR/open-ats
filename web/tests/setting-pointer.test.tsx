import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import { SettingPointer } from "../src/components/SettingPointer";
import { formatDate, formatDateTime } from "../src/dates";

const identity = vi.hoisted(() => ({ current: null as null | { role: string } }));
vi.mock("../src/auth", () => ({ useIdentity: () => identity.current }));

const text = "Email is not set up yet. An administrator can set it up under Integrations → Email.";

describe("setting pointer", () => {
  afterEach(() => { identity.current = null; });

  it("links the named place for an administrator", () => {
    identity.current = { role: "admin" };
    render(<MemoryRouter><p>{<SettingPointer text={text} />}</p></MemoryRouter>);
    expect(screen.getByRole("link", { name: "Integrations → Email" }).getAttribute("href")).toBe("/integrations/email");
    expect(screen.getByText(/Email is not set up yet/).textContent).toBe(text);
  });

  it("leaves the sentence as plain text for someone who cannot open it", () => {
    identity.current = { role: "recruiter" };
    render(<MemoryRouter><p>{<SettingPointer text={text} />}</p></MemoryRouter>);
    expect(screen.queryByRole("link")).toBeNull();
    expect(screen.getByText(text)).toBeTruthy();
  });
});

describe("dates", () => {
  it("writes days and times one way, without seconds", () => {
    const when = "2026-09-13T15:05:50Z";
    expect(formatDate(when)).toBe(new Intl.DateTimeFormat(undefined, { dateStyle: "medium" }).format(new Date(when)));
    expect(formatDateTime(when)).not.toMatch(/:\d\d:\d\d/);
    expect(formatDateTime(when).startsWith(formatDate(when))).toBe(true);
  });
});
