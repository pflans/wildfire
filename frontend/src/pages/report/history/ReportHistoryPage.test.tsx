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
    generated_at: "2026-10-10T15:03:00+00:00",
    created_at: "2026-10-10T15:03:00+00:00",
    created_by: "system:worker",
    storage_path: "reports/4/v3",
    total_score: 22,
  },
  {
    version: 2,
    generated_at: "2026-10-06T17:20:00+00:00",
    created_at: "2026-10-06T17:20:00+00:00",
    created_by: "A. Lee",
    storage_path: "reports/4/v2",
    total_score: 25.5,
  },
  {
    version: 1,
    generated_at: "2026-09-30T19:15:00+00:00",
    created_at: "2026-09-30T19:15:00+00:00",
    created_by: null,
    storage_path: null,
    total_score: null,
  },
];

const COMPARISON = {
  from: VERSIONS[2],
  to: VERSIONS[0],
  fields: [
    {
      field: "total_score",
      label: "Total score",
      kind: "number",
      from: 31,
      to: 22,
      changed: true,
      reason: "derived",
    },
    {
      field: "risk_rate",
      label: "Overall rating",
      kind: "string",
      from: "Moderate",
      to: "Low",
      changed: true,
      reason: "source",
    },
    {
      field: "score_z2",
      label: "Zone 2 score",
      kind: "integer",
      from: 9,
      to: 6,
      changed: true,
      reason: "edit",
    },
    {
      field: "score_z1",
      label: "Zone 1 score",
      kind: "integer",
      from: 7,
      to: 7,
      changed: false,
      reason: null,
    },
  ],
};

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
    if (url.pathname === "/api/v1/reports/4/versions") {
      // Two pages of versions, to check that every page is loaded.
      const page = Number(url.searchParams.get("page"));
      const data = page === 1 ? VERSIONS.slice(0, 2) : VERSIONS.slice(2);
      return jsonResponse({ data, meta: { page, per_page: 100, total: 3, total_pages: 2 } });
    }
    if (url.pathname === "/api/v1/reports/4/versions/compare") {
      eventPages.push(url.search);
      return jsonResponse(COMPARISON);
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

  it("lists every version with date, author, status and links", async () => {
    mockApi();
    renderApp("/reports/4/history");

    const table = await screen.findByRole("table");
    const rows = within(table).getAllByRole("row").slice(1);
    expect(
      rows.map((r) => [...r.querySelectorAll("td")].slice(1, 5).map((td) => td.textContent)),
    ).toEqual([
      ["3Current", formatDateTime(VERSIONS[0]!.generated_at), "System", "22"],
      ["2", formatDateTime(VERSIONS[1]!.generated_at), "A. Lee", "25.5"],
      ["1No files", formatDateTime(VERSIONS[2]!.generated_at), "System", "–"],
    ]);
    expect(screen.getByRole("link", { name: "View version 3" })).toHaveAttribute(
      "href",
      "/reports/4",
    );
    expect(screen.getByRole("link", { name: "View version 1" })).toHaveAttribute(
      "href",
      "/reports/4?version=1",
    );
    expect(screen.getByRole("link", { name: "Download PDF of version 2" })).toHaveAttribute(
      "href",
      "/api/v1/reports/4/versions/2/export?format=pdf",
    );
    expect(screen.queryByRole("link", { name: "Download PDF of version 1" })).toBeNull();
  });

  it("opens a version's preview from the list", async () => {
    mockApi();
    const { router } = renderApp("/reports/4/history");

    await userEvent.click(await screen.findByRole("link", { name: "View version 2" }));

    expect(router.state.location.pathname).toBe("/reports/4");
    expect(router.state.location.search).toBe("?version=2");
  });

  it("compares the two versions ticked", async () => {
    const queries = mockApi();
    const { router } = renderApp("/reports/4/history");

    await userEvent.click(await screen.findByRole("checkbox", { name: "Compare version 3" }));
    expect(router.state.location.search).toBe("");
    await userEvent.click(screen.getByRole("checkbox", { name: "Compare version 1" }));

    expect(router.state.location.search).toBe("?compare=1..3");
    const card = await screen.findByRole("region", { name: "Compare version 1 and version 3" });
    const table = await within(card).findByRole("table");
    const rows = within(table)
      .getAllByRole("row")
      .slice(1)
      .map((r) => r.textContent);
    expect(rows).toEqual([
      "Total score3122\u22129Derived",
      "Overall ratingModerateLowSource data",
      "Zone 2 score96\u22123Edit",
    ]);
    expect(queries).toContain("?from=1&to=3");

    await userEvent.click(within(card).getByRole("button", { name: "All fields" }));
    expect(within(table).getAllByRole("row")).toHaveLength(5);

    await userEvent.click(screen.getByRole("checkbox", { name: "Compare version 1" }));
    expect(router.state.location.search).toBe("");
    expect(screen.queryByRole("region", { name: /Compare version/ })).toBeNull();
    expect(screen.getByRole("checkbox", { name: "Compare version 3" })).toBeChecked();
  });

  it("opens with the comparison in the URL", async () => {
    mockApi();
    renderApp("/reports/4/history?compare=3..1");

    expect(
      await screen.findByRole("region", { name: "Compare version 1 and version 3" }),
    ).toBeInTheDocument();
    expect(await screen.findByRole("checkbox", { name: "Compare version 1" })).toBeChecked();
    expect(screen.getByRole("checkbox", { name: "Compare version 2" })).not.toBeChecked();
  });

  it("shows not found for an unknown report", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async () =>
      jsonResponse({ error: { code: "not_found", message: "Report 9 not found." } }, 404),
    );
    renderApp("/reports/9/history");
    expect(await screen.findByRole("heading", { name: "Report not found" })).toBeInTheDocument();
  });
});
