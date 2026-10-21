import { describe, expect, it } from "vitest";
import { diffWords } from "./diff";

describe("diffWords", () => {
  it("keeps equal text as one segment", () => {
    expect(diffWords("Dry grass near deck.", "Dry grass near deck.")).toEqual([
      { kind: "same", text: "Dry grass near deck." },
    ]);
  });

  it("marks removed and added words", () => {
    expect(diffWords("dry grass by the deck", "Dry grass near the deck")).toEqual([
      { kind: "del", text: "dry" },
      { kind: "ins", text: "Dry" },
      { kind: "same", text: " grass " },
      { kind: "del", text: "by" },
      { kind: "ins", text: "near" },
      { kind: "same", text: " the deck" },
    ]);
  });

  it("handles empty texts", () => {
    expect(diffWords("", "")).toEqual([]);
    expect(diffWords("", "New text")).toEqual([{ kind: "ins", text: "New text" }]);
    expect(diffWords("Old", "")).toEqual([{ kind: "del", text: "Old" }]);
  });
});
