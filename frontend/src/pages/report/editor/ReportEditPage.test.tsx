import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import type { Schemas } from "../../../api/client";
import { jsonResponse, renderApp } from "../../../test/render";
import { formatDateTime } from "../../../lib/format";

type Report = Schemas["ReportDetail"];
type FieldValue = Schemas["FieldValue"];

const LIMITS = { min: null, max: null, min_length: null, max_length: null };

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
    ...LIMITS,
    ...extra,
  };
}

function makeReport(overrides: Partial<Report> = {}): Report {
  return {
    id: 4,
    objectid: 410,
    address: "PARK CITY | 9828 N SummitView Dr",
    profile: "eagle_cove",
    template: "home",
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
      parcel_acres: fieldValue("Parcel size (acres)", "version", "number", 0.42, { min: 0 }),
      in_wui_zone: fieldValue("In WUI zone", "version", "boolean", true),
      fire_station_name: fieldValue("Nearest fire station", "version", "string", "Station 33", {
        min_length: 1,
        max_length: 200,
      }),
      site_slope_building_deg: fieldValue("Slope at building (°)", "version", "number", 8.4, {
        min: 0,
        max: 90,
      }),
      notes: fieldValue("Internal notes", "annotation", "text", null, { max_length: 10000 }),
    },
    cover: { source: "streetview", upload_url: null },
    map: {
      show_parcels: null,
      show_footprints: null,
      zoom: null,
      effective: { show_parcels: true, show_footprints: true, zoom: 18 },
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

/** The AI summary of a report with AI summary fields: their state follows their hand edits. */
function summaryOf(report: Report): Schemas["AISummary"] {
  const part = (name: string) => {
    const field = report.fields[`summary_${name}`];
    const text = String(field?.value ?? "");
    const state = field?.overridden ? "ai-edited-by-human" : "ai";
    return { field: `summary:${name}`, text, ai_text: String(field?.source ?? ""), state };
  };
  if (report.fields.summary_conclusion?.value == null) {
    return { enabled: true, job: null, result: null };
  }
  return {
    enabled: true,
    job: null,
    result: {
      result_id: 1,
      prompt_version: "v1",
      model: "claude-sonnet-5-5",
      created_at: "2026-10-11T09:00:00+00:00",
      rating_band: "Moderate",
      stale: false,
      strengths: part("strengths"),
      improvements: part("improvements"),
      conclusion: part("conclusion"),
    },
  };
}

/** The AI edit the editor loads; a test sets it to one with a result. */
let aiEdit: Schemas["AIEdit"] = { enabled: false, job: null, result: null };

/** Fake the API: GET and PATCH the report (PATCH applies the overrides), regenerate, versions. */
function mockApi(report = makeReport(), patch?: (body: unknown) => Response | undefined) {
  const requests: { method: string; path: string; body?: unknown }[] = [];
  let current = report;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const request = input as Request;
    const path = new URL(request.url).pathname;
    const body = request.method === "GET" ? undefined : await request.clone().json();
    requests.push({ method: request.method, path, body });
    if (path === `/api/v1/reports/${current.id}` && request.method === "PATCH") {
      const answer = patch?.(body);
      if (answer) return answer;
      const fields = { ...current.fields };
      for (const [name, value] of Object.entries((body as Schemas["UpdateReport"]).overrides)) {
        const field = fields[name]!;
        fields[name] =
          value === null
            ? { ...field, override: null, value: field.source, overridden: false }
            : { ...field, override: value, value, overridden: true };
      }
      const overridden = Object.entries(fields).filter(([, f]) => f.overridden);
      current = {
        ...current,
        fields,
        override_count: overridden.length,
        overrides: overridden.map(([name, f]) => ({
          field: name,
          value: f.override,
          created_by: null,
          created_at: "2026-10-11T09:00:00+00:00",
          updated_at: "2026-10-11T09:00:00+00:00",
        })),
      };
      return jsonResponse(current);
    }
    if (path === `/api/v1/reports/${current.id}`) return jsonResponse(current);
    if (path === `/api/v1/reports/${current.id}/regenerate`) {
      return jsonResponse({ id: 9, type: "regenerate_report", status: "queued" }, 202);
    }
    if (path === `/api/v1/reports/${current.id}/ai/edit`) return jsonResponse(aiEdit);
    if (path === `/api/v1/reports/${current.id}/ai/edit/text`) return jsonResponse(aiEdit);
    if (path === `/api/v1/reports/${current.id}/ai/summary`)
      return jsonResponse(summaryOf(current));
    if (path === `/api/v1/reports/${current.id}/photos`) {
      return jsonResponse({
        photos: [
          {
            key: "note-4/1",
            layer: "general_notes",
            label: "General note 1",
            url: "/files/n1.jpg",
          },
          {
            key: "note-4/2",
            layer: "general_notes",
            label: "General note 1",
            url: "/files/n2.jpg",
          },
          { key: "marker-7/1", layer: "observations", label: "Marker 1", url: "/files/m1.jpg" },
        ],
      });
    }
    if (path === `/api/v1/reports/${current.id}/versions`) {
      return jsonResponse({ data: [], meta: { page: 1, per_page: 100, total: 0, total_pages: 0 } });
    }
    return jsonResponse({ error: { code: "not_found", message: `No route ${path}` } }, 404);
  });
  return {
    requests,
    patches: () => requests.filter((r) => r.method === "PATCH").map((r) => r.body),
  };
}

