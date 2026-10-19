import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { jsonResponse, renderApp } from "../../test/render";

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

/** Fake the API; return the bodies sent to POST /api/v1/batches. */
function mockApi(create: () => Response = () => jsonResponse(CREATED, 201)) {
  const posted: unknown[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const request = input as Request;
    const path = new URL(request.url).pathname;
    if (request.method === "POST" && path === "/api/v1/batches") {
      posted.push(await request.json());
      return create();
    }
    if (path === "/api/v1/batches") return jsonResponse(EMPTY_PAGE);
    if (path === "/api/v1/batches/7") return jsonResponse(CREATED);
    if (path === "/api/v1/batches/7/progress") {
      return jsonResponse({
        counts: CREATED.counts,
        total: 0,
        done: false,
        active_jobs: 1,
        batch_jobs: { sync_batch_source: null, batch_summary: null },
        failures: [],
      });
    }
    return jsonResponse({ error: { code: "not_found", message: `No route ${path}` } }, 404);
  });
  return posted;
}

afterEach(() => vi.restoreAllMocks());

describe("New batch", () => {
  it("creates a batch from objectids without a profile and opens it", async () => {
    const posted = mockApi();
    const { router } = renderApp("/batches");
    await userEvent.click(await screen.findByRole("button", { name: "New batch" }));
    await userEvent.type(screen.getByLabelText("Name"), "Oct run");
    await userEvent.type(screen.getByLabelText("Objectids"), "101, 102");
    await userEvent.click(screen.getByRole("button", { name: "Create batch" }));

    await waitFor(() =>
      expect(posted).toEqual([{ name: "Oct run", objectids: [101, 102], template: "home" }]),
    );
    await waitFor(() => expect(router.state.location.pathname).toBe("/batches/7"));
    expect(screen.queryByLabelText("Profile")).not.toBeInTheDocument();
  });

  it("sends the chosen template and Prepared for", async () => {
    const posted = mockApi();
    renderApp("/batches");
    await userEvent.click(await screen.findByRole("button", { name: "New batch" }));
    expect(screen.getByLabelText("Template")).toHaveValue("home");
    await userEvent.type(screen.getByLabelText("Name"), "Lots");
    await userEvent.type(screen.getByLabelText("Objectids"), "101");
    await userEvent.selectOptions(screen.getByLabelText("Template"), "Vacant land");
    await userEvent.type(screen.getByLabelText("Prepared for"), " Deer Crest HOA ");
    await userEvent.click(screen.getByRole("button", { name: "Create batch" }));

    await waitFor(() =>
      expect(posted).toEqual([
        { name: "Lots", objectids: [101], template: "vacant_land", prepared_for: "Deer Crest HOA" },
      ]),
    );
  });

  it("shows the API error and stays open", async () => {
    mockApi(() =>
      jsonResponse({ error: { code: "conflict", message: "Batch name already exists." } }, 409),
    );
    renderApp("/batches");
    await userEvent.click(await screen.findByRole("button", { name: "New batch" }));
    await userEvent.type(screen.getByLabelText("Name"), "Oct run");
    await userEvent.type(screen.getByLabelText("Objectids"), "-1");
    await userEvent.click(screen.getByRole("button", { name: "Create batch" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Batch name already exists.");
    expect(screen.getByRole("dialog")).toBeInTheDocument();
  });

  it("rejects objectids that are not numbers or repeat", async () => {
    const posted = mockApi();
    renderApp("/batches");
    await userEvent.click(await screen.findByRole("button", { name: "New batch" }));
    await userEvent.type(screen.getByLabelText("Name"), "Oct run");
    await userEvent.type(screen.getByLabelText("Objectids"), "101, abc");
    await userEvent.click(screen.getByRole("button", { name: "Create batch" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Not an objectid: abc");

    await userEvent.clear(screen.getByLabelText("Objectids"));
    await userEvent.type(screen.getByLabelText("Objectids"), "101\n101");
    await userEvent.click(screen.getByRole("button", { name: "Create batch" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Objectids must be unique.");
    expect(posted).toEqual([]);
  });

  it("requires a name", async () => {
    const posted = mockApi();
    renderApp("/batches");
    await userEvent.click(await screen.findByRole("button", { name: "New batch" }));
    await userEvent.click(screen.getByRole("button", { name: "Create batch" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Enter a batch name.");
    expect(posted).toEqual([]);
  });
});
