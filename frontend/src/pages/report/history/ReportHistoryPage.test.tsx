import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import type { Schemas } from "../../../api/client";
import { jsonResponse, renderApp } from "../../../test/render";
import { formatDateTime } from "../../../lib/format";

type AuditEvent = Schemas["AuditEvent"];

const report = {
  id: 4,
  address: "PARK CITY | 9828 N SummitView Dr",
  status: "ready",
  override_count: 1,
  fields: { score_z2: { label: "Zone 2 score", origin: "source", kind: "int", overridden: true } },
  overrides: [],
};

function ev(
  id: number,
  action: string,
  details: AuditEvent["details"],
  actor: string | null = null,
) {
  return {
    id,
    occurred_at: `2026-10-${String(id).padStart(2, "0")}T15:00:00+00:00`,
    actor,
    action,
    entity_type: "report",
    report_id: 4,
    details,
  };
}

const EVENTS = [
  ev(10, "report.exported", { version: 3, format: "pdf" }, "A. Lee"),
  ev(9, "override.set", { field: "score_z2", before: 9, after: 6 }, "P. Murray"),
  ev(8, "version.created", { version: 3, job_id: 839 }, "system:worker"),
  ev(7, "job.failed", { error: "GPXZ timeout", attempt: 3, job_id: 702 }),
  ev(1, "report.created", { objectid: 410 }),
];

/** Fake the API; audit events come back one page per call from `pages`. */
function mockApi(pages: { data: AuditEvent[]; total: number }[] = [{ data: EVENTS, total: 5 }]) {
  const eventPages: string[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const url = new URL((input as Request).url);
    if (url.pathname === "/api/v1/reports/4") return jsonResponse(report);
    if (url.pathname === "/api/v1/reports/4/audit-events") {
      const page = Number(url.searchParams.get("page"));
      eventPages.push(url.search);
      const { data, total } = pages[eventPages.length - 1]!;
      return jsonResponse({ data, meta: { page, per_page: 100, total, total_pages: 2 } });
    }
    return jsonResponse({ error: { code: "not_found", message: "Report 4 not found." } }, 404);
  });
  return eventPages;
}

describe("ReportHistoryPage", () => {
  it("lists every event newest first with what, when and who", async () => {
    const queries = mockApi();
    renderApp("/reports/4/history");

    const list = await screen.findByRole("list");
    const items = within(list).getAllByRole("listitem");
    expect(items.map((li) => li.querySelector(".what")?.textContent)).toEqual([
      "Exported PDF of version 3",
      "Zone 2 score changed from 9 to 6",
      "Version 3 generated",
      "Generation failed: GPXZ timeout",
      "Report created",
    ]);
    expect(items[0]).toHaveTextContent(`${formatDateTime(EVENTS[0]!.occurred_at)} · A. Lee`);
    expect(items[2]).toHaveTextContent(`${formatDateTime(EVENTS[2]!.occurred_at)} · System`);
    expect(items[3]).toHaveTextContent("System · attempt 3 · job #702");
    expect(queries[0]).toContain("sort=-id");
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("9828 N SummitView Dr");
    expect(screen.getByRole("link", { name: "History" })).toHaveClass("active");
    expect(screen.queryByRole("button", { name: "Show older events" })).not.toBeInTheDocument();
  });

  it("filters by kind of event", async () => {
    mockApi();
    renderApp("/reports/4/history");
    await screen.findByRole("list");

    await userEvent.selectOptions(screen.getByRole("combobox", { name: "Show" }), "Edits");
    expect(screen.getAllByRole("listitem")).toHaveLength(1);
    await userEvent.selectOptions(screen.getByRole("combobox", { name: "Show" }), "Exports");
    expect(screen.getByRole("listitem")).toHaveTextContent("Exported PDF of version 3");
  });

  it("loads older events on request", async () => {
    const queries = mockApi([
      { data: EVENTS.slice(0, 2), total: 3 },
      { data: [EVENTS[1]!, EVENTS[4]!], total: 3 },
    ]);
    renderApp("/reports/4/history");
    await screen.findByRole("list");

    await userEvent.click(screen.getByRole("button", { name: "Show older events" }));

    await screen.findByText("Report created");
    expect(screen.getAllByRole("listitem")).toHaveLength(3); // the repeated event is shown once
    expect(queries[1]).toContain("page=1");
    expect(screen.queryByRole("button", { name: "Show older events" })).not.toBeInTheDocument();
  });

  it("shows not found for an unknown report", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async () =>
      jsonResponse({ error: { code: "not_found", message: "Report 9 not found." } }, 404),
    );
    renderApp("/reports/9/history");
    expect(await screen.findByRole("heading", { name: "Report not found" })).toBeInTheDocument();
  });
});