async function openEditor(report?: Report, patch?: (body: unknown) => Response | undefined) {
  const api = mockApi(report, patch);
  const view = renderApp("/reports/4/edit");
  await screen.findByRole("heading", { name: "Report fields" });
  return { ...api, ...view };
}

describe("report editor", () => {
  it("shows every editable field with its current value, grouped", async () => {
    await openEditor();

    expect(screen.getByRole("heading", { level: 1, name: "9828 N SummitView Dr" })).toBeVisible();
    expect(screen.getByRole("link", { name: /Edit fields/ })).toHaveClass("active");

    const scores = within(screen.getByRole("group", { name: "Scores" }));
    expect(scores.getByRole("textbox", { name: /^Zone 2/ })).toHaveValue("6");
    const property = within(screen.getByRole("group", { name: "Property" }));
    expect(property.getByLabelText(/^Parcel size \(acres\)/)).toHaveValue("0.42");
    expect(property.getByLabelText(/^In WUI zone/)).toHaveValue("true");
    expect(property.getByLabelText(/^Nearest fire station/)).toHaveValue("Station 33");
    expect(property.getByLabelText(/^Slope at building \(°\)/)).toHaveValue("8.4");
    expect(property.getByText("0 to 90")).toBeInTheDocument();
    const narrative = within(screen.getByRole("group", { name: "Narrative" }));
    expect(narrative.getByLabelText(/^Internal notes/)).toHaveValue("");
    expect(narrative.getByText("Not shown in the report")).toBeInTheDocument();

    expect(screen.getByText("No unsaved changes")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();
  });

  it("marks overridden fields with the source value and who edited them", async () => {
    await openEditor();

    const label = screen.getByText("Zone 2").closest("label")!;
    expect(within(label).getByText("Edited")).toBeInTheDocument();
    const source = label.parentElement!.querySelector(".source")!;
    expect(source).toHaveTextContent(
      `Source value 9 · edited by P. Murray on ${formatDateTime("2026-10-10T15:00:00+00:00")}`,
    );
    expect(source.querySelector("s")).toHaveTextContent("9");
    expect(screen.getAllByRole("button", { name: /to source/ })).toHaveLength(1);
  });

  it("validates on blur and blocks saving invalid values", async () => {
    const { patches } = await openEditor();

    const slope = screen.getByLabelText(/^Slope at building \(°\)/);
    await userEvent.clear(slope);
    await userEvent.type(slope, "95");
    await userEvent.tab();
    expect(screen.getByText("Enter 0 to 90")).toBeInTheDocument();
    expect(slope).toHaveAttribute("aria-invalid", "true");
    expect(screen.getByText(/1 unsaved change/).parentElement).toHaveTextContent(
      "1 unsaved change · 1 error",
    );

    const zone = screen.getByRole("textbox", { name: /^Zone 2/ });
    await userEvent.clear(zone);
    await userEvent.type(zone, "5.5");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(screen.getByText("Enter a whole number")).toBeInTheDocument();
    expect(patches()).toEqual([]);
  });

  it("saves only the changed fields and offers to regenerate", async () => {
    const { patches, router } = await openEditor();

    const acres = screen.getByLabelText(/^Parcel size \(acres\)/);
    await userEvent.clear(acres);
    await userEvent.type(acres, "0.5");
    await userEvent.selectOptions(screen.getByLabelText(/^In WUI zone/), "false");
    // Typed back to its current value: not a change.
    const station = screen.getByLabelText(/^Nearest fire station/);
    await userEvent.type(station, "x");
    await userEvent.type(station, "{Backspace}");
    expect(
      screen
        .getAllByText("Unsaved", { selector: ".tag" })
        .map((tag) => tag.closest("label")?.htmlFor),
    ).toEqual(["field-parcel_acres", "field-in_wui_zone"]);

    await userEvent.click(screen.getByRole("button", { name: "Save" }));

    const snack = await screen.findByText("Saved. Regenerate to update the report.");
    expect(patches()).toEqual([{ overrides: { parcel_acres: 0.5, in_wui_zone: false } }]);
    expect(screen.getByRole("textbox", { name: /^Parcel size/ })).toHaveValue("0.5");
    expect(screen.getByText("No unsaved changes")).toBeInTheDocument();
    expect(screen.getAllByText("Edited")).toHaveLength(3);
    expect(screen.getByRole("link", { name: /Edit fields/ })).toHaveTextContent("3");

    await userEvent.click(within(snack).getByRole("button", { name: "Regenerate" }));
    await waitFor(() => expect(router.state.location.pathname).toBe("/reports/4"));
  });

  it("does not offer to regenerate after saving only internal notes", async () => {
    const { requests } = await openEditor();

    await userEvent.type(screen.getByLabelText(/^Internal notes/), "Check the deck.");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));

    expect(await screen.findByText("Saved.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Regenerate" })).not.toBeInTheDocument();
    expect(requests.find((r) => r.method === "PATCH")?.body).toEqual({
      overrides: { notes: "Check the deck." },
    });
  });

  it("shows the server's validation errors on their fields", async () => {
    await openEditor(undefined, () =>
      jsonResponse(
        {
          error: {
            code: "validation_error",
            message: "Invalid request.",
            details: { json: { overrides: { fire_station_name: ["Too long."] } } },
          },
        },
        422,
      ),
    );

    await userEvent.type(screen.getByLabelText(/^Nearest fire station/), " North");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));

    expect(await screen.findByText("Too long.")).toBeInTheDocument();
    expect(screen.getByLabelText(/^Nearest fire station/)).toHaveValue("Station 33 North");
  });

  it("resets a field to its source value and saves at once", async () => {
    const { patches } = await openEditor();

    await userEvent.click(screen.getByRole("button", { name: "Reset Zone 2 to source" }));

    expect(await screen.findByText(/Reset to source\. Regenerate/)).toBeInTheDocument();
    expect(patches()).toEqual([{ overrides: { score_z2: null } }]);
    expect(screen.getByRole("textbox", { name: /^Zone 2/ })).toHaveValue("9");
    expect(screen.queryByText("Edited")).not.toBeInTheDocument();
  });

  it("saves and regenerates in one step", async () => {
    const { requests, router } = await openEditor();

    await userEvent.type(screen.getByLabelText(/^Nearest fire station/), " North");
    await userEvent.click(screen.getByRole("button", { name: "Save and regenerate" }));

    await waitFor(() => expect(router.state.location.pathname).toBe("/reports/4"));
    expect(requests.filter((r) => r.method !== "GET")).toEqual([
      {
        method: "PATCH",
        path: "/api/v1/reports/4",
        body: { overrides: { fire_station_name: "Station 33 North" } },
      },
      { method: "POST", path: "/api/v1/reports/4/regenerate", body: { resync: false } },
    ]);
  });

  it("asks before leaving with unsaved changes", async () => {
    const { router } = await openEditor();

    await userEvent.type(screen.getByLabelText(/^Internal notes/), "draft");
    await userEvent.click(screen.getByRole("link", { name: "Preview" }));

    const dialog = screen.getByRole("dialog", { name: "Discard 1 unsaved change?" });
    await userEvent.click(within(dialog).getByRole("button", { name: "Keep editing" }));
    expect(router.state.location.pathname).toBe("/reports/4/edit");
    expect(screen.getByLabelText(/^Internal notes/)).toHaveValue("draft");

    await userEvent.click(screen.getByRole("link", { name: "Preview" }));
    await userEvent.click(screen.getByRole("button", { name: "Discard" }));
    expect(router.state.location.pathname).toBe("/reports/4");
  });

  it("warns before the tab closes with unsaved changes", async () => {
    await openEditor();
    const unload = () => {
      const event = new Event("beforeunload", { cancelable: true });
      window.dispatchEvent(event);
      return event.defaultPrevented;
    };

    expect(unload()).toBe(false);
    await userEvent.type(screen.getByLabelText(/^Internal notes/), "draft");
    expect(unload()).toBe(true);
  });

  it("cancel discards the changes and returns to the report", async () => {
    const { patches, router } = await openEditor();

    await userEvent.type(screen.getByLabelText(/^Internal notes/), "draft");
    await userEvent.click(screen.getByRole("button", { name: "Cancel" }));

    expect(router.state.location.pathname).toBe("/reports/4");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(patches()).toEqual([]);
  });

  it("is read-only for an archived report", async () => {
    await openEditor(makeReport({ status: "archived" }));

    expect(screen.getByText("This report is archived.")).toBeInTheDocument();
    expect(screen.getByLabelText(/^Parcel size \(acres\)/)).toBeDisabled();
    expect(screen.getByRole("button", { name: "Reset Zone 2 to source" })).toBeDisabled();
    expect(screen.queryByRole("button", { name: "Save" })).not.toBeInTheDocument();
  });

  it("shows not found and load errors", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async () =>
      jsonResponse({ error: { code: "not_found", message: "Report 4 not found." } }, 404),
    );
    renderApp("/reports/4/edit");
    expect(await screen.findByRole("heading", { name: "Report not found" })).toBeInTheDocument();
  });
});

