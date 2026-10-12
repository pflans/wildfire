import { describe, expect, it } from "vitest";
import { groupFields, type Field } from "./fields";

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
    ...extra,
  };
}

describe("helpers", () => {
  it("groups fields into scores, property, and narrative", () => {
    const groups = groupFields({
      parcel_acres: field("number"),
      risk_rate: field("string", { origin: "attributes" }),
      score_z1: field("integer", { origin: "attributes" }),
      comments: field("text", { origin: "attributes" }),
      notes: field("text", { origin: "annotation" }),
    });
    expect(groups.map((g) => [g.title, g.fields.map((f) => f.name)])).toEqual([
      ["Scores", ["risk_rate", "score_z1"]],
      ["Property", ["parcel_acres"]],
      ["Narrative", ["comments", "notes"]],
    ]);
  });
});
