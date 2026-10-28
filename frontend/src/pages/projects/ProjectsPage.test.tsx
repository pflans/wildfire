import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { jsonResponse, renderApp } from "../../test/render";

const flags = vi.hoisted(() => ({ newProject: true }));
vi.mock("./flags", () => ({
  get NEW_PROJECT_ENABLED() {
    return flags.newProject;
  },
}));

const EMPTY_PAGE = { data: [], meta: { page: 1, per_page: 100, total: 0, total_pages: 0 } };

const CREATED = {
  id: 7,
  name: "Oct run",
  profile: "eagle_cove",
  template: "home",
  prepared_for: null,
  created_at: "2026-10-12T10:00:00+00:00",
  report_count: 0,
  counts: { draft: 0, queued: 0, generating: 0, ready: 0, failed: 0, archived: 0 },
  active_job: null,
  summary_url: null,
};

const HA2 = "https://example.test/EagleMountainsHA2/FeatureServer";
const LAYERS = {
  data: [
    {
      url: `${HA2}/3`,
      name: "Assessments",
      service: "Eagle Mountain HA2",
      compatible: true,
      missing_fields: [],
    },
    {
      url: `${HA2}/1`,
      name: "Trim Trees",
      service: "Eagle Mountain HA2",
      compatible: false,
      missing_fields: ["ParcelID"],
    },
    {
      url: "https://example.test/DC/FeatureServer/0",
      name: "Lots",
      service: "Deer Crest",
      compatible: true,
      missing_fields: [],
    },
  ],
};

/** Fake the API; return the bodies sent to POST /api/v1/projects. */
function mockApi(
  create: () => Response = () => jsonResponse(CREATED, 201),
  layers: () => Response = () => jsonResponse(LAYERS),
) {
  const posted: unknown[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const request = input as Request;
    const path = new URL(request.url).pathname;
    if (request.method === "POST" && path === "/api/v1/projects") {
      posted.push(await request.json());
      return create();
    }
    if (path === "/api/v1/projects") return jsonResponse(EMPTY_PAGE);
    if (path === "/api/v1/arcgis/layers") return layers();
    if (path === "/api/v1/projects/7") return jsonResponse(CREATED);
    if (path === "/api/v1/projects/7/progress") {
      return jsonResponse({
        counts: CREATED.counts,
        total: 0,
        done: false,
        active_jobs: 1,
        project_jobs: { sync_project_source: null, project_summary: null },
        failures: [],
      });
    }
    return jsonResponse({ error: { code: "not_found", message: `No route ${path}` } }, 404);
  });
  return posted;
}

afterEach(() => {
  vi.restoreAllMocks();
  flags.newProject = true;
});

