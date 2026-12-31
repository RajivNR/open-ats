import { describe, expect, it } from "vitest";
import { safeHref } from "../src/safeHref";

describe("safeHref", () => {
  it("keeps web addresses and drops everything else", () => {
    expect(safeHref("https://linkedin.com/in/ada")).toBe("https://linkedin.com/in/ada");
    expect(safeHref(" http://example.com/a ")).toBe("http://example.com/a");
    expect(safeHref("javascript:alert(1)")).toBeUndefined();
    expect(safeHref("JaVaScRiPt:alert(1)")).toBeUndefined();
    expect(safeHref("data:text/html,<script>alert(1)</script>")).toBeUndefined();
    expect(safeHref("//evil.example")).toBeUndefined();
    expect(safeHref(null)).toBeUndefined();
  });
});