describe("item scores", () => {
  it("are grouped by report section and picked from their scale", async () => {
    const item = (label: string, group: string, max: number, source: number) =>
      fieldValue(label, "attributes", "integer", source, { min: 0, max, group });
    const report = makeReport({
      fields: {
        ...makeReport().fields,
        st_garage_gaps: item(
          "Garage door gaps visible",
          "Structural Hardening and Ember Resistance",
          1,
          0,
        ),
        z1_comb_landscape: item("Combustible landscaping vegetation present", "Zone 1", 3, 2),
        z1_mulch: item("Bark mulch or combustible ground cover present", "Zone 1", 1, -2),
      },
    });
    const { patches } = await openEditor(report);

    const zone1 = screen.getByRole("group", { name: "Zone 1 items" });
    const landscape = within(zone1).getByLabelText(/^Combustible landscaping/);
    expect(landscape).toHaveDisplayValue("2 – Moderate");
    expect(
      within(landscape)
        .getAllByRole("option")
        .map((o) => o.textContent),
    ).toEqual(["0 – No", "1 – Low", "2 – Moderate", "3 – High"]);
    // A source value off the scale still shows.
    expect(within(zone1).getByLabelText(/^Bark mulch/)).toHaveDisplayValue("-2");
    const garage = screen.getByLabelText(/^Garage door gaps/);
    expect(
      within(garage)
        .getAllByRole("option")
        .map((o) => o.textContent),
    ).toEqual(["0 – No", "1 – Yes"]);

    await userEvent.selectOptions(garage, "1");
    await userEvent.selectOptions(landscape, "0");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));

    await screen.findByText("Saved. Regenerate to update the report.");
    expect(patches()).toEqual([{ overrides: { st_garage_gaps: 1, z1_comb_landscape: 0 } }]);
  });
});

