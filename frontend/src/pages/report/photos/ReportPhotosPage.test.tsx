import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import type { Schemas } from "../../../api/client";
import { jsonResponse, renderApp } from "../../../test/render";

type Photo = Schemas["Photo"];

const report = {
  id: 4,
  address: "PARK CITY | 9828 N SummitView Dr",
  status: "ready",
  current_version: 3 as number | null,
  override_count: 0,
  fields: {},
  overrides: [],
  cover: { source: "streetview", upload_url: null as string | null, photo: null as string | null },
};

function photo(key: string, layer: string, label: string, caption: string | null = null): Photo {
  return { key, layer, label, caption, url: `/files/reports/4/v3/images/${key}.jpg` };
}

const PHOTOS = [
  photo("note-4/1", "general_notes", "General note 1", "Dense oak stand"),
  photo("note-4/2", "general_notes", "General note 1", "Dense oak stand"),
  photo("marker-12/1", "observations", "Marker 2", "Woodpile against the deck"),
];

type Sent = { method: string; path: string; search: string; body?: unknown };

/** Fake the report, photos and cover photo API; `coverStatus` fails the cover request and
 * `slow` never answers the photos request. */
function mockApi(photos: Photo[] = PHOTOS, coverStatus = 200, start = report, slow = false) {
  const sent: Sent[] = [];
  let current = start;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const request = input as Request;
    const { pathname: path, search } = new URL(request.url);
    const body: unknown = request.method === "GET" ? undefined : await request.json();
    sent.push({ method: request.method, path, search, body });
    if (path === "/api/v1/reports/4") return jsonResponse(current);
    if (path === "/api/v1/reports/4/photos") {
      return slow ? new Promise<Response>(() => {}) : jsonResponse({ photos });
    }
    if (path === "/api/v1/reports/4/cover/photo") {
      if (coverStatus !== 200) {
        return jsonResponse({ error: { code: "conflict", message: "Report 4 is archived." } }, 409);
      }
      const key = (body as Schemas["SelectCoverPhoto"]).photo;
      current = { ...current, cover: { source: "upload", upload_url: "/files/x.jpg", photo: key } };
      return jsonResponse(current);
    }
    return jsonResponse({ error: { code: "not_found", message: "Report 9 not found." } }, 404);
  });
  return sent;
}

describe("ReportPhotosPage", () => {
  it("groups the photos by layer", async () => {
    mockApi();
    renderApp("/reports/4/photos");

    const notes = await screen.findByRole("region", { name: "General notes" });
    expect(within(notes).getByRole("img", { name: "General note 1, photo 2" })).toBeInTheDocument();
    expect(within(notes).getAllByRole("listitem")).toHaveLength(2);
    expect(within(notes).getAllByText("Dense oak stand")).toHaveLength(2);
    const recommendations = screen.getByRole("region", { name: "Recommendations" });
    expect(within(recommendations).getByText("No photos in this layer.")).toBeInTheDocument();
    const observations = screen.getByRole("region", { name: "Observations" });
    expect(within(observations).getByText("Marker 2, photo 1")).toBeInTheDocument();
    expect(screen.getByText("Current cover: Google Street View")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Photos" })).toHaveClass("active");
  });

  it("selects a photo as the cover and marks it", async () => {
    const sent = mockApi();
    renderApp("/reports/4/photos");

    await userEvent.click(
      await screen.findByRole("button", { name: "Use Marker 2, photo 1 as the cover" }),
    );

    expect(sent.at(-1)).toEqual({
      method: "PUT",
      path: "/api/v1/reports/4/cover/photo",
      search: "",
      body: { photo: "marker-12/1" },
    });
    expect(await screen.findByRole("status")).toHaveTextContent(
      "Cover set to Marker 2, photo 1. Regenerate to update the report.",
    );
    const chosen = screen.getByText("Marker 2, photo 1").closest("li")!;
    expect(within(chosen).getByText("Cover")).toBeInTheDocument();
    expect(within(chosen).queryByRole("button")).not.toBeInTheDocument();
    expect(screen.getByText("Current cover: Marker 2, photo 1")).toBeInTheDocument();
  });

  it("shows why the cover could not be changed", async () => {
    mockApi(PHOTOS, 409);
    renderApp("/reports/4/photos");

    await userEvent.click(
      await screen.findByRole("button", { name: "Use General note 1, photo 1 as the cover" }),
    );

    expect(await screen.findByRole("alert")).toHaveTextContent("Report 4 is archived.");
    expect(screen.getByText("Current cover: Google Street View")).toBeInTheDocument();
  });

  it("says when the version has no photos", async () => {
    mockApi([]);
    renderApp("/reports/4/photos");

    expect(await screen.findByRole("heading", { name: "No photos" })).toBeInTheDocument();
    expect(screen.getByText(/The current version has no photos/)).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Observations" })).not.toBeInTheDocument();
  });

  it("refreshes the photos from ArcGIS before the first version", async () => {
    const sent = mockApi(PHOTOS, 200, { ...report, current_version: null });
    renderApp("/reports/4/photos");

    await userEvent.click(await screen.findByRole("button", { name: "Refresh from ArcGIS" }));

    await screen.findByRole("region", { name: "General notes" });
    const lists = sent.filter((s) => s.path === "/api/v1/reports/4/photos");
    expect(lists.map((s) => s.search)).toEqual(["", "?refresh=true"]);
  });

  it("shows the page while the photos are fetched from ArcGIS", async () => {
    mockApi(PHOTOS, 200, { ...report, current_version: null }, true);
    renderApp("/reports/4/photos");

    expect(await screen.findByRole("status")).toHaveTextContent("Fetching the photos from ArcGIS…");
    expect(screen.getByRole("link", { name: "Photos" })).toHaveClass("active");
    expect(screen.queryByRole("button", { name: "Refresh from ArcGIS" })).not.toBeInTheDocument();
  });

  it("has no Refresh once the report has a version", async () => {
    mockApi();
    renderApp("/reports/4/photos");

    await screen.findByRole("region", { name: "General notes" });
    expect(screen.queryByRole("button", { name: "Refresh from ArcGIS" })).not.toBeInTheDocument();
  });

  it("says ArcGIS has no photos before the first version", async () => {
    mockApi([], 200, { ...report, current_version: null });
    renderApp("/reports/4/photos");

    expect(await screen.findByText(/ArcGIS has no photos/)).toBeInTheDocument();
  });

  it("shows a not-found page for an unknown report", async () => {
    mockApi();
    renderApp("/reports/9/photos");

    expect(await screen.findByRole("heading", { name: "Report not found" })).toBeInTheDocument();
  });
});