describe("New project", () => {
  it("is greyed out while turned off", async () => {
    flags.newProject = false;
    mockApi();
    renderApp("/projects");
    expect(await screen.findByRole("button", { name: "New project" })).toBeDisabled();
  });

  it("creates a project from objectids without a profile and opens it", async () => {
    const posted = mockApi();
    const { router } = renderApp("/projects");
    await userEvent.click(await screen.findByRole("button", { name: "New project" }));
    await userEvent.type(screen.getByLabelText("Name"), "Oct run");
    await userEvent.type(screen.getByLabelText("Objectids"), "101, 102");
    await userEvent.click(screen.getByRole("button", { name: "Create project" }));

    await waitFor(() =>
      expect(posted).toEqual([{ name: "Oct run", objectids: [101, 102], template: "home" }]),
    );
    await waitFor(() => expect(router.state.location.pathname).toBe("/projects/7"));
    expect(screen.queryByLabelText("Profile")).not.toBeInTheDocument();
  });

  it("sends the chosen template and Prepared for", async () => {
    const posted = mockApi();
    renderApp("/projects");
    await userEvent.click(await screen.findByRole("button", { name: "New project" }));
    expect(screen.getByLabelText("Template")).toHaveValue("home");
    await userEvent.type(screen.getByLabelText("Name"), "Lots");
    await userEvent.type(screen.getByLabelText("Objectids"), "101");
    await userEvent.selectOptions(screen.getByLabelText("Template"), "Vacant land");
    await userEvent.type(screen.getByLabelText("Prepared for"), " Deer Crest HOA ");
    await userEvent.click(screen.getByRole("button", { name: "Create project" }));

    await waitFor(() =>
      expect(posted).toEqual([
        { name: "Lots", objectids: [101], template: "vacant_land", prepared_for: "Deer Crest HOA" },
      ]),
    );
  });

  it("shows the API error and stays open", async () => {
    mockApi(() =>
      jsonResponse({ error: { code: "conflict", message: "Project name already exists." } }, 409),
    );
    renderApp("/projects");
    await userEvent.click(await screen.findByRole("button", { name: "New project" }));
    await userEvent.type(screen.getByLabelText("Name"), "Oct run");
    await userEvent.type(screen.getByLabelText("Objectids"), "-1");
    await userEvent.click(screen.getByRole("button", { name: "Create project" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Project name already exists.");
    expect(screen.getByRole("dialog")).toBeInTheDocument();
  });

  it("rejects objectids that are not numbers or repeat", async () => {
    const posted = mockApi();
    renderApp("/projects");
    await userEvent.click(await screen.findByRole("button", { name: "New project" }));
    await userEvent.type(screen.getByLabelText("Name"), "Oct run");
    await userEvent.type(screen.getByLabelText("Objectids"), "101, abc");
    await userEvent.click(screen.getByRole("button", { name: "Create project" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Not an objectid: abc");

    await userEvent.clear(screen.getByLabelText("Objectids"));
    await userEvent.type(screen.getByLabelText("Objectids"), "101\n101");
    await userEvent.click(screen.getByRole("button", { name: "Create project" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Objectids must be unique.");
    expect(posted).toEqual([]);
  });

  it("requires a name", async () => {
    const posted = mockApi();
    renderApp("/projects");
    await userEvent.click(await screen.findByRole("button", { name: "New project" }));
    await userEvent.click(screen.getByRole("button", { name: "Create project" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Enter a project name.");
    expect(posted).toEqual([]);
  });

  it("imports a compatible ArcGIS layer and opens the project", async () => {
    const posted = mockApi();
    const { router } = renderApp("/projects");
    await userEvent.click(await screen.findByRole("button", { name: "New project" }));
    await userEvent.type(screen.getByLabelText("Name"), "HA2");
    await userEvent.click(screen.getByLabelText("Import an ArcGIS layer"));
    expect(screen.queryByLabelText("Objectids")).not.toBeInTheDocument();

    const select = screen.getByLabelText("Layer");
    await waitFor(() => expect(select).toHaveValue(`${HA2}/3`));
    expect(Array.from(select.querySelectorAll("option"), (o) => o.textContent)).toEqual([
      "Eagle Mountain HA2 / Assessments",
      "Deer Crest / Lots",
    ]);
    await userEvent.selectOptions(select, "Deer Crest / Lots");
    await userEvent.click(screen.getByRole("button", { name: "Create project" }));

    await waitFor(() =>
      expect(posted).toEqual([
        { name: "HA2", source: "https://example.test/DC/FeatureServer/0", template: "home" },
      ]),
    );
    await waitFor(() => expect(router.state.location.pathname).toBe("/projects/7"));
  });

  it("shows a layer list error, retries, and needs a layer", async () => {
    let fail = true;
    const posted = mockApi(undefined, () =>
      fail
        ? jsonResponse({ error: { code: "service_unavailable", message: "Not configured." } }, 503)
        : jsonResponse({ data: [] }),
    );
    renderApp("/projects");
    await userEvent.click(await screen.findByRole("button", { name: "New project" }));
    await userEvent.type(screen.getByLabelText("Name"), "HA2");
    await userEvent.click(screen.getByLabelText("Import an ArcGIS layer"));
    expect(await screen.findByText(/Not configured\./)).toBeInTheDocument();

    fail = false;
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByRole("option", { name: "No compatible layers" })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Create project" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Choose a layer to import.");
    expect(posted).toEqual([]);
  });
});