describe("section scores", () => {
  it("say when they follow edited item scores", async () => {
    const report = makeReport({
      fields: {
        score_z1: fieldValue("Zone 1", "attributes", "integer", 4, { value: 6 }),
        score_z3: fieldValue("Zone 3", "attributes", "integer", 2),
      },
      overrides: [],
    });
    await openEditor(report);

    expect(screen.getByLabelText(/^Zone 1/)).toHaveValue("6");
    expect(screen.getByText("Follows the edited items · ArcGIS value 4")).toBeInTheDocument();
    expect(screen.getAllByText("From ArcGIS")).toHaveLength(1);
  });
});

describe("edited internal notes", () => {
  it("say they are not shown in the report instead of a source value", async () => {
    const report = makeReport();
    report.fields.notes = { ...report.fields.notes!, override: "x", value: "x", overridden: true };
    await openEditor(report);

    const source = screen.getByText(/^Internal notes/).closest("label")!.parentElement!;
    expect(source.querySelector(".source")).toHaveTextContent("Not shown in the report");
    expect(source.querySelector(".source s")).toBeNull();
  });
});

describe("AI summary fields", () => {
  const conclusion = fieldValue("Conclusion", "ai", "text", "The home has low risk.", {
    max_length: 10000,
  });

  it("show the AI badge instead of the Edited tag, and a hand edit updates it", async () => {
    const report = makeReport();
    report.fields = { ...report.fields, summary_conclusion: conclusion };
    const { patches } = await openEditor(report);

    const input = await screen.findByLabelText("Conclusion");
    const row = input.closest(".field-row") as HTMLElement;
    expect(await within(row).findByText("AI")).toBeInTheDocument();
    expect(within(row).getByRole("tooltip")).toHaveTextContent("No one has changed it");

    await userEvent.type(input, " Keep the gutters clear.");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));

    expect(patches()).toEqual([
      { overrides: { summary_conclusion: "The home has low risk. Keep the gutters clear." } },
    ]);
    expect(await within(row).findByText("AI, edited")).toBeInTheDocument();
    expect(within(row).queryByText("AI")).not.toBeInTheDocument();
    expect(within(row).queryByText("Edited")).not.toBeInTheDocument();
  });

  it("show no badge when the report has no AI summary", async () => {
    const report = makeReport();
    report.fields = { ...report.fields, summary_conclusion: { ...conclusion, value: null } };
    const { requests } = await openEditor(report);

    await waitFor(() =>
      expect(requests.map((r) => r.path)).toContain("/api/v1/reports/4/ai/summary"),
    );
    expect(screen.queryByRole("tooltip")).not.toBeInTheDocument();
  });
});

