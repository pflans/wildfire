import { describe, expect, it } from "vitest";
import { delta, parseCompare, reasonText, valueText, type Change } from "./compare";

function change(field: string, from: unknown, to: unknown): Change {
  return { field, label: field, kind: "number", from, to, changed: from !== to, reason: null };
}

describe("compare helpers", () => {
  it("parses ?compare= as older..newer", () => {
    expect(parseCompare("1..3")).toEqual([1, 3]);
    expect(parseCompare("3..1")).toEqual([1, 3]);
    expect(parseCompare("2..2")).toBeNull();
    expect(parseCompare("1-3")).toBeNull();
    expect(parseCompare(null)).toBeNull();
  });

  it("colours score drops green and rises red, other numbers not at all", () => {
    expect(delta(change("total_score", 31, 22))).toEqual({ text: "−9", tone: "down" });
    expect(delta(change("score_z2", 6, 9))).toEqual({ text: "+3", tone: "up" });
    expect(delta(change("building_sqft", 3980, 3120))).toEqual({ text: "−860", tone: "" });
    expect(delta(change("parcel_acres", 0.1, 0.3))).toEqual({ text: "+0.2", tone: "" });
    expect(delta(change("score_z1", 4, 4))).toBeNull();
    expect(delta(change("score_z1", null, 4))).toBeNull();
  });

  it("formats values and reasons", () => {
    expect(valueText(null)).toBe("–");
    expect(valueText(true)).toBe("Yes");
    expect(valueText(3120)).toBe("3,120");
    expect(reasonText("source")).toBe("Source data");
    expect(reasonText("edit")).toBe("Edit");
    expect(reasonText(null)).toBe("");
  });
});
