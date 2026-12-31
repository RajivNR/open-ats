import { describe, expect, it } from "vitest";
import { zoneName, zoneOption } from "../src/api/scheduling";

describe("time zone names", () => {
  it("read as people say them, never as the database's key", () => {
    expect(zoneName("Asia/Kolkata")).toBe("India Standard Time");
    // Chrome in India still reports the retired name.
    expect(zoneOption("Asia/Calcutta")).toBe("Kolkata · India Standard Time");
    expect(zoneName("UTC")).toBe("UTC");
  });

  it("fall back to the city and offset where there is no common name", () => {
    expect(zoneName("Asia/Dubai")).toMatch(/^(Gulf Standard Time|Dubai time \(GMT\+04:00\))$/);
    expect(zoneOption("Not/A_Zone")).toBe("A Zone");
  });
});