describe("report text", () => {
  it("comes first, and Save saves the edited text of accepted AI edits", async () => {
    const text = "Clear the needles under the deck.";
    const finding = {
      field: "item:p1:finding",
      original: "needles under deck",
      polished: text,
      text,
      state: "ai",
      accepted: true,
    };
    aiEdit = {
      enabled: true,
      job: null,
      result: {
        result_id: 3,
        status: "accepted",
        prompt_version: "v1",
        model: "claude-sonnet-5-5",
        created_at: "2026-10-11T09:00:00+00:00",
        stale: false,
        flags: [],
        items: [
          {
            id: "p1",
            type: "polygon",
            number: 1,
            finding,
            recommendation: { ...finding, field: "item:p1:recommendation" },
          },
        ],
        notes: [],
        sections: [],
      },
    };
    const { requests } = await openEditor();
    const cards = screen.getAllByRole("heading", { level: 2 }).map((h) => h.textContent);
    expect(cards.slice(0, 2)).toEqual(["Report text", "Report fields"]);

    const polygon = await screen.findByRole("region", { name: "Polygon 1" });
    const input = within(polygon).getByRole("textbox", { name: "Finding" });
    await userEvent.type(input, " Now.");
    expect(screen.getByText("1 unsaved change")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() =>
      expect(requests.filter((r) => r.method === "POST")).toEqual([
        expect.objectContaining({
          path: "/api/v1/reports/4/ai/edit/text",
          body: { texts: { "item:p1:finding": `${text} Now.` } },
        }),
      ]),
    );
    expect(requests.some((r) => r.method === "PATCH")).toBe(false);
    expect(await screen.findByText("No unsaved changes")).toBeInTheDocument();
    aiEdit = { enabled: false, job: null, result: null };
  });

  it("badges a section Recommendations field with its AI edit state", async () => {
    const report = makeReport();
    report.fields = {
      ...report.fields,
      "section:zone_1:recommendations": fieldValue(
        "Zone 1 recommendations",
        "section",
        "text",
        "Rake.",
      ),
    };
    aiEdit = {
      enabled: true,
      job: null,
      result: {
        result_id: 3,
        status: "accepted",
        prompt_version: "v2",
        model: "claude-sonnet-5-5",
        created_at: "2026-10-11T09:00:00+00:00",
        stale: false,
        flags: [],
        items: [],
        notes: [],
        sections: [
          {
            id: "zone_1",
            recommendations: {
              field: "section:zone_1:recommendations",
              original: "Rake.",
              polished: "Rake the needles.",
              text: "Rake the needles.",
              state: "ai",
              accepted: true,
            },
          },
        ],
      },
    };
    await openEditor(report);

    const fields = screen.getByRole("region", { name: "Report fields" });
    const group = await within(fields).findByRole("group", { name: "Recommendations" });
    expect(await within(group).findByText("AI")).toBeInTheDocument();
    aiEdit = { enabled: false, job: null, result: null };
  });
});

