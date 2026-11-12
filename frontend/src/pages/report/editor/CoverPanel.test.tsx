import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import type { Schemas } from "../../../api/client";
import { jsonResponse, renderApp } from "../../../test/render";

type Report = Schemas["ReportDetail"];
type Version = Schemas["ReportVersion"];

const STREETVIEW = "/files/reports/4/v3/images/streetview.jpg";
const UPLOAD = "/files/reports/4/cover/abc.png";

function makeVersion(streetviewStatus: string): Version {
  const ok = streetviewStatus === "OK";
  return {
    version: 3,
    report_id: 4,
    created_at: "2026-10-10T15:00:00+00:00",
    streetview_status: streetviewStatus,
    historical_fires: [],
    locations_of_concern: [],
    lookup_failures: [],
    assets: {
      map_image: null,
      streetview_image: ok ? STREETVIEW : null,
      cover_image: ok ? STREETVIEW : null,
    },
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
    override_count: 0,
    created_at: "2026-09-30T10:00:00+00:00",
    updated_at: "2026-10-10T15:03:00+00:00",
    version_count: 3,
    version: makeVersion("OK"),
    fields: {},
    overrides: [],
    cover: { source: "streetview", upload_url: null },
    map: {
      show_parcels: null,
      show_footprints: null,
      zoom: null,
      effective: { show_parcels: true, show_footprints: true, zoom: 18 },
    },
    ...overrides,
  };
}

type Sent = { method: string; path: string; body?: unknown };

/** Fake the report and cover API; `answer` can replace the response to a cover request. */
function mockApi(report: Report, answer?: (request: Sent) => Response | undefined) {
  const requests: Sent[] = [];
  let current = report;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const request = input as Request;
    const path = new URL(request.url).pathname;
    let body: unknown;
    if (path.endsWith("/cover/image")) body = (await request.formData()).get("image");
    else if (request.method !== "GET") body = await request.json();
    const sent = { method: request.method, path, body };
    requests.push(sent);
    const replaced = answer?.(sent);
    if (replaced) return replaced;
    if (path === "/api/v1/reports/4/cover/image") {
      current = { ...current, cover: { source: "upload", upload_url: UPLOAD } };
    } else if (path === "/api/v1/reports/4/cover") {
      const source = (body as Schemas["SelectCover"]).source;
      current = { ...current, cover: { ...current.cover, source } };
    } else if (path === "/api/v1/reports/4/regenerate") {
      return jsonResponse({ id: 9, type: "regenerate_report", status: "queued" }, 202);
    } else if (path !== "/api/v1/reports/4") {
      return jsonResponse({ error: { code: "not_found", message: `No route ${path}` } }, 404);
    }
    return jsonResponse(current);
  });
  return requests;
}

async function openPanel(report = makeReport(), answer?: (request: Sent) => Response | undefined) {
  const requests = mockApi(report, answer);
  renderApp("/reports/4/edit");
  const panel = within(await screen.findByRole("region", { name: "Cover image" }));
  return { requests, panel };
}

function png(name = "house.png", bytes = 100) {
  return new File([new Uint8Array(bytes)], name, { type: "image/png" });
}

