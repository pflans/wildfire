import type { Schemas } from "../../../api/client";
import { statusLabel } from "../../../lib/format";
import { display } from "../editor/fields";

export type AuditEvent = Schemas["AuditEvent"];

/** The activity filter (wireframe 06). */
export type Category = "versions" | "edits" | "jobs" | "exports" | "report";

export const FILTERS: { value: Category | "all"; label: string }[] = [
  { value: "all", label: "All events" },
  { value: "versions", label: "Versions" },
  { value: "edits", label: "Edits" },
  { value: "jobs", label: "Jobs" },
  { value: "exports", label: "Exports" },
];

export type Described = {
  what: string;
  /** Extra facts for the "when" line, after the date and actor. */
  extra: string[];
  tone: "" | "ok" | "bad" | "warn" | "override";
  icon: string;
  category: Category;
};

function str(value: unknown): string {
  return typeof value === "string" ? value : String(value ?? "");
}

/** One audit event (db.py `_audit` calls) as a timeline line. `labels` maps field names to labels. */
export function describe(event: AuditEvent, labels: Record<string, string> = {}): Described {
  const d = event.details ?? {};
  const job = d.job_id != null ? [`job #${str(d.job_id)}`] : [];
  const label = labels[str(d.field)] ?? str(d.field);
  switch (event.action) {
    case "report.created":
      return { what: "Report created", extra: [], tone: "", icon: "i-add", category: "report" };
    case "version.created":
      return {
        what: `Version ${str(d.version)} generated`,
        extra: job,
        tone: "ok",
        icon: "i-check",
        category: "versions",
      };
    case "override.set":
      return {
        what:
          d.before == null
            ? `${label} set to ${display(d.after)}`
            : `${label} changed from ${display(d.before)} to ${display(d.after)}`,
        extra: [],
        tone: "override",
        icon: "i-edit",
        category: "edits",
      };
    case "override.cleared":
      return {
        what: `${label} reset to source`,
        extra: [],
        tone: "override",
        icon: "i-edit",
        category: "edits",
      };
    case "report.exported":
      return {
        what: `Exported ${d.format === "pdf" ? "PDF" : "HTML"} of version ${str(d.version)}`,
        extra: [],
        tone: "",
        icon: "i-download",
        category: "exports",
      };
    case "report.archived":
      return { what: "Archived", extra: [], tone: "", icon: "i-archive", category: "report" };
    case "report.restored":
      return { what: "Restored", extra: [], tone: "", icon: "i-archive", category: "report" };
    case "report.status_changed":
      return {
        what: `Status changed from ${statusLabel(str(d.from))} to ${statusLabel(str(d.to))}`,
        extra: job,
        tone: "",
        icon: "i-circle",
        category: "jobs",
      };
    case "job.enqueued":
      return {
        what: d.resync ? "Generation queued, syncing source data first" : "Generation queued",
        extra: job,
        tone: "",
        icon: "i-schedule",
        category: "jobs",
      };
    case "job.retry_scheduled":
      return {
        what: `Generation attempt ${str(d.attempt)} failed, will retry: ${str(d.error)}`,
        extra: job,
        tone: "warn",
        icon: "i-warning",
        category: "jobs",
      };
    case "job.failed":
      return {
        what: `Generation failed: ${str(d.error)}`,
        extra: [...(d.attempt != null ? [`attempt ${str(d.attempt)}`] : []), ...job],
        tone: "bad",
        icon: "i-error",
        category: "jobs",
      };
    default:
      return { what: event.action, extra: [], tone: "", icon: "i-circle", category: "report" };
  }
}

/** Who did it: the signed-in user, or "System" for the worker ("system:worker") and events
 * without a user. */
export function actorText(event: AuditEvent): string {
  return actorName(event.actor);
}

export function actorName(actor: string | null | undefined): string {
  return !actor || actor.startsWith("system:") ? "System" : actor;
}
