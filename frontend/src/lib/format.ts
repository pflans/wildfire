/** Display helpers shared by the report screens. */

const STATUS_LABELS: Record<string, string> = {
  draft: "Draft",
  queued: "Queued",
  generating: "Generating",
  ready: "Ready",
  failed: "Failed",
  archived: "Archived",
};

export function statusLabel(status: string): string {
  return STATUS_LABELS[status] ?? status.charAt(0).toUpperCase() + status.slice(1);
}

/** "Oct 9, 2:41 PM" in the browser's time zone, with the year when it is not the current year;
 * "–" when missing. */
export function formatDateTime(value: string | null | undefined, now = new Date()): string {
  if (!value) return "–";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString("en-US", {
    month: "short",
    day: "numeric",
    ...(date.getFullYear() !== now.getFullYear() && { year: "numeric" }),
    hour: "numeric",
    minute: "2-digit",
  });
}

/** "Nov 14, 2023" for an ArcGIS date (epoch milliseconds, read as UTC like the PDF report);
 * other text as is; "–" when missing. */
export function formatDate(value: unknown): string {
  if (value == null || value === "") return "–";
  if (typeof value !== "number") return String(value);
  return new Date(value).toLocaleDateString("en-US", {
    month: "short",
    day: "numeric",
    year: "numeric",
    timeZone: "UTC",
  });
}

/** The list's `address` is the raw UTAddPtID, "COUNTY|123 Main St". Drop the county prefix. */
export function addressOf(raw: unknown): string | null {
  if (typeof raw !== "string") return null;
  const address = (raw.includes("|") ? raw.slice(raw.indexOf("|") + 1) : raw).trim();
  return address || null;
}

/** CSS modifier of `.risk` for a rating, or null for ratings the design system has no bar for. */
export function riskClass(rating: unknown): "low" | "mod" | "high" | "extreme" | null {
  switch (typeof rating === "string" ? rating.trim().toLowerCase() : "") {
    case "low":
      return "low";
    case "moderate":
      return "mod";
    case "high":
      return "high";
    case "extreme":
      return "extreme";
    default:
      return null;
  }
}

/** At most one decimal; "–" when there is no score. */
export function formatScore(score: number | null | undefined): string {
  if (score == null || Number.isNaN(score)) return "–";
  return String(Number(score.toFixed(1)));
}

/** Text for a nullable id such as ParcelID; "–" when missing. */
export function textOrDash(value: unknown): string {
  return value == null || value === "" ? "–" : String(value);
}

/** One-line text for a failed request: the API's message, or why the API could not be reached. */
export function errorMessage(error: unknown): string {
  if (error instanceof Error) {
    if (error.name === "ApiError") return error.message;
    return `Cannot reach the API. ${error.message}`;
  }
  return `Request failed. ${String(error)}`;
}

export type ScoreLevel = { text: string; tone: "ok" | "warn" | "bad" };

/** Same bands as the report's score colors (report_builder._score_label). */
export function componentLevel(score: number | null): ScoreLevel | null {
  if (score == null) return null;
  if (score <= 0) return { text: "Low", tone: "ok" };
  if (score <= 3) return { text: "Medium", tone: "warn" };
  return { text: "High", tone: "bad" };
}

/** Same bands as the report's total score (report_builder._total_score_label). */
export function totalLevel(score: number | null): ScoreLevel | null {
  if (score == null) return null;
  if (score <= 14) return { text: "Low", tone: "ok" };
  if (score <= 29) return { text: "Moderate", tone: "warn" };
  return { text: "High", tone: "bad" };
}

/** An item score's scale words, by its maximum: 0/1 (No/Yes) or the 0-3 severity scale, as the
 * report's rubric reads. Null when the field has no such scale. */
export function itemScale(max: number | null | undefined): string[] | null {
  if (max === 1) return ["No", "Yes"];
  if (max === 3) return ["No", "Low", "Moderate", "High"];
  return null;
}

/** An item score's word on its scale; null when off the scale. The tone follows its points:
 * an inverted item (1 means no risk, e.g. "Roof coverings intact") scores 1 - value. */
export function itemLevel(
  score: number | null,
  max: number | null | undefined,
  inverted = false,
): ScoreLevel | null {
  const text = score == null ? undefined : itemScale(max)?.[score];
  if (score == null || !text) return null;
  const points = inverted ? 1 - score : score;
  return { text, tone: points <= 0 ? "ok" : points >= 3 ? "bad" : "warn" };
}
