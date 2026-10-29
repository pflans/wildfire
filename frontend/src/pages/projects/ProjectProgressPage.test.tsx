import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { jsonResponse, renderApp } from "../../test/render";

type Json = Record<string, unknown>;

const COUNTS = { draft: 0, queued: 2, generating: 1, ready: 5, failed: 2, archived: 1 };

function project(extra: Json = {}): Json {
  return {
    id: 3,
    name: "Eagle Cove 2026",
    profile: "eagle_cove",
    template: "home",
    prepared_for: null,
    created_at: "2026-10-11T10:02:00+00:00",
    report_count: 10,
    counts: COUNTS,
    active_job: null,
    summary_url: null,
    ...extra,
  };
}

function progress(extra: Json = {}): Json {
  return {
    counts: COUNTS,
    total: 10,
    done: false,
    active_jobs: 3,
    project_jobs: { sync_project_source: null, project_summary: null },
    failures: [
      {
        report_id: 21,
        objectid: 1021,
        building_id: "B-21",
        address: "SUMMIT CO|9850 N SummitView Dr",
        job_id: 812,
        error: "Street View: HTTP 429 quota exceeded",
        finished_at: "2026-10-11T10:31:00+00:00",
      },
      {
        report_id: 22,
        objectid: 1022,
        building_id: null,
        address: null,
        job_id: 790,
        error: "ArcGIS: feature 1187 not found",
        finished_at: "2026-10-11T10:12:00+00:00",
      },
    ],
    ...extra,
  };
}

interface Call {
  method: string;
  path: string;
}

function mockApi(handle: (call: Call) => unknown): Call[] {
  const calls: Call[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const request = input as Request;
    const call = { method: request.method, path: new URL(request.url).pathname };
    calls.push(call);
    const result = handle(call);
    return result instanceof Response ? result : jsonResponse(result ?? {});
  });
  return calls;
}

function defaults(b: Json = project(), p: Json = progress()) {
  return (call: Call): unknown => {
    if (call.path === "/api/v1/projects")
      return { data: [b], meta: { page: 1, per_page: 100, total: 1, total_pages: 1 } };
    if (call.path === "/api/v1/projects/3") return b;
    if (call.path === "/api/v1/projects/3/progress") return p;
    if (call.path === "/api/v1/projects/3/retry-failed")
      return jsonResponse(
        {
          project_id: 3,
          enqueued: [
            { report_id: 21, job_id: 900 },
            { report_id: 22, job_id: 901 },
          ],
          skipped: [],
        },
        202,
      );
    if (call.path === "/api/v1/reports/21/regenerate")
      return jsonResponse({ id: 902, status: "queued" }, 202);
    if (call.path === "/api/v1/projects/3/sync")
      return jsonResponse({ id: 904, status: "queued" }, 202);
    if (call.path === "/api/v1/projects/3/summary")
      return jsonResponse({ id: 903, status: "queued" }, 202);
    return undefined;
  };
}

afterEach(() => {
  vi.restoreAllMocks();
});

describe("ProjectsPage", () => {
  it("lists projects with counts and links to their progress", async () => {
    mockApi(defaults());
    renderApp("/projects");
    const link = await screen.findByRole("link", { name: "Eagle Cove 2026" });
    expect(link).toHaveAttribute("href", "/projects/3");
    expect(screen.queryByText("Coming soon")).not.toBeInTheDocument();
    expect(screen.getByText(/5 ready, 2 failed, 3 in progress/)).toBeInTheDocument();
  });
});

