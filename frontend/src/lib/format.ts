/** Display helpers shared by the report screens. */

const STATUS_LABELS: Record<string, string> = {
  draft: "Draft",
  queued: "Queued",
  generating: "Generating",
  ready: "Ready",
  failed: "Failed",
  archived: "Archived",
  stale: "Stale",
};

export function statusLabel(status: string): string {
  return STATUS_LABELS[status] ?? status.charAt(0).toUpperCase() + status.slice(1);
}

/** The status to show: "stale" replaces "ready" when the source data changed since the latest
 * version was generated (wireframes 01 and 02). */
export function shownStatus(report: { status: string; stale: boolean }): string {
  return report.stale && report.status === "ready" ? "stale" : report.status;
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
