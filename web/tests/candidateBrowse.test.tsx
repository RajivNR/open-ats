import { describe, expect, it } from "vitest";
import { countLabel } from "../src/candidateBrowse";

describe("countLabel", () => {
  it("shows an exact count as it is", () => {
    expect(countLabel(4)).toBe("4");
    expect(countLabel(4, false)).toBe("4");
  });

  it("marks a count that stopped early", () => {
    expect(countLabel(1000, true)).toBe((1000).toLocaleString() + "+");
  });
});
