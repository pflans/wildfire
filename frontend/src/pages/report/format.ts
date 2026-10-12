import { ApiError } from "../../api/client";

export const STATUS_LABELS: Record<string, string> = {
  draft: "Draft",
  queued: "Queued",
  generating: "Generating",
  ready: "Ready",
  failed: "Failed",
  archived: "Archived",
};

export function statusLabel(status: string): string {
  return STATUS_LABELS[status] ?? status;
}

/** "Oct 10, 9:03 AM" in local time; the year is added when it is not the current year. */
export function formatDateTime(iso: string | null | undefined, now = new Date()): string {
  if (!iso) return "—";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleString("en-US", {
    month: "short",
    day: "numeric",
    ...(date.getFullYear() !== now.getFullYear() && { year: "numeric" }),
    hour: "numeric",
    minute: "2-digit",
  });
}

/** The street address from a UTAddPtID such as "SUMMIT CO|9828 N SummitView Dr". */
export function addressOf(raw: unknown): string | null {
  if (typeof raw !== "string") return null;
  const address = (raw.includes("|") ? raw.slice(raw.indexOf("|") + 1) : raw).trim();
  return address || null;
}

export function errorMessage(error: unknown): string {
  if (error instanceof ApiError) return `${error.message} (HTTP ${error.status}).`;
  const reason = error instanceof Error ? error.message : String(error);
  return `${reason}. Check that the Flask server is running.`;
}