describe("ProjectProgressPage", () => {
  it("shows counts by status and the failures", async () => {
    mockApi(defaults());
    renderApp("/projects/3");
    expect(await screen.findByRole("heading", { name: "Eagle Cove 2026" })).toBeInTheDocument();
    const cards = within(screen.getByRole("region", { name: "Progress" }));
    expect(cards.getByText("Ready").nextSibling).toHaveTextContent("5");
    expect(cards.getByText("Failed").nextSibling).toHaveTextContent("2");
    expect(cards.getByText("7 of 10 reports finished · 3 jobs active")).toBeInTheDocument();

    const failures = within(screen.getByRole("region", { name: "Failures" }));
    expect(failures.getByRole("link", { name: "9850 N SummitView Dr" })).toHaveAttribute(
      "href",
      "/reports/21",
    );
    expect(failures.getByText("Street View: HTTP 429 quota exceeded")).toBeInTheDocument();
    expect(failures.getByRole("link", { name: "Report #22" })).toBeInTheDocument();
  });

  it("retries all failures, or one", async () => {
    const calls = mockApi(defaults());
    renderApp("/projects/3");
    await userEvent.click(await screen.findByRole("button", { name: "Retry 2 failed" }));
    expect(await screen.findByText("Queued 2 of 2 failed reports.")).toBeInTheDocument();
    expect(calls).toContainEqual({ method: "POST", path: "/api/v1/projects/3/retry-failed" });

    const row = screen.getByRole("link", { name: "9850 N SummitView Dr" }).closest("tr")!;
    await userEvent.click(within(row).getByRole("button", { name: "Retry" }));
    expect(await screen.findByText("Queued report #21 again.")).toBeInTheDocument();
    expect(calls).toContainEqual({ method: "POST", path: "/api/v1/reports/21/regenerate" });
  });

  it("syncs the source layer once report jobs are done", async () => {
    const done = progress({ done: true, active_jobs: 0, failures: [] });
    const calls = mockApi(defaults(project(), done));
    renderApp("/projects/3");
    const source = within(await screen.findByRole("group", { name: "Source layer" }));
    expect(source.getByText("Not synced yet")).toBeInTheDocument();
    await userEvent.click(source.getByRole("button", { name: "Sync from ArcGIS" }));
    expect(await screen.findByText(/^Syncing from ArcGIS\./)).toBeInTheDocument();
    expect(calls).toContainEqual({ method: "POST", path: "/api/v1/projects/3/sync" });
  });

  it("disables the sync while report jobs run and shows a failed sync", async () => {
    mockApi(
      defaults(
        project(),
        progress({
          project_jobs: {
            sync_project_source: {
              id: 5,
              status: "failed",
              error: "ArcGIS token expired",
              finished_at: "2026-10-11T09:00:00+00:00",
            },
            project_summary: null,
          },
        }),
      ),
    );
    renderApp("/projects/3");
    const source = within(await screen.findByRole("group", { name: "Source layer" }));
    expect(source.getByText("Last sync failed: ArcGIS token expired")).toBeInTheDocument();
    expect(source.getByRole("button", { name: "Sync from ArcGIS" })).toBeDisabled();
  });

  it("generates the summary sheet and links to it once it exists", async () => {
    const calls = mockApi(defaults());
    renderApp("/projects/3");
    const summary = within(await screen.findByRole("region", { name: "Summary sheet" }));
    expect(summary.getByText("Not generated yet")).toBeInTheDocument();
    await userEvent.click(summary.getByRole("button", { name: "Generate summary sheet" }));
    await waitFor(() =>
      expect(calls).toContainEqual({ method: "POST", path: "/api/v1/projects/3/summary" }),
    );
  });

  it("offers the summary sheet downloads when one exists", async () => {
    const done = progress({
      done: true,
      failures: [],
      project_jobs: {
        sync_project_source: null,
        project_summary: {
          id: 903,
          status: "succeeded",
          error: null,
          finished_at: "2026-10-11T11:00:00+00:00",
        },
      },
    });
    mockApi(defaults(project({ summary_url: "/files/projects/3/summary.html" }), done));
    renderApp("/projects/3");
    const summary = within(await screen.findByRole("region", { name: "Summary sheet" }));
    expect(summary.getByRole("link", { name: "Open" })).toHaveAttribute(
      "href",
      "/files/projects/3/summary.html",
    );
    const view = summary.getByRole("link", { name: "View PDF" });
    expect(view).toHaveAttribute(
      "href",
      "/api/v1/projects/3/summary?format=pdf&disposition=inline",
    );
    expect(view).toHaveAttribute("target", "_blank");
    expect(summary.getByRole("link", { name: "Download PDF" })).toHaveAttribute(
      "href",
      "/api/v1/projects/3/summary?format=pdf",
    );
    expect(screen.queryByRole("region", { name: "Failures" })).not.toBeInTheDocument();
    expect(screen.queryByText("Running")).not.toBeInTheDocument();
  });

  it("offers to regenerate every report when no drafts are left", async () => {
    const regenerate = defaults();
    const calls = mockApi((call) =>
      call.path === "/api/v1/projects/3/regenerate"
        ? jsonResponse(
            { project_id: 3, enqueued: [{ report_id: 30, job_id: 910 }], skipped: [] },
            202,
          )
        : regenerate(call),
    );
    renderApp("/projects/3");
    await userEvent.click(await screen.findByRole("button", { name: "Generate all reports" }));
    const dialog = within(screen.getByRole("dialog"));
    expect(dialog.getByRole("heading", { name: "Generate 10 reports?" })).toBeInTheDocument();
    expect(dialog.getByLabelText("Only draft reports")).not.toBeChecked();
    expect(dialog.getByLabelText("Only draft reports")).toBeDisabled();
    await userEvent.click(dialog.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(calls).not.toContainEqual({ method: "POST", path: "/api/v1/projects/3/regenerate" });
  });

  it("sends statuses=[draft] when only drafts are chosen, and nothing extra otherwise", async () => {
    const withDrafts = { ...COUNTS, draft: 4 };
    const base = defaults(project({ counts: withDrafts }), progress({ counts: withDrafts }));
    const bodies: unknown[] = [];
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const request = input as Request;
      const path = new URL(request.url).pathname;
      if (request.method === "POST" && path === "/api/v1/projects/3/regenerate") {
        bodies.push(await request.json());
        return jsonResponse(
          {
            project_id: 3,
            enqueued: [{ report_id: 30, job_id: 910 }],
            skipped: [{ report_id: 31, reason: "active_job" }],
          },
          202,
        );
      }
      const result = base({ method: request.method, path });
      return result instanceof Response ? result : jsonResponse(result ?? {});
    });
    renderApp("/projects/3");

    await userEvent.click(await screen.findByRole("button", { name: "Generate all reports" }));
    let dialog = within(screen.getByRole("dialog"));
    expect(dialog.getByRole("heading", { name: "Generate 4 reports?" })).toBeInTheDocument();
    expect(dialog.getByLabelText("Only draft reports")).toBeChecked();
    await userEvent.click(dialog.getByRole("button", { name: "Generate" }));
    expect(await screen.findByText("Queued 1 of 2 reports.")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Generate all reports" }));
    dialog = within(screen.getByRole("dialog"));
    await userEvent.click(dialog.getByLabelText("Only draft reports"));
    expect(dialog.getByRole("heading", { name: "Generate 10 reports?" })).toBeInTheDocument();
    await userEvent.click(dialog.getByRole("button", { name: "Generate" }));
    await waitFor(() =>
      expect(bodies).toEqual([{ statuses: ["draft"], resync: false }, { resync: false }]),
    );
  });

  it("saves the template and Prepared for, sending only what changed", async () => {
    const base = defaults();
    const bodies: unknown[] = [];
    let fail = false;
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const request = input as Request;
      const path = new URL(request.url).pathname;
      if (request.method === "PATCH" && path === "/api/v1/projects/3") {
        const body = (await request.json()) as Json;
        bodies.push(body);
        if (fail)
          return jsonResponse({ error: { code: "unprocessable", message: "Too long." } }, 422);
        return jsonResponse(project({ template: "vacant_land", prepared_for: "Deer Crest HOA" }));
      }
      const result = base({ method: request.method, path });
      return result instanceof Response ? result : jsonResponse(result ?? {});
    });
    renderApp("/projects/3");

    let settings = within(await screen.findByRole("form", { name: "Report settings" }));
    expect(settings.getByLabelText("Template")).toHaveValue("home");
    expect(settings.getByRole("button", { name: "Save" })).toBeDisabled();
    await userEvent.selectOptions(settings.getByLabelText("Template"), "Vacant land");
    await userEvent.type(settings.getByLabelText("Prepared for"), " Deer Crest HOA ");
    await userEvent.click(settings.getByRole("button", { name: "Save" }));
    expect(await screen.findByText("Saved the report settings.")).toBeInTheDocument();
    expect(bodies).toEqual([{ template: "vacant_land", prepared_for: "Deer Crest HOA" }]);
    settings = within(screen.getByRole("form", { name: "Report settings" }));
    expect(settings.getByLabelText("Template")).toHaveValue("vacant_land");
    expect(settings.getByRole("button", { name: "Save" })).toBeDisabled();

    fail = true;
    await userEvent.clear(settings.getByLabelText("Prepared for"));
    await userEvent.click(settings.getByRole("button", { name: "Save" }));
    expect(await settings.findByRole("alert")).toHaveTextContent("Too long.");
    expect(bodies[1]).toEqual({ prepared_for: null });
  });

  it("disables Generate all reports while the source layer syncs", async () => {
    const syncing = progress({
      project_jobs: {
        sync_project_source: { id: 905, status: "running", error: null, finished_at: null },
        project_summary: null,
      },
    });
    mockApi(defaults(project(), syncing));
    renderApp("/projects/3");
    expect(await screen.findByRole("button", { name: "Generate all reports" })).toBeDisabled();
  });

  it("hides the summary sheet for default-profile projects", async () => {
    mockApi(defaults(project({ profile: "default" })));
    renderApp("/projects/3");
    await screen.findByRole("heading", { name: "Eagle Cove 2026" });
    expect(screen.queryByRole("region", { name: "Summary sheet" })).not.toBeInTheDocument();
    expect(screen.queryByRole("group", { name: "Source layer" })).not.toBeInTheDocument();
  });

  it("shows an error when the project cannot be loaded", async () => {
    mockApi(() =>
      jsonResponse({ error: { code: "not_found", message: "Project 3 not found." } }, 404),
    );
    renderApp("/projects/3");
    expect(await screen.findByRole("alert")).toHaveTextContent("Project 3 not found.");
  });
});
