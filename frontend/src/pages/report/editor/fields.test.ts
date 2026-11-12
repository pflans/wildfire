import { describe, expect, it } from "vitest";
import {
  display,
  groupFields,
  isChange,
  limitsText,
  originText,
  parseField,
  type Field,
} from "./fields";

function field(kind: string, extra: Partial<Field> = {}): Field {
  return {
    name: "f",
    label: "F",
    origin: "version",
    kind,
    source: null,
    override: null,
    value: null,
    overridden: false,
    min: null,
    max: null,
    min_length: null,
    max_length: null,
    ...extra,
  };
}

describe("parseField", () => {
  it("parses numbers and checks their range", () => {
    const slope = field("number", { min: 0, max: 90 });
    expect(parseField(slope, " 12.5 ")).toEqual({ ok: true, value: 12.5 });
    expect(parseField(field("number"), "3,980")).toEqual({ ok: true, value: 3980 });
    expect(parseField(slope, "91")).toEqual({ ok: false, error: "Enter 0 to 90" });
    expect(parseField(slope, "-1")).toEqual({ ok: false, error: "Enter 0 to 90" });
    expect(parseField(slope, "abc")).toEqual({ ok: false, error: "Enter a number" });
    expect(parseField(slope, "")).toEqual({ ok: false, error: "Enter a value" });
  });

  it("wants whole numbers for integers", () => {
    expect(parseField(field("integer"), "-2")).toEqual({ ok: true, value: -2 });
    expect(parseField(field("integer"), "5.5")).toEqual({
      ok: false,
      error: "Enter a whole number",
    });
  });

  it("parses booleans from the select", () => {
    expect(parseField(field("boolean"), "true")).toEqual({ ok: true, value: true });
    expect(parseField(field("boolean"), "false")).toEqual({ ok: true, value: false });
    expect(parseField(field("boolean"), "")).toEqual({ ok: false, error: "Choose Yes or No" });
  });

  it("checks string and text lengths", () => {
    const name = field("string", { min_length: 1, max_length: 5 });
    expect(parseField(name, " ab ")).toEqual({ ok: true, value: "ab" });
    expect(parseField(name, "  ")).toEqual({ ok: false, error: "Enter a value" });
    expect(parseField(name, "abcdef")).toEqual({
      ok: false,
      error: "Use at most 5 characters",
    });
    // Text keeps its whitespace and may be empty.
    expect(parseField(field("text", { max_length: 10 }), " a\n")).toEqual({
      ok: true,
      value: " a\n",
    });
    expect(parseField(field("text"), "")).toEqual({ ok: true, value: "" });
  });
});

describe("isChange", () => {
  it("is false for the current value, however it is typed", () => {
    const acres = field("number", { value: 0.5 });
    expect(isChange(acres, "0.5")).toBe(false);
    expect(isChange(acres, "0.50")).toBe(false);
    expect(isChange(acres, "0.6")).toBe(true);
    expect(isChange(acres, "x")).toBe(true);
    expect(isChange(field("number"), "")).toBe(false);
    // A numeric string from ArcGIS stays unchanged until the user edits it.
    expect(isChange(field("integer", { value: "4" }), "4")).toBe(false);
  });
});

describe("helpers", () => {
  it("groups fields into scores, property, polygons and markers, photos, recommendations, and narrative", () => {
    const groups = groupFields({
      parcel_acres: field("number"),
      risk_rate: field("string", { origin: "attributes" }),
      score_z1: field("integer", { origin: "attributes" }),
      comments: field("text", { origin: "attributes" }),
      notes: field("text", { origin: "annotation" }),
      ac_encroach: field("integer", { origin: "attributes", group: "Site and Access" }),
      z1_mulch: field("integer", { origin: "attributes", group: "Zone 1" }),
      z1_firewood: field("integer", { origin: "attributes", group: "Zone 1" }),
      property_owner: field("string", { origin: "report" }),
      lot_recommendations: field("text", { origin: "report" }),
      "location:polygon-8:findings": field("text", { origin: "location" }),
      "location:polygon-8:recommendations": field("text", { origin: "location" }),
      "section:zone_1:recommendations": field("text", { origin: "section" }),
      "photo:note-4/1": field("boolean", { origin: "photo" }),
    });
    expect(groups.map((g) => [g.title, g.fields.map((f) => f.name)])).toEqual([
      ["Scores", ["risk_rate", "score_z1"]],
      ["Site and Access items", ["ac_encroach"]],
      ["Zone 1 items", ["z1_mulch", "z1_firewood"]],
      ["Property", ["parcel_acres", "property_owner"]],
      [
        "Polygons and markers",
        ["location:polygon-8:findings", "location:polygon-8:recommendations"],
      ],
      ["Lot condition photos", ["photo:note-4/1"]],
      ["Recommendations", ["section:zone_1:recommendations"]],
      ["Narrative", ["comments", "notes", "lot_recommendations"]],
    ]);
  });

  it("says where a field's value comes from", () => {
    expect(originText(field("string", { origin: "report", source: null }))).toBe(
      "Shown in the report",
    );
    expect(originText(field("text", { origin: "report", source: "Polygon 1 – Oak." }))).toBe(
      "From the generated report",
    );
    expect(originText(field("boolean", { origin: "photo", source: true }))).toBe(
      "From the general notes",
    );
  });

  it("formats values and limits", () => {
    expect(display(3980)).toBe("3,980");
    expect(display(true)).toBe("Yes");
    expect(display(null)).toBe("none");
    expect(limitsText(field("number", { min: 0, max: 90 }))).toBe("0 to 90");
    expect(limitsText(field("number", { min: 0 }))).toBe("0 or more");
    expect(limitsText(field("number"))).toBeNull();
  });
});
