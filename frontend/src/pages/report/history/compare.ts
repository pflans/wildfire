import type { Schemas } from "../../../api/client";
import { display } from "../editor/fields";

export type Change = Schemas["VersionChange"];

const REASONS: Record<string, string> = {
  edit: "Edit",
  source: "Source data",
  lookup: "Lookup",
  derived: "Derived",
};

export function reasonText(reason: string | null | undefined): string {
  return reason ? (REASONS[reason] ?? reason) : "";
}

/** A field value in the comparison table; "–" when there is none. */
export function valueText(value: unknown): string {
  const text = display(value);
  return text === "none" ? "–" : text;
}

/** The change in a number, e.g. "+3" or "−9" (minus sign), or null when either side is not a
 * number or nothing changed. `tone` is the design system's `.delta` modifier: a lower score is
 * lower risk, so a score drop is "down" (green) and a rise "up" (red); other numbers have none. */
export function delta(change: Change): { text: string; tone: "down" | "up" | "" } | null {
  const { from, to, field } = change;
  if (typeof from !== "number" || typeof to !== "number" || from === to) return null;
  const diff = Number((to - from).toFixed(2));
  const text = `${diff > 0 ? "+" : "−"}${Math.abs(diff).toLocaleString("en-US")}`;
  const score = field === "total_score" || field.startsWith("score_");
  return { text, tone: !score ? "" : diff < 0 ? "down" : "up" };
}

/** `?compare=1..3` as [older, newer], or null when missing or malformed. */
export function parseCompare(raw: string | null): [number, number] | null {
  const match = raw?.match(/^(\d+)\.\.(\d+)$/);
  if (!match) return null;
  const a = Number(match[1]);
  const b = Number(match[2]);
  return a === b ? null : [Math.min(a, b), Math.max(a, b)];
}
