import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import type { Schemas } from "../../../api/client";
import { jsonResponse, renderApp } from "../../../test/render";

type Report = Schemas["ReportDetail"];
type MapSettings = Schemas["MapSettings"];

const DEFAULTS = { show_parcels: true, show_footprints: true, zoom: 18 };

function makeMap(overrides: Partial<Omit<MapSettings, "effective">> = {}): MapSettings {
  const map = { show_parcels: null, show_footprints: null, zoom: null, ...overrides };
  return {
    ...map,
    effective: {
      show_parcels: map.show_parcels ?? DEFAULTS.show_parcels,
      show_footprints: map.show_footprints ?? DEFAULTS.show_footprints,
      zoom: map.zoom ?? DEFAULTS.zoom,
    },
  };
}

function makeReport(overrides: Partial<Report> = {}): Report {
  return {
    id: 4,
    objectid: 410,
    address: "PARK CITY | 9828 N SummitView Dr",
    project_id: 2,
    profile: "eagle_cove",
    template: "home",
    status: "ready",
    current_version: 3,
    override_count: 0,
    created_at: "2026-09-30T10:00:00+00:00",
    updated_at: "2026-10-10T15:03:00+00:00",
    version_count: 3,
    version: null,
    fields: {},
    overrides: [],
    cover: { source: "streetview", upload_url: null },
    map: makeMap(),
    ...overrides,
  };
}

type Sent = { method: string; path: string; body?: unknown };

/** Fake the report and map API; `answer` can replace the response to a map request. */
function mockApi(report: Report, answer?: (request: Sent) => Response | undefined) {
  const requests: Sent[] = [];
  let current = report;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const request = input as Request;
    const path = new URL(request.url).pathname;
    const body: unknown = request.method === "GET" ? undefined : await request.json();
    const sent = { method: request.method, path, body };
    requests.push(sent);
    const replaced = answer?.(sent);
    if (replaced) return replaced;
    if (path === "/api/v1/reports/4/map") {
      const { show_parcels, show_footprints, zoom } = current.map;
      const map = { show_parcels, show_footprints, zoom, ...(body as object) };
      current = { ...current, map: makeMap(map) };
      return jsonResponse(current.map);
    }
    if (path === "/api/v1/reports/4/regenerate") {
      return jsonResponse({ id: 9, type: "regenerate_report", status: "queued" }, 202);
    }
    if (path !== "/api/v1/reports/4") {
      return jsonResponse({ error: { code: "not_found", message: `No route ${path}` } }, 404);
    }
    return jsonResponse(current);
  });
  return requests;
}

async function openPanel(report = makeReport(), answer?: (request: Sent) => Response | undefined) {
  const requests = mockApi(report, answer);
  renderApp("/reports/4/edit");
  const panel = within(await screen.findByRole("region", { name: "Reference map" }));
  const sent = () => requests.filter((r) => r.path === "/api/v1/reports/4/map").map((r) => r.body);
  return { requests, panel, sent };
}

