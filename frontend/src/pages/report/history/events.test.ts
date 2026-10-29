import { describe as group, expect, it } from "vitest";
import { actorText, describe, type AuditEvent } from "./events";

function event(action: string, details: AuditEvent["details"] = null, actor?: string): AuditEvent {
  return {
    id: 1,
    occurred_at: "2026-10-10T15:03:00+00:00",
    action,
    entity_type: "report",
    report_id: 4,
    details,
    actor,
  };
}

group("describe", () => {
  it.each([
    ["report.created", null, "Report created", "report"],
    ["version.created", { version: 3, job_id: 839 }, "Version 3 generated", "versions"],
    ["report.exported", { version: 3, format: "pdf" }, "Exported PDF of version 3", "exports"],
    ["report.exported", { version: 2, format: "zip" }, "Exported HTML of version 2", "exports"],
    ["report.archived", { from: "ready", to: "archived" }, "Archived", "report"],
    ["report.restored", { from: "archived", to: "ready" }, "Restored", "report"],
    ["job.enqueued", { job_id: 9, resync: false }, "Generation queued", "jobs"],
    [
      "job.enqueued",
      { job_id: 9, resync: true },
      "Generation queued, syncing source data first",
      "jobs",
    ],
    [
      "report.status_changed",
      { from: "queued", to: "generating" },
      "Status changed from Queued to Generating",
      "jobs",
    ],
    [
      "job.failed",
      { error: "GPXZ timeout", attempt: 3 },
      "Generation failed: GPXZ timeout",
      "jobs",
    ],
    [
      "job.retry_scheduled",
      { error: "timeout", attempt: 1 },
      "Generation attempt 1 failed, will retry: timeout",
      "jobs",
    ],
    ["project.something_new", null, "project.something_new", "report"],
  ])("%s %j", (action, details, what, category) => {
    const line = describe(event(action, details));
    expect(line.what).toBe(what);
    expect(line.category).toBe(category);
  });

  it("names edited fields by label, with the old and new values", () => {
    const labels = { score_z2: "Zone 2 score" };
    expect(
      describe(event("override.set", { field: "score_z2", before: 9, after: 6 }), labels).what,
    ).toBe("Zone 2 score changed from 9 to 6");
    expect(
      describe(event("override.set", { field: "score_z2", before: null, after: 6 }), labels).what,
    ).toBe("Zone 2 score set to 6");
    expect(describe(event("override.cleared", { field: "notes", before: "x" }), labels).what).toBe(
      "notes reset to source",
    );
  });

  it("adds the job and attempt to the details line", () => {
    expect(describe(event("job.failed", { error: "x", attempt: 3, job_id: 702 })).extra).toEqual([
      "attempt 3",
      "job #702",
    ]);
    expect(describe(event("version.created", { version: 1 })).extra).toEqual([]);
  });
});

it("shows System when no user is recorded", () => {
  expect(actorText(event("report.created"))).toBe("System");
  expect(actorText(event("report.created", null, "P. Murray"))).toBe("P. Murray");
});