describe("lot condition photos", () => {
  const lotReport = () =>
    makeReport({
      template: "vacant_land",
      overrides: [],
      fields: {
        "photo:note-4/1": fieldValue("General note 1 photo 1", "photo", "boolean", true),
        "photo:note-4/2": fieldValue("General note 1 photo 2", "photo", "boolean", true),
      },
    });

  it("show each general note photo with a Show in report checkbox, and save hiding one", async () => {
    const { patches } = await openEditor(lotReport());

    const group = within(screen.getByRole("group", { name: "Lot condition photos" }));
    expect(await group.findByRole("img", { name: "General note 1 photo 2" })).toHaveAttribute(
      "src",
      "/files/n2.jpg",
    );
    expect(group.getAllByText("From the general notes")).toHaveLength(2);
    const second = group.getByRole("checkbox", { name: /General note 1 photo 2/ });
    expect(second).toBeChecked();

    await userEvent.click(second);
    expect(second).not.toBeChecked();
    expect(screen.getByText("Unsaved", { selector: ".tag" }).closest("label")?.htmlFor).toBe(
      "field-photo:note-4/2",
    );
    await userEvent.click(screen.getByRole("button", { name: "Save" }));

    await screen.findByText("Saved. Regenerate to update the report.");
    expect(patches()).toEqual([{ overrides: { "photo:note-4/2": false } }]);
    expect(group.getByRole("checkbox", { name: /General note 1 photo 2/ })).not.toBeChecked();
    expect(group.getByText("Edited")).toBeInTheDocument();
  });

  it("are not fetched for reports without them", async () => {
    const { requests } = await openEditor();
    expect(requests.some((r) => r.path.endsWith("/photos"))).toBe(false);
  });
});
