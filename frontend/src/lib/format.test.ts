import { describe, expect, it } from "vitest";
import { addressOf, formatDateTime, formatScore, riskClass, statusLabel } from "./format";

describe("format", () => {
  it("strips the county prefix of UTAddPtID", () => {
    expect(addressOf("SUMMIT CO|123 Aspen Rd")).toBe("123 Aspen Rd");
    expect(addressOf("123 Aspen Rd")).toBe("123 Aspen Rd");
    expect(addressOf(null)).toBeNull();
    expect(addressOf("SUMMIT CO|")).toBeNull();
  });

  it("labels statuses", () => {
    expect(statusLabel("generating")).toBe("Generating");
    expect(statusLabel("other")).toBe("Other");
  });

  it("maps ratings to the design system's risk classes", () => {
    expect(riskClass("Moderate")).toBe("mod");
    expect(riskClass("HIGH")).toBe("high");
    expect(riskClass("Severe")).toBeNull();
    expect(riskClass(null)).toBeNull();
  });

  it("rounds scores to one decimal", () => {
    expect(formatScore(71)).toBe("71");
    expect(formatScore(48.26)).toBe("48.3");
    expect(formatScore(null)).toBe("–");
  });

  it("formats dates and tolerates missing ones", () => {
    expect(formatDateTime(null)).toBe("–");
    expect(formatDateTime("2026-10-09T14:41:00Z")).toMatch(/Oct 9, \d{1,2}:41 [AP]M/);
  });
});