describe("reference map panel", () => {
  it("shows the effective settings, all using the project default", async () => {
    const { panel } = await openPanel();

    expect(panel.getByRole("checkbox", { name: "Show parcels" })).toBeChecked();
    expect(panel.getByRole("checkbox", { name: "Show building footprints" })).toBeChecked();
    expect(panel.getByRole("combobox", { name: "Zoom level" })).toHaveValue("18");
    expect(panel.getByRole("option", { name: "18 (project default)" })).toBeInTheDocument();
    expect(panel.getAllByRole("option").map((o) => o.textContent)).toEqual([
      "15",
      "16",
      "17",
      "18 (project default)",
      "19",
    ]);
    expect(panel.getAllByText("Uses the project default")).toHaveLength(3);
    expect(panel.queryByRole("button")).not.toBeInTheDocument();
  });

  it("previews the map with the current settings and reloads it when they change", async () => {
    const { panel } = await openPanel();
    const preview = panel.getByRole("img", { name: "Preview of the reference map" });
    const src = (img: HTMLElement) => new URL(img.getAttribute("src")!, "http://x");
    expect(src(preview).pathname).toBe("/api/v1/reports/4/map/image");
    expect(src(preview).search).toBe("?parcels=true&footprints=true&zoom=18");

    await userEvent.selectOptions(panel.getByRole("combobox", { name: "Zoom level" }), "16");

    await waitFor(() =>
      expect(src(panel.getByRole("img", { name: "Preview of the reference map" })).search).toBe(
        "?parcels=true&footprints=true&zoom=16",
      ),
    );
  });

  it("says when the preview could not be loaded", async () => {
    const { panel } = await openPanel();

    fireEvent.error(panel.getByRole("img", { name: "Preview of the reference map" }));

    expect(await panel.findByRole("alert")).toHaveTextContent(
      "The map preview could not be loaded.",
    );
    expect(panel.queryByRole("img")).not.toBeInTheDocument();
  });

  it("shows the preview as updating until the image for the current settings loads", async () => {
    const { panel } = await openPanel();
    const preview = () => panel.getByRole("img", { name: "Preview of the reference map" });
    const frame = () => preview().parentElement!;
    const live = () => panel.getByText("Updating map", { exact: true });
    expect(frame()).toHaveAttribute("aria-busy", "true");
    expect(panel.getByText("Updating map…")).toBeInTheDocument();
    expect(live()).toHaveAttribute("aria-live", "polite");

    fireEvent.load(preview());

    expect(frame()).toHaveAttribute("aria-busy", "false");
    expect(panel.queryByText("Updating map…")).not.toBeInTheDocument();
    expect(panel.queryByText("Updating map", { exact: true })).not.toBeInTheDocument();

    await userEvent.selectOptions(panel.getByRole("combobox", { name: "Zoom level" }), "16");

    await waitFor(() => expect(frame()).toHaveAttribute("aria-busy", "true"));
    expect(panel.getByText("Updating map…")).toBeInTheDocument();
    expect(live()).toBeInTheDocument();
    expect(preview()).toBeInTheDocument();

    fireEvent.load(preview());

    expect(frame()).toHaveAttribute("aria-busy", "false");
    expect(panel.queryByText("Updating map…")).not.toBeInTheDocument();
  });

  it("replaces the updating state with the error when the new preview fails", async () => {
    const { panel } = await openPanel();
    fireEvent.load(panel.getByRole("img", { name: "Preview of the reference map" }));

    await userEvent.click(panel.getByRole("checkbox", { name: "Show parcels" }));
    expect(await panel.findByText("Updating map…")).toBeInTheDocument();

    fireEvent.error(panel.getByRole("img", { name: "Preview of the reference map" }));

    expect(await panel.findByRole("alert")).toHaveTextContent(
      "The map preview could not be loaded.",
    );
    expect(panel.queryByText("Updating map…")).not.toBeInTheDocument();
    expect(panel.queryByText("Updating map", { exact: true })).not.toBeInTheDocument();
  });

  it("only counts the preview for the newest settings after two quick changes", async () => {
    const { panel } = await openPanel();
    const zoom = () => panel.getByRole("combobox", { name: "Zoom level" });
    const preview = () => panel.getByRole("img", { name: "Preview of the reference map" });
    fireEvent.load(preview());

    await userEvent.selectOptions(zoom(), "16");
    await waitFor(() => expect(zoom()).toBeEnabled());
    // The controls stay enabled while the preview loads.
    await userEvent.selectOptions(zoom(), "17");
    await waitFor(() => expect(preview().getAttribute("src")).toContain("zoom=17"));
    expect(panel.getByText("Updating map…")).toBeInTheDocument();

    fireEvent.load(preview());

    expect(panel.queryByText("Updating map…")).not.toBeInTheDocument();

    // Going back to settings whose preview loaded earlier still waits for the new image.
    await userEvent.selectOptions(zoom(), "16");
    expect(await panel.findByText("Updating map…")).toBeInTheDocument();
  });

  it("hides the parcels, offers to regenerate, and regenerates", async () => {
    const { panel, sent, requests } = await openPanel();

    await userEvent.click(panel.getByRole("checkbox", { name: "Show parcels" }));

    await waitFor(() =>
      expect(panel.getByRole("checkbox", { name: "Show parcels" })).not.toBeChecked(),
    );
    expect(sent()).toEqual([{ show_parcels: false }]);
    expect(panel.getByText("Custom")).toBeInTheDocument();
    const status = screen.getByRole("status");
    expect(status).toHaveTextContent("Parcels hidden. Regenerate to update the report.");

    await userEvent.click(within(status).getByRole("button", { name: "Regenerate" }));
    await screen.findByRole("heading", { level: 1 });
    expect(requests.some((r) => r.path === "/api/v1/reports/4/regenerate")).toBe(true);
  });

  it("toggles the building footprints", async () => {
    const { panel, sent } = await openPanel(
      makeReport({ map: makeMap({ show_footprints: false }) }),
    );
    const footprints = panel.getByRole("checkbox", { name: "Show building footprints" });
    expect(footprints).not.toBeChecked();

    await userEvent.click(footprints);

    await waitFor(() => expect(footprints).toBeChecked());
    expect(sent()).toEqual([{ show_footprints: true }]);
    expect(screen.getByRole("status")).toHaveTextContent("Building footprints shown.");
  });

  it("changes the zoom", async () => {
    const { panel, sent } = await openPanel();

    await userEvent.selectOptions(panel.getByRole("combobox", { name: "Zoom level" }), "16");

    await waitFor(() =>
      expect(panel.getByRole("combobox", { name: "Zoom level" })).toHaveValue("16"),
    );
    expect(sent()).toEqual([{ zoom: 16 }]);
    expect(panel.getByRole("option", { name: "18 (project default)" })).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent("Zoom set to 16.");
  });

  it("resets a setting to the project default", async () => {
    const { panel, sent } = await openPanel(
      makeReport({ map: makeMap({ zoom: 17, show_parcels: false }) }),
    );

    await userEvent.click(panel.getByRole("button", { name: "Use project default for zoom" }));

    await waitFor(() =>
      expect(panel.getByRole("combobox", { name: "Zoom level" })).toHaveValue("18"),
    );
    expect(sent()).toEqual([{ zoom: null }]);
    expect(screen.getByRole("status")).toHaveTextContent("Zoom: using the project default.");
    expect(panel.getByRole("button", { name: "Use project default for parcels" })).toBeEnabled();
    expect(panel.getAllByText("Uses the project default")).toHaveLength(2);
  });

  it("says default for a report without a project", async () => {
    const { panel } = await openPanel(
      makeReport({ project_id: null, map: makeMap({ show_parcels: false }) }),
    );

    expect(panel.getByRole("option", { name: "18 (default)" })).toBeInTheDocument();
    expect(panel.getByRole("button", { name: "Use default for parcels" })).toBeInTheDocument();
    expect(panel.getAllByText("Uses the default")).toHaveLength(2);
  });

  it("shows API errors and keeps the settings", async () => {
    const { panel } = await openPanel(makeReport(), (request) =>
      request.path.endsWith("/map")
        ? jsonResponse({ error: { code: "conflict", message: "Report 4 is archived." } }, 409)
        : undefined,
    );

    await userEvent.click(panel.getByRole("checkbox", { name: "Show parcels" }));

    expect(await panel.findByRole("alert")).toHaveTextContent("Report 4 is archived.");
    expect(panel.getByRole("checkbox", { name: "Show parcels" })).toBeChecked();
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
  });

  it("is disabled for an archived report", async () => {
    const { panel } = await openPanel(
      makeReport({ status: "archived", map: makeMap({ zoom: 17 }) }),
    );

    expect(panel.getByRole("checkbox", { name: "Show parcels" })).toBeDisabled();
    expect(panel.getByRole("combobox", { name: "Zoom level" })).toBeDisabled();
    expect(panel.getByRole("button", { name: "Use project default for zoom" })).toBeDisabled();
  });
});
