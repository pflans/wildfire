import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import type { Schemas } from "../../api/client";
import { jsonResponse, renderApp } from "../../test/render";
import { formatDateTime } from "../../lib/format";

type Report = Schemas["ReportDetail"];
type Version = Schemas["ReportVersionSummary"];
type VersionBody = Schemas["ReportVersion"];

function makeReport(overrides: Partial<Report> = {}): Report {
  return {
    id: 4,
    objectid: 410,
    address: "PARK CITY | 9828 N SummitView Dr",
    parcel_id: "SS-102",
    building_id: "B-0410",
    project_id: 2,
    profile: "eagle_cove",
    template: "home",
    status: "ready",
    current_version: 3,
    generated_at: "2026-10-10T15:03:00+00:00",
    risk_rate: "Low",
    total_score: 22,
    override_count: 2,
    created_at: "2026-09-30T10:00:00+00:00",
    updated_at: "2026-10-10T15:03:00+00:00",
    version_count: 3,
    source_synced_at: "2026-10-10T14:59:00+00:00",
    version: null,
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

function makeVersionBody(version: number): VersionBody {
  return {
    version,
    report_id: 4,
    created_at: `2026-10-0${version}T12:00:00+00:00`,
    historical_fires: [],
    locations_of_concern: [],
    lookup_failures: [],
    assets: { map_image: null, streetview_image: null, cover_image: null },
  };
}

function makeVersions(count = 3, storage = true): Version[] {
  return Array.from({ length: count }, (_, i) => {
    const n = count - i;
    return {
      version: n,
      generated_at: `2026-10-0${n}T12:00:00+00:00`,
      created_at: `2026-10-0${n}T12:00:00+00:00`,
      created_by: n === 3 ? "P. Murray" : null,
      storage_path: storage ? `reports/4/v${n}` : null,
    };
  });
}

type Handler = (request: Request) => Response | Promise<Response> | undefined;

/** Fake the API: each request goes to the first handler that answers it. */
function mockApi(
  { report = makeReport(), versions = makeVersions() } = {},
  ...handlers: Handler[]
) {
  const requests: Request[] = [];
  const fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const request = input as Request;
    requests.push(request);
    for (const handler of handlers) {
      const response = await handler(request);
      if (response) return response;
    }
    const path = new URL(request.url).pathname;
    if (path === `/api/v1/reports/${report.id}`) return jsonResponse(report);
    if (path === `/api/v1/reports/${report.id}/versions`) {
      return jsonResponse({
        data: versions,
        meta: { page: 1, per_page: 100, total: versions.length, total_pages: 1 },
      });
    }
    return jsonResponse({ error: { code: "not_found", message: `No route ${path}` } }, 404);
  });
  return { fetch, requests };
}

function on(method: string, path: string, response: () => Response): Handler {
  return (request) =>
    request.method === method && new URL(request.url).pathname === path ? response() : undefined;
}

