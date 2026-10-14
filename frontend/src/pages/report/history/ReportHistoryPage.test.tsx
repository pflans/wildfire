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
  current_version: 3,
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

const VERSIONS = [
  {
    version: 3,
    generated_at: "2026-10-08T15:00:00+00:00",
    created_at: "2026-10-08T15:00:00+00:00",
    created_by: "system:worker",
    requested_by: "P. Murray",
    storage_path: "reports/4/v3",
  },
  {
    version: 2,
    generated_at: "2026-10-05T15:00:00+00:00",
    created_at: "2026-10-05T15:00:00+00:00",
    created_by: "system:worker",
    requested_by: "system:worker",
    storage_path: "reports/4/v2",
  },
  {
    version: 1,
    generated_at: null,
    created_at: "2026-10-01T15:00:00+00:00",
    created_by: null,
    requested_by: null,
    storage_path: null,
  },
];

/** The (from, to) of every diff request. */
const diffs: [number, number][] = [];

/** Fake the API; audit events come back one page per call from `pages`. */
function mockApi(pages: { data: AuditEvent[]; total: number }[] = [{ data: EVENTS, total: 5 }]) {
  const eventPages: string[] = [];
  diffs.length = 0;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const url = new URL((input as Request).url);
    if (url.pathname === "/api/v1/reports/4") return jsonResponse(report);
    if (url.pathname === "/api/v1/reports/4/versions") {
      return jsonResponse({
        data: VERSIONS,
        meta: { page: 1, per_page: 100, total: 3, total_pages: 1 },
      });
    }
    if (url.pathname === "/api/v1/reports/4/audit-events") {
      const page = Number(url.searchParams.get("page"));
      eventPages.push(url.search);
      const { data, total } = pages[eventPages.length - 1]!;
      return jsonResponse({ data, meta: { page, per_page: 100, total, total_pages: 2 } });
    }
    if (url.pathname === "/api/v1/reports/4/versions/diff") {
      const from = Number(url.searchParams.get("from"));
      const to = Number(url.searchParams.get("to"));
      diffs.push([from, to]);
      const changes = [
        {
          field: "parcel_acres",
          label: "Parcel size (acres)",
          kind: "number",
          before: 0.5,
          after: 0.61,
        },
        { field: "notes", label: "Internal notes", kind: "text", before: null, after: "checked" },
        { field: "total_score", label: "Total score", kind: "number", before: 1250, after: 18 },
      ];
      return jsonResponse({ from, to, changes: from === to ? [] : changes });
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

  it("lists every version with date, author and status, linking to its preview", async () => {
    mockApi();
    renderApp("/reports/4/history");

    const table = await screen.findByRole("table", { name: "Versions" });
    const rows = within(table).getAllByRole("row").slice(1);
    expect(rows.map((r) => [...r.querySelectorAll("td")].map((td) => td.textContent))).toEqual([
      ["Version 3", formatDateTime(VERSIONS[0]!.generated_at), "P. Murray", "Current"],
      ["Version 2", formatDateTime(VERSIONS[1]!.generated_at), "System", "Superseded"],
      ["Version 1", formatDateTime(VERSIONS[2]!.created_at), "System", "No stored files"],
    ]);
    expect(within(table).getByRole("link", { name: "Version 3" })).toHaveAttribute(
      "href",
      "/reports/4",
    );
    expect(within(table).getByRole("link", { name: "Version 2" })).toHaveAttribute(
      "href",
      "/reports/4?version=2",
    );
  });

  it("compares two versions, newest two first", async () => {
    mockApi();
    renderApp("/reports/4/history");

    const table = await screen.findByRole("table", {
      name: "Changes from version 2 to version 3",
    });
    const cells = (t: HTMLElement) =>
      within(t)
        .getAllByRole("row")
        .map((r) => [...r.querySelectorAll("th, td")].map((c) => c.textContent));
    expect(cells(table)).toEqual([
      ["Field", "Version 2", "Version 3"],
      ["Parcel size (acres)", "0.5", "0.61"],
      ["Internal notes", "none", "checked"],
      ["Total score", "1,250", "18"],
    ]);

    await userEvent.selectOptions(screen.getByRole("combobox", { name: "From" }), "Version 1");
    await screen.findByRole("table", { name: "Changes from version 1 to version 3" });
    expect(diffs).toEqual([
      [2, 3],
      [1, 3],
    ]);

    await userEvent.selectOptions(screen.getByRole("combobox", { name: "To" }), "Version 1");
    expect(await screen.findByText("Pick two different versions.")).toBeInTheDocument();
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
