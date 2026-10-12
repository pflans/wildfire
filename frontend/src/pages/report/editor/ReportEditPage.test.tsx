import { screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { Schemas } from "../../../api/client";
import { jsonResponse, renderApp } from "../../../test/render";

type Report = Schemas["ReportDetail"];
type FieldValue = Schemas["FieldValue"];

function fieldValue(
  label: string,
  origin: string,
  kind: string,
  source: unknown,
  extra: Partial<FieldValue> = {},
): FieldValue {
  return {
    label,
    origin,
    kind,
    source,
    override: null,
    value: source,
    overridden: false,
    ...extra,
  };
}

function makeReport(overrides: Partial<Report> = {}): Report {
  return {
    id: 4,
    objectid: 410,
    address: "PARK CITY | 9828 N SummitView Dr",
    profile: "eagle_cove",
    status: "ready",
    current_version: 3,
    override_count: 1,
    created_at: "2026-09-30T10:00:00+00:00",
    updated_at: "2026-10-10T15:03:00+00:00",
    version_count: 3,
    fields: {
      score_z2: fieldValue("Zone 2", "attributes", "integer", 9, {
        override: 6,
        value: 6,
        overridden: true,
      }),
      parcel_acres: fieldValue("Parcel size (acres)", "version", "number", 0.42),
      in_wui_zone: fieldValue("In WUI zone", "version", "boolean", true),
      fire_station_name: fieldValue("Nearest fire station", "version", "string", "Station 33"),
      site_slope_building_deg: fieldValue("Slope at building (°)", "version", "number", 8.4),
      notes: fieldValue("Internal notes", "annotation", "text", null),
    },
    overrides: [
      {
        field: "score_z2",
        value: 6,
        created_by: "P. Murray",
        created_at: "2026-10-10T15:00:00+00:00",
        updated_at: "2026-10-10T15:00:00+00:00",
      },
    ],
    ...overrides,
  };
}

function mockApi(report: Report) {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = new URL((input as Request).url).pathname;
    if (path === `/api/v1/reports/${report.id}`) return jsonResponse(report);
    return jsonResponse({ error: { code: "not_found", message: `No route ${path}` } }, 404);
  });
}

async function openEditor(report = makeReport()) {
  mockApi(report);
  renderApp("/reports/4/edit");
  await screen.findByRole("heading", { name: "Report fields" });
}

describe("report editor", () => {
  it("shows every editable field with its current value, grouped", async () => {
    await openEditor();

    expect(screen.getByRole("heading", { level: 1, name: "9828 N SummitView Dr" })).toBeVisible();
    expect(screen.getByRole("link", { name: /Edit fields/ })).toHaveClass("active");

    const scores = within(screen.getByRole("group", { name: "Scores" }));
    expect(scores.getByLabelText("Zone 2")).toHaveValue("6");
    expect(scores.getByText("From ArcGIS")).toBeInTheDocument();
    const property = within(screen.getByRole("group", { name: "Property" }));
    expect(property.getByLabelText("Parcel size (acres)")).toHaveValue("0.42");
    expect(property.getByLabelText("In WUI zone")).toHaveValue("true");
    expect(property.getByLabelText("Nearest fire station")).toHaveValue("Station 33");
    expect(property.getByLabelText("Slope at building (°)")).toHaveValue("8.4");
    const narrative = within(screen.getByRole("group", { name: "Narrative" }));
    expect(narrative.getByLabelText("Internal notes")).toHaveValue("");
    expect(narrative.getByText("Not shown in the report")).toBeInTheDocument();
  });

  it("is read-only for an archived report", async () => {
    await openEditor(makeReport({ status: "archived" }));

    expect(screen.getByText("This report is archived.")).toBeInTheDocument();
    expect(screen.getByLabelText("Parcel size (acres)")).toBeDisabled();
  });

  it("shows not found", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async () =>
      jsonResponse({ error: { code: "not_found", message: "Report 4 not found." } }, 404),
    );
    renderApp("/reports/4/edit");
    expect(await screen.findByRole("heading", { name: "Report not found" })).toBeInTheDocument();
  });
});