describe("cover image panel", () => {
  it("shows the Street View cover with Street View already selected", async () => {
    const { panel } = await openPanel();

    expect(panel.getByRole("img", { name: "Selected cover image" })).toHaveAttribute(
      "src",
      STREETVIEW,
    );
    expect(panel.getByText("Google Street View")).toBeInTheDocument();
    expect(panel.getByRole("button", { name: "Use Google Street View" })).toBeDisabled();
    expect(panel.queryByRole("button", { name: "Use uploaded image" })).not.toBeInTheDocument();
  });

  it("uploads an image, shows it, and offers to regenerate", async () => {
    const { panel, requests } = await openPanel();

    const file = png();
    await userEvent.upload(panel.getByLabelText("Upload image"), file);

    await waitFor(() =>
      expect(panel.getByRole("img", { name: "Selected cover image" })).toHaveAttribute(
        "src",
        UPLOAD,
      ),
    );
    const sent = requests.find((r) => r.path === "/api/v1/reports/4/cover/image")!;
    expect(sent.method).toBe("PUT");
    expect((sent.body as Blob).size).toBe(file.size);
    expect(panel.getByText("Uploaded image")).toBeInTheDocument();
    expect(panel.getByLabelText("Replace image")).toBeInTheDocument();
    const status = screen.getByRole("status");
    expect(status).toHaveTextContent("Cover uploaded. Regenerate to update the report.");

    await userEvent.click(within(status).getByRole("button", { name: "Regenerate" }));
    await screen.findByRole("heading", { level: 1 });
    expect(requests.some((r) => r.path === "/api/v1/reports/4/regenerate")).toBe(true);
  });

  it("names a cover picked from the property photos and links to them", async () => {
    const { panel } = await openPanel(
      makeReport({ cover: { source: "upload", upload_url: UPLOAD, photo: "marker-12/1" } }),
    );

    expect(panel.getByText("Photo from the property")).toBeInTheDocument();
    expect(panel.getByLabelText("Upload image")).toBeInTheDocument();
    expect(panel.getByRole("link", { name: "Choose from photos" })).toHaveAttribute(
      "href",
      "/reports/4/photos",
    );
  });

  it("switches back to Street View and to the upload again", async () => {
    const { panel, requests } = await openPanel(
      makeReport({ cover: { source: "upload", upload_url: UPLOAD } }),
    );

    await userEvent.click(panel.getByRole("button", { name: "Use Google Street View" }));
    await waitFor(() =>
      expect(panel.getByRole("img", { name: "Selected cover image" })).toHaveAttribute(
        "src",
        STREETVIEW,
      ),
    );
    expect(screen.getByRole("status")).toHaveTextContent(
      "Cover set to Google Street View. Regenerate to update the report.",
    );

    await userEvent.click(panel.getByRole("button", { name: "Use uploaded image" }));
    await waitFor(() => expect(panel.getByText("Uploaded image")).toBeInTheDocument());
    expect(requests.filter((r) => r.path === "/api/v1/reports/4/cover").map((r) => r.body)).toEqual(
      [{ source: "streetview" }, { source: "upload" }],
    );
  });

  it("disables Street View with a note when it has no imagery", async () => {
    const { panel } = await openPanel(
      makeReport({
        version: makeVersion("ZERO_RESULTS"),
        cover: { source: "upload", upload_url: UPLOAD },
      }),
    );

    expect(panel.getByRole("button", { name: "Use Google Street View" })).toBeDisabled();
    expect(
      panel.getByText(/Google Street View has no imagery for this property/),
    ).toBeInTheDocument();
  });

  it("shows a placeholder when there is neither Street View imagery nor an upload", async () => {
    const { panel } = await openPanel(makeReport({ version: makeVersion("ZERO_RESULTS") }));

    expect(panel.queryByRole("img")).not.toBeInTheDocument();
    expect(panel.getByText("No Street View imagery")).toBeInTheDocument();
  });

  it("rejects files that are not JPEG or PNG, or too large, before uploading", async () => {
    const { panel, requests } = await openPanel();
    const input = panel.getByLabelText("Upload image");

    await userEvent.upload(input, new File(["x"], "notes.gif", { type: "image/gif" }), {
      applyAccept: false,
    });
    expect(panel.getByRole("alert")).toHaveTextContent("The image must be a JPEG or PNG file.");

    await userEvent.upload(input, png("big.png", 10 * 1024 * 1024 + 1));
    expect(panel.getByRole("alert")).toHaveTextContent("The image is larger than 10 MB.");
    expect(requests.some((r) => r.path.includes("/cover"))).toBe(false);
  });

  it("shows the API's message when the upload is rejected", async () => {
    const { panel } = await openPanel(makeReport(), (request) =>
      request.path.endsWith("/cover/image")
        ? jsonResponse(
            {
              error: {
                code: "validation_error",
                message: "Invalid request.",
                details: { files: { image: ["The image must be a JPEG or PNG file."] } },
              },
            },
            422,
          )
        : undefined,
    );

    await userEvent.upload(panel.getByLabelText("Upload image"), png());

    expect(await panel.findByRole("alert")).toHaveTextContent(
      "The image must be a JPEG or PNG file.",
    );
    expect(panel.getByText("Google Street View")).toBeInTheDocument();
  });

  it("shows other API errors from switching the cover", async () => {
    const { panel } = await openPanel(
      makeReport({ cover: { source: "upload", upload_url: UPLOAD } }),
      (request) =>
        request.path.endsWith("/cover")
          ? jsonResponse({ error: { code: "conflict", message: "Report 4 is archived." } }, 409)
          : undefined,
    );

    await userEvent.click(panel.getByRole("button", { name: "Use Google Street View" }));

    expect(await panel.findByRole("alert")).toHaveTextContent("Report 4 is archived.");
    expect(panel.getByText("Uploaded image")).toBeInTheDocument();
  });

  it("is disabled for an archived report", async () => {
    const { panel } = await openPanel(
      makeReport({ status: "archived", cover: { source: "streetview", upload_url: UPLOAD } }),
    );

    expect(panel.getByLabelText("Replace image")).toBeDisabled();
    expect(panel.getByRole("button", { name: "Use uploaded image" })).toBeDisabled();
  });
});