describe("report detail", () => {
  it("shows the report, its metadata, and the current version's preview", async () => {
    mockApi();
    renderApp("/reports/4");

    expect(
      await screen.findByRole("heading", { level: 1, name: "9828 N SummitView Dr" }),
    ).toBeInTheDocument();
    expect(screen.getByText("2 edits")).toBeInTheDocument();

    const frame = screen.getByTitle("Report preview, version 3");
    expect(frame).toHaveAttribute("src", "/api/v1/reports/4/versions/3/preview/");
    expect(screen.getByRole("link", { name: "Open in new tab" })).toHaveAttribute(
      "href",
      "/api/v1/reports/4/versions/3/preview/",
    );

    const details = within(screen.getByRole("region", { name: "Details" }));
    expect(details.getByText("Ready")).toBeInTheDocument();
    expect(details.getByText("3 of 3 (current)")).toBeInTheDocument();
    expect(details.getByText(/by P\. Murray/)).toBeInTheDocument();
    expect(details.getByText(formatDateTime("2026-10-10T14:59:00+00:00"))).toBeInTheDocument();
    expect(details.getByText("SS-102")).toBeInTheDocument();
    expect(details.getByText("B-0410")).toBeInTheDocument();
    expect(details.getByRole("link", { name: "Project 2" })).toHaveAttribute("href", "/projects/2");
    // The AI summary is in the editor only.
    expect(screen.queryByRole("region", { name: "AI summary" })).toBeNull();
  });

  it("flags lookups that failed for the current version", async () => {
    const failure = "locations of concern lookup failed: Layer query failed: 403";
    mockApi({
      report: makeReport({
        version: { ...makeVersionBody(3), lookup_failures: [failure] },
      }),
    });
    renderApp("/reports/4");

    expect(await screen.findByText(/A data lookup failed for version 3\./)).toBeInTheDocument();
    expect(screen.getByText(failure)).toBeInTheDocument();
  });

  it("shows no lookup banner when every lookup worked", async () => {
    mockApi({ report: makeReport({ version: makeVersionBody(3) }) });
    renderApp("/reports/4");

    await screen.findByTitle("Report preview, version 3");
    expect(screen.queryByText(/lookups? failed/)).toBeNull();
  });

  it("switches versions with the selector and ?version=", async () => {
    mockApi();
    const { router } = renderApp("/reports/4?version=1");

    expect(await screen.findByTitle("Report preview, version 1")).toHaveAttribute(
      "src",
      "/api/v1/reports/4/versions/1/preview/",
    );
    expect(screen.getByText("1 of 3")).toBeInTheDocument();

    await userEvent.selectOptions(screen.getByRole("combobox", { name: "Version" }), "2");
    expect(router.state.location.search).toBe("?version=2");
    expect(screen.getByTitle("Report preview, version 2")).toBeInTheDocument();

    await userEvent.selectOptions(screen.getByRole("combobox", { name: "Version" }), "3");
    expect(router.state.location.search).toBe("");
    expect(screen.getByTitle("Report preview, version 3")).toBeInTheDocument();
  });

  it("exports the version shown", async () => {
    mockApi();
    renderApp("/reports/4?version=2");

    await userEvent.click(await screen.findByRole("button", { name: "Export" }));
    const menu = within(screen.getByRole("menu", { name: "Export" }));
    const view = menu.getByRole("menuitem", { name: "View PDF" });
    expect(view).toHaveAttribute(
      "href",
      "/api/v1/reports/4/versions/2/export?format=pdf&disposition=inline",
    );
    expect(view).toHaveAttribute("target", "_blank");
    expect(view).not.toHaveAttribute("download");
    const download = menu.getByRole("menuitem", { name: "Download PDF" });
    expect(download).toHaveAttribute("href", "/api/v1/reports/4/versions/2/export?format=pdf");
    expect(download).toHaveAttribute("download");
    expect(menu.getByRole("menuitem", { name: "HTML zip" })).toHaveAttribute(
      "href",
      "/api/v1/reports/4/versions/2/export?format=html",
    );
  });

  it("links Edit to the editor", async () => {
    mockApi();
    const { router } = renderApp("/reports/4");

    await userEvent.click(await screen.findByRole("link", { name: "Edit" }));
    expect(router.state.location.pathname).toBe("/reports/4/edit");
    expect(await screen.findByRole("heading", { name: "Report fields" })).toBeInTheDocument();
  });

  it("collapses Details and Scores and remembers them for this report", async () => {
    mockApi();
    const { unmount } = renderApp("/reports/4");

    await userEvent.click(await screen.findByRole("button", { name: "Details" }));
    const details = within(screen.getByRole("region", { name: "Details" }));
    expect(details.getByRole("button", { name: "Details" })).toHaveAttribute(
      "aria-expanded",
      "false",
    );
    expect(details.queryByText("SS-102")).not.toBeInTheDocument();
    expect(details.getByText("Version 3")).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "Scores" })).toHaveTextContent("Total score");
    unmount();

    renderApp("/reports/4");
    expect(await screen.findByRole("button", { name: "Details" })).toHaveAttribute(
      "aria-expanded",
      "false",
    );
    expect(screen.getByRole("button", { name: "Scores" })).toHaveAttribute("aria-expanded", "true");
    localStorage.clear();
  });

  it("regenerates, shows progress, and loads the new version", async () => {
    let polls = 0;
    let report = makeReport();
    let versions = makeVersions();
    const job = {
      id: 9,
      type: "regenerate_report",
      report_id: 4,
      payload: {},
      attempts: 1,
      max_attempts: 3,
      created_at: "2026-10-11T10:00:00+00:00",
    };
    const { requests } = mockApi(
      {},
      on("POST", "/api/v1/reports/4/regenerate", () =>
        jsonResponse({ ...job, status: "queued" }, 202),
      ),
      on("GET", "/api/v1/jobs/9", () => {
        polls++;
        if (polls === 1) {
          return jsonResponse({
            ...job,
            status: "running",
            progress: { stage: "map", completed: 2, total: 5 },
          });
        }
        report = makeReport({ current_version: 4, version_count: 4 });
        versions = makeVersions(4);
        return jsonResponse({ ...job, status: "succeeded", result: { version: 4 } });
      }),
      (request) => {
        const path = new URL(request.url).pathname;
        if (path === "/api/v1/reports/4") return jsonResponse(report);
        if (path === "/api/v1/reports/4/versions") {
          return jsonResponse({
            data: versions,
            meta: { page: 1, per_page: 100, total: versions.length, total_pages: 1 },
          });
        }
      },
    );
    renderApp("/reports/4?version=2");

    await userEvent.click(await screen.findByRole("button", { name: "Regenerate" }));
    await userEvent.click(
      within(screen.getByRole("dialog")).getByRole("button", { name: "Regenerate" }),
    );
    const post = requests.find((r) => r.method === "POST")!;
    expect(await post.json()).toEqual({ resync: false });
    expect(screen.getByRole("button", { name: "Regenerate" })).toBeDisabled();

    expect(await screen.findByText(/map, step 2 of 5/, {}, { timeout: 3000 })).toBeInTheDocument();
    expect(
      await screen.findByText("Version 4 generated.", {}, { timeout: 3000 }),
    ).toBeInTheDocument();
    expect(await screen.findByTitle("Report preview, version 4")).toBeInTheDocument();
  });

  it("shows why a regeneration cannot start", async () => {
    mockApi(
      {},
      on("POST", "/api/v1/reports/4/regenerate", () =>
        jsonResponse(
          { error: { code: "conflict", message: "Report 4 already has an active job." } },
          409,
        ),
      ),
    );
    renderApp("/reports/4");

    await userEvent.click(await screen.findByRole("button", { name: "Regenerate" }));
    await userEvent.click(
      within(screen.getByRole("dialog")).getByRole("button", { name: "Regenerate" }),
    );
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Report 4 already has an active job.",
    );
  });

  describe("regenerate dialog", () => {
    const JOB = {
      id: 9,
      type: "regenerate_report",
      report_id: 4,
      payload: {},
      attempts: 1,
      max_attempts: 3,
      created_at: "2026-10-11T10:00:00+00:00",
    };
    const queuedPost = () =>
      on("POST", "/api/v1/reports/4/regenerate", () =>
        jsonResponse({ ...JOB, status: "queued" }, 202),
      );
    const jobGet = () =>
      on("GET", "/api/v1/jobs/9", () =>
        jsonResponse({
          ...JOB,
          status: "running",
          progress: { stage: "resync", completed: 1, total: 4 },
        }),
      );
    const posts = (requests: Request[]) => requests.filter((r) => r.method === "POST");
    const openDialog = async () => {
      await userEvent.click(await screen.findByRole("button", { name: "Regenerate" }));
      return screen.getByRole("dialog", { name: "Regenerate this report?" });
    };
    const CHECKBOX = "Sync source data from ArcGIS first";

    it("opens a dialog without posting; Cancel and Escape close it", async () => {
      const { requests } = mockApi({}, queuedPost());
      renderApp("/reports/4");

      const dialog = await openDialog();
      expect(posts(requests)).toHaveLength(0);
      await userEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();

      await openDialog();
      await userEvent.keyboard("{Escape}");
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
      expect(posts(requests)).toHaveLength(0);
    });

    it("posts resync false by default for a synced default report", async () => {
      const report = makeReport({ profile: "default" });
      const { requests } = mockApi({ report }, queuedPost(), jobGet());
      renderApp("/reports/4");

      const dialog = await openDialog();
      expect(within(dialog).getByRole("checkbox", { name: CHECKBOX })).not.toBeChecked();
      await userEvent.click(within(dialog).getByRole("button", { name: "Regenerate" }));
      await waitFor(() => expect(posts(requests)).toHaveLength(1));
      expect(await posts(requests)[0]!.json()).toEqual({ resync: false });
      expect(await screen.findByText(/resync, step 1 of 4/, {}, { timeout: 3000 })).toBeVisible();
    });

    it("posts resync true when the checkbox is ticked", async () => {
      const { requests } = mockApi({ report: makeReport({ profile: "default" }) }, queuedPost());
      renderApp("/reports/4");

      const dialog = await openDialog();
      await userEvent.click(within(dialog).getByRole("checkbox", { name: CHECKBOX }));
      await userEvent.click(within(dialog).getByRole("button", { name: "Regenerate" }));
      await waitFor(() => expect(posts(requests)).toHaveLength(1));
      expect(await posts(requests)[0]!.json()).toEqual({ resync: true });
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });

    it("starts ticked when the property was never synced", async () => {
      const { requests } = mockApi(
        { report: makeReport({ profile: "default", source_synced_at: null }) },
        queuedPost(),
      );
      renderApp("/reports/4");

      const dialog = await openDialog();
      expect(within(dialog).getByRole("checkbox", { name: CHECKBOX })).toBeChecked();
      await userEvent.click(within(dialog).getByRole("button", { name: "Regenerate" }));
      await waitFor(() => expect(posts(requests)).toHaveLength(1));
      expect(await posts(requests)[0]!.json()).toEqual({ resync: true });
    });

    it("hides the checkbox for an eagle_cove report and posts resync false", async () => {
      const { requests } = mockApi(
        { report: makeReport({ profile: "eagle_cove", source_synced_at: null }) },
        queuedPost(),
      );
      renderApp("/reports/4");

      const dialog = await openDialog();
      expect(within(dialog).queryByRole("checkbox")).not.toBeInTheDocument();
      expect(
        within(dialog).getByText("Re-sync is not available for this report's profile."),
      ).toBeInTheDocument();
      await userEvent.click(within(dialog).getByRole("button", { name: "Regenerate" }));
      await waitFor(() => expect(posts(requests)).toHaveLength(1));
      expect(await posts(requests)[0]!.json()).toEqual({ resync: false });
    });

    it("hides the checkbox for a default report with a negative objectid", async () => {
      const { requests } = mockApi(
        { report: makeReport({ profile: "default", objectid: -3, source_synced_at: null }) },
        queuedPost(),
      );
      renderApp("/reports/4");

      const dialog = await openDialog();
      expect(within(dialog).queryByRole("checkbox")).not.toBeInTheDocument();
      expect(within(dialog).getByText(/Re-sync is not available/)).toBeInTheDocument();
      await userEvent.click(within(dialog).getByRole("button", { name: "Regenerate" }));
      await waitFor(() => expect(posts(requests)).toHaveLength(1));
      expect(await posts(requests)[0]!.json()).toEqual({ resync: false });
    });

    it("keeps resync available for objectid 0", async () => {
      mockApi({ report: makeReport({ profile: "default", objectid: 0 }) });
      renderApp("/reports/4");

      const dialog = await openDialog();
      expect(within(dialog).getByRole("checkbox", { name: CHECKBOX })).toBeInTheDocument();
    });

    it("says how many edits are kept, and nothing when there are none", async () => {
      mockApi({ report: makeReport({ override_count: 3 }) });
      const first = renderApp("/reports/4");
      let dialog = await openDialog();
      expect(dialog).toHaveTextContent("3 edits are kept and applied on top of the new data.");
      first.unmount();
      vi.restoreAllMocks();

      mockApi({ report: makeReport({ override_count: 0 }) });
      renderApp("/reports/4");
      dialog = await openDialog();
      expect(dialog).not.toHaveTextContent(/edit/i);
    });

    it("retries a failed generation directly with resync false", async () => {
      const { requests } = mockApi(
        { report: makeReport({ status: "failed", profile: "default", source_synced_at: null }) },
        queuedPost(),
      );
      renderApp("/reports/4");

      await userEvent.click(await screen.findByRole("button", { name: "Retry" }));
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
      await waitFor(() => expect(posts(requests)).toHaveLength(1));
      expect(await posts(requests)[0]!.json()).toEqual({ resync: false });
    });
  });

  it("archives after confirmation, then offers only Restore", async () => {
    let report = makeReport();
    const { requests } = mockApi(
      {},
      on("DELETE", "/api/v1/reports/4", () => {
        report = makeReport({ status: "archived" });
        return jsonResponse(report);
      }),
      on("POST", "/api/v1/reports/4/restore", () => {
        report = makeReport();
        return jsonResponse(report);
      }),
      on("GET", "/api/v1/reports/4", () => jsonResponse(report)),
    );
    renderApp("/reports/4");

    await userEvent.click(await screen.findByRole("button", { name: "More actions" }));
    await userEvent.click(screen.getByRole("menuitem", { name: "Archive…" }));
    const dialog = screen.getByRole("dialog", { name: "Archive this report?" });
    await userEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(requests.some((r) => r.method === "DELETE")).toBe(false);

    await userEvent.click(screen.getByRole("button", { name: "More actions" }));
    await userEvent.click(screen.getByRole("menuitem", { name: "Archive…" }));
    await userEvent.click(
      within(screen.getByRole("dialog")).getByRole("button", { name: "Archive" }),
    );

    expect(await screen.findByText("This report is archived.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Regenerate" })).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Edit" })).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Restore" }));
    expect(await screen.findByRole("button", { name: "Regenerate" })).toBeInTheDocument();
    expect(requests.filter((r) => r.method === "POST").map((r) => new URL(r.url).pathname)).toEqual(
      ["/api/v1/reports/4/restore"],
    );
  });

  it("says when there is no version yet", async () => {
    mockApi({
      report: makeReport({ status: "draft", current_version: null, version_count: 0 }),
      versions: [],
    });
    renderApp("/reports/4");

    expect(await screen.findByText("No version yet.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Export" })).not.toBeInTheDocument();
    expect(screen.queryByTitle(/Report preview/)).not.toBeInTheDocument();
  });

  it("explains a legacy version without stored files", async () => {
    mockApi({ versions: makeVersions(3, false) });
    renderApp("/reports/4");

    expect(await screen.findByText("Version 3 has no stored files.")).toBeInTheDocument();
    expect(screen.queryByTitle(/Report preview/)).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Export" })).not.toBeInTheDocument();
  });

  it("reports a version that does not exist", async () => {
    mockApi();
    renderApp("/reports/4?version=7");

    expect(await screen.findByRole("alert")).toHaveTextContent("Version 7 does not exist.");
  });

  it("shows not found for an unknown report", async () => {
    mockApi({ report: makeReport({ id: 5 }) });
    renderApp("/reports/4");

    expect(
      await screen.findByRole("heading", { level: 1, name: "Report not found" }),
    ).toBeInTheDocument();
  });

  it("shows a load error and retries", async () => {
    let fail = true;
    mockApi({}, (request) =>
      fail && new URL(request.url).pathname === "/api/v1/reports/4"
        ? jsonResponse({ error: { code: "internal_error", message: "Internal server error" } }, 500)
        : undefined,
    );
    renderApp("/reports/4");

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("The report could not be loaded. Internal server error");
    fail = false;
    await userEvent.click(within(alert).getByRole("button", { name: "Try again" }));
    await waitFor(() =>
      expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("9828 N SummitView Dr"),
    );
  });
});
