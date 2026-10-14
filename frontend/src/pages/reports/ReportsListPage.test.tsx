import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { formatDateTime } from "../../lib/format";
import { jsonResponse, renderApp } from "../../test/render";

type Json = Record<string, unknown>;

function report(id: number, extra: Json = {}): Json {
  return {
    id,
    objectid: id,
    address: `SUMMIT CO|${id} Aspen Rd`,
    parcel_id: `P-${id}`,
    building_id: `B-${id}`,
    batch_id: 1,
    profile: "default",
    status: "ready",
    current_version: 2,
    generated_at: "2026-10-09T14:41:00+00:00",
    risk_rate: "High",
    total_score: 71,
    override_count: 0,
    created_at: "2026-10-01T00:00:00+00:00",
    updated_at: "2026-10-09T14:41:00+00:00",
    last_error: null,
    source_synced_at: "2026-10-01T00:00:00+00:00",
    stale: false,
    ...extra,
  };
}

const COUNTS = {
  total: 6,
  avg_total_score: 60.04,
  statuses: { draft: 1, queued: 0, generating: 0, ready: 4, failed: 1, archived: 2 },
  risk_rates: [
    { risk_rate: "High", count: 3 },
    { risk_rate: "Low", count: 2 },
    { risk_rate: null, count: 1 },
  ],
};

function page(rows: Json[], total = rows.length, pageNo = 1, perPage = 50) {
  return {
    data: rows,
    meta: {
      page: pageNo,
      per_page: perPage,
      total,
      total_pages: Math.ceil(total / perPage),
    },
  };
}

interface Call {
  method: string;
  path: string;
  query: URLSearchParams;
  body: Json | null;
}

/** Route /api/v1 requests to `handle`, which may return a body or a Response. */
function mockApi(handle: (call: Call) => unknown): Call[] {
  const calls: Call[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const request = input as Request;
    const url = new URL(request.url);
    const text = request.method === "GET" ? "" : await request.clone().text();
    const call: Call = {
      method: request.method,
      path: url.pathname,
      query: url.searchParams,
      body: text ? (JSON.parse(text) as Json) : null,
    };
    calls.push(call);
    const result = handle(call);
    return result instanceof Response ? result : jsonResponse(result ?? {});
  });
  return calls;
}

function defaults(rows: Json[] = [report(1)], counts: Json = COUNTS) {
  return (call: Call): unknown => {
    if (call.path === "/api/v1/reports") return page(rows, rows.length);
    if (call.path === "/api/v1/reports/counts") return counts;
    if (call.path === "/api/v1/batches") {
      return { data: [{ id: 3, name: "Summit Park" }], meta: {} };
    }
    return {};
  };
}

const cards = () => within(screen.getByRole("group", { name: "Filter by status" }));
const filters = () => within(screen.getByRole("group", { name: "Filters" }));
const listCalls = (calls: Call[]) => calls.filter((c) => c.path === "/api/v1/reports");

afterEach(() => vi.useRealTimers());

describe("reports list", () => {
  it("renders the columns and cell values", async () => {
    mockApi(
      defaults([
        report(1, { override_count: 2 }),
        report(2, {
          parcel_id: null,
          building_id: null,
          risk_rate: null,
          total_score: null,
          status: "draft",
          generated_at: null,
          current_version: null,
        }),
      ]),
    );
    renderApp("/reports");
    const link = await screen.findByRole("link", { name: "1 Aspen Rd" });
    const headers = screen.getAllByRole("columnheader").map((h) => h.textContent);
    expect(headers).toEqual([
      "",
      "Address",
      "ParcelID",
      "BuildingID",
      "Risk rating",
      "Score",
      "Status",
      "Last generated",
      "",
    ]);
    expect(link).toHaveAttribute("href", "/reports/1");
    const row1 = link.closest("tr")!;
    expect(within(row1).getByText("2 edits")).toBeInTheDocument();
    expect(within(row1).getByText("v2")).toBeInTheDocument();
    const row2 = screen.getByRole("link", { name: "2 Aspen Rd" }).closest("tr")!;
    expect(within(row2).getAllByText("–")).toHaveLength(3);
    expect(within(row2).getByText("Not rated")).toBeInTheDocument();
    expect(within(row2).getByText("Never")).toBeInTheDocument();
    expect(within(row2).queryByText(/^v\d/)).toBeNull();
    expect(screen.getByText("6 reports")).toBeInTheDocument();
    expect(screen.getByText("avg 60")).toBeInTheDocument();
  });

  it("shows the failure error on a failed row", async () => {
    mockApi(
      defaults([report(1, { status: "failed", last_error: "Street View: quota exceeded." })]),
    );
    renderApp("/reports");
    const row = (await screen.findByRole("link", { name: "1 Aspen Rd" })).closest("tr")!;
    expect(within(row).getByText("Failed")).toHaveClass("badge", "failed");
    expect(within(row).getByText("Street View: quota exceeded.")).toBeInTheDocument();
  });

  it("marks ready reports whose source changed as stale", async () => {
    mockApi(
      defaults([
        report(1, { stale: true, source_synced_at: "2026-10-10T15:58:00+00:00" }),
        report(2, { stale: true, status: "failed" }),
      ]),
    );
    renderApp("/reports");
    const row = (await screen.findByRole("link", { name: "1 Aspen Rd" })).closest("tr")!;
    expect(within(row).getByText("Stale")).toHaveClass("badge", "stale");
    expect(row).toHaveTextContent(
      `Ready · source changed ${formatDateTime("2026-10-10T15:58:00+00:00")}`,
    );
    const failed = screen.getByRole("link", { name: "2 Aspen Rd" }).closest("tr")!;
    expect(within(failed).getByText("Failed")).toHaveClass("badge", "failed");
    expect(within(failed).queryByText("Stale")).toBeNull();
  });

  it("requests exactly the URL's parameters", async () => {
    const calls = mockApi(defaults());
    renderApp("/reports?status=failed&batch=3&sort=-generated_at&page=2");
    await screen.findByRole("link", { name: "1 Aspen Rd" });
    const query = Object.fromEntries(listCalls(calls)[0]!.query);
    expect(query).toEqual({
      status: "failed",
      batch_id: "3",
      sort: "-generated_at",
      page: "2",
      per_page: "50",
    });
  });

  it("filters by scorecard and clears on a second click", async () => {
    const calls = mockApi(defaults());
    const { router } = renderApp("/reports");
    const user = userEvent.setup();
    await screen.findByRole("link", { name: "1 Aspen Rd" });
    await user.click(cards().getByRole("button", { name: /Failed/ }));
    expect(router.state.location.search).toBe("?status=failed");
    await waitFor(() => expect(listCalls(calls).at(-1)!.query.get("status")).toBe("failed"));
    expect(cards().getByRole("button", { name: /Ready/ })).toHaveTextContent("4");
    await user.click(cards().getByRole("button", { name: /Failed/ }));
    expect(router.state.location.search).toBe("");
  });

  it("sets the score range and clears all filters", async () => {
    mockApi(defaults());
    const { router } = renderApp("/reports?status=failed&q=elm");
    const user = userEvent.setup();
    await screen.findByRole("link", { name: "1 Aspen Rd" });
    await user.click(filters().getByRole("button", { name: "Score" }));
    await user.type(screen.getByLabelText("Min score"), "10");
    await user.type(screen.getByLabelText("Max score"), "40");
    await user.click(screen.getByRole("button", { name: "Apply" }));
    expect(router.state.location.search).toContain("score_min=10&score_max=40");
    await user.click(screen.getByRole("button", { name: "Clear filters" }));
    expect(router.state.location.search).toBe("");
  });

  it("sorts by header and toggles direction", async () => {
    mockApi(defaults());
    const { router } = renderApp("/reports");
    const user = userEvent.setup();
    await screen.findByRole("link", { name: "1 Aspen Rd" });
    const header = () => screen.getByRole("columnheader", { name: "Score" });
    await user.click(within(header()).getByRole("button"));
    expect(router.state.location.search).toBe("?sort=total_score");
    expect(header()).toHaveAttribute("aria-sort", "ascending");
    await user.click(within(header()).getByRole("button"));
    expect(router.state.location.search).toBe("?sort=-total_score");
    expect(header()).toHaveAttribute("aria-sort", "descending");
  });

  it("pages and changes rows per page", async () => {
    mockApi((call) =>
      call.path === "/api/v1/reports"
        ? page([report(1)], 120, Number(call.query.get("page") ?? 1))
        : COUNTS,
    );
    const { router } = renderApp("/reports");
    const user = userEvent.setup();
    await screen.findByRole("link", { name: "1 Aspen Rd" });
    await user.click(screen.getByRole("button", { name: "Next page" }));
    expect(router.state.location.search).toBe("?page=2");
    await user.selectOptions(screen.getByLabelText("Rows per page"), "25");
    expect(router.state.location.search).toBe("?per_page=25");
  });

  it("renders only the page's rows from a large fixture", async () => {
    const rows = Array.from({ length: 100 }, (_, i) => report(i + 1));
    mockApi((call) =>
      call.path === "/api/v1/reports" ? page(rows, 300, 1, 100) : { ...COUNTS, total: 300 },
    );
    renderApp("/reports?per_page=100");
    await screen.findByRole("link", { name: "1 Aspen Rd" });
    expect(screen.getAllByRole("row")).toHaveLength(1 + 1 + 100); // header, totals, rows
  });
});

describe("selection and bulk regenerate", () => {
  const two = [report(1), report(2)];

  it("keeps the selection across pages and clears it on a filter change", async () => {
    mockApi((call) =>
      call.path === "/api/v1/reports"
        ? page(
            Number(call.query.get("page") ?? 1) === 1 ? [report(1)] : [report(2)],
            100,
            Number(call.query.get("page") ?? 1),
            50,
          )
        : COUNTS,
    );
    renderApp("/reports");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("checkbox", { name: "Select 1 Aspen Rd" }));
    expect(screen.getByText("1 selected")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Next page" }));
    await screen.findByRole("link", { name: "2 Aspen Rd" });
    expect(screen.getByText("1 selected")).toBeInTheDocument();
    await user.click(cards().getByRole("button", { name: /Failed/ }));
    await waitFor(() => expect(screen.queryByText("1 selected")).toBeNull());
  });

  it("marks the header checkbox indeterminate on a partial page", async () => {
    mockApi(defaults(two));
    renderApp("/reports");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("checkbox", { name: "Select 1 Aspen Rd" }));
    const head = screen.getByRole("checkbox", { name: "Select all reports on this page" });
    expect((head as HTMLInputElement).indeterminate).toBe(true);
    await user.click(head);
    expect(screen.getByText("2 selected")).toBeInTheDocument();
  });

  it("selects all matching by paging the ids, and disables it over 1000", async () => {
    const calls = mockApi((call) => {
      if (call.path === "/api/v1/reports") {
        const pageNo = Number(call.query.get("page") ?? 1);
        const perPage = Number(call.query.get("per_page") ?? 50);
        const total = 150;
        const start = (pageNo - 1) * perPage;
        const rows = Array.from({ length: Math.min(perPage, total - start) }, (_, i) =>
          report(start + i + 1),
        );
        return page(rows, total, pageNo, perPage);
      }
      return COUNTS;
    });
    renderApp("/reports");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("checkbox", { name: "Select 1 Aspen Rd" }));
    await user.click(screen.getByRole("button", { name: "Select all 150 matching" }));
    expect(await screen.findByText("150 selected")).toBeInTheDocument();
    const idCalls = listCalls(calls).filter((c) => c.query.get("sort") === "id");
    expect(idCalls.map((c) => c.query.get("per_page"))).toEqual(["100", "100"]);
  });

  it("disables select-all above the bulk limit", async () => {
    mockApi((call) => (call.path === "/api/v1/reports" ? page([report(1)], 1500) : COUNTS));
    renderApp("/reports");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("checkbox", { name: "Select 1 Aspen Rd" }));
    expect(screen.getByRole("button", { name: /Select all 1,500 matching/ })).toBeDisabled();
    expect(screen.getByText(/Narrow the filter to 1,000 reports or fewer/)).toBeInTheDocument();
  });

  it("confirms, posts report_ids with resync false, and keeps skipped ids selected", async () => {
    const calls = mockApi((call) =>
      call.path === "/api/v1/reports/regenerate"
        ? {
            enqueued: [{ report_id: 1, job_id: 9 }],
            skipped: [{ report_id: 2, reason: "active_job", job_id: 4 }],
          }
        : defaults(two)(call),
    );
    renderApp("/reports");
    const user = userEvent.setup();
    await user.click(
      await screen.findByRole("checkbox", { name: "Select all reports on this page" }),
    );
    await user.click(screen.getByRole("button", { name: "Regenerate" }));
    expect(screen.getByText("Regenerate 2 reports?")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Confirm" }));
    const post = calls.find((c) => c.path === "/api/v1/reports/regenerate")!;
    expect(post.body).toEqual({ report_ids: [1, 2], resync: false });
    expect(await screen.findByRole("status")).toHaveTextContent(
      "Queued 1 report. Skipped 1 (active job: 1).",
    );
    expect(screen.getByText("1 selected")).toBeInTheDocument();
  });

  async function openConfirm() {
    const user = userEvent.setup();
    await user.click(
      await screen.findByRole("checkbox", { name: "Select all reports on this page" }),
    );
    await user.click(screen.getByRole("button", { name: "Regenerate" }));
    return user;
  }

  it("offers an unticked re-sync checkbox in the confirm step", async () => {
    mockApi(defaults(two));
    renderApp("/reports");
    await openConfirm();
    expect(screen.getByText("Regenerate 2 reports?")).toBeInTheDocument();
    expect(screen.getByRole("checkbox", { name: "Sync source data first" })).not.toBeChecked();
  });

  it("posts resync true when the checkbox is ticked", async () => {
    const calls = mockApi((call) =>
      call.path === "/api/v1/reports/regenerate"
        ? {
            enqueued: [
              { report_id: 1, job_id: 8 },
              { report_id: 2, job_id: 9 },
            ],
            skipped: [],
          }
        : defaults(two)(call),
    );
    renderApp("/reports");
    const user = await openConfirm();
    await user.click(screen.getByRole("checkbox", { name: "Sync source data first" }));
    await user.click(screen.getByRole("button", { name: "Confirm" }));
    const post = calls.find((c) => c.path === "/api/v1/reports/regenerate")!;
    expect(post.body).toEqual({ report_ids: [1, 2], resync: true });
    expect(await screen.findByRole("status")).toHaveTextContent("Queued 2 reports.");
  });

  it("resets the checkbox to unticked when the confirm step reopens", async () => {
    mockApi(defaults(two));
    renderApp("/reports");
    const user = await openConfirm();
    await user.click(screen.getByRole("checkbox", { name: "Sync source data first" }));
    expect(screen.getByRole("checkbox", { name: "Sync source data first" })).toBeChecked();
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("checkbox", { name: "Sync source data first" })).toBeNull();
    await user.click(screen.getByRole("button", { name: "Regenerate" }));
    expect(screen.getByRole("checkbox", { name: "Sync source data first" })).not.toBeChecked();
  });

  it("explains resync_unsupported skips and keeps those ids selected", async () => {
    mockApi((call) =>
      call.path === "/api/v1/reports/regenerate"
        ? {
            enqueued: [{ report_id: 1, job_id: 9 }],
            skipped: [{ report_id: 2, reason: "resync_unsupported" }],
          }
        : defaults(two)(call),
    );
    renderApp("/reports");
    const user = await openConfirm();
    await user.click(screen.getByRole("checkbox", { name: "Sync source data first" }));
    await user.click(screen.getByRole("button", { name: "Confirm" }));
    expect(await screen.findByRole("status")).toHaveTextContent(
      "Queued 1 report. Skipped 1 (resync unsupported: 1). " +
        "Re-sync works only for default-profile reports; regenerate those without re-sync.",
    );
    expect(screen.getByText("1 selected")).toBeInTheDocument();
    expect(screen.getByRole("checkbox", { name: "Select 2 Aspen Rd" })).toBeChecked();
    expect(screen.getByRole("checkbox", { name: "Select 1 Aspen Rd" })).not.toBeChecked();
  });

  it("does not show the re-sync hint for other skip reasons", async () => {
    mockApi((call) =>
      call.path === "/api/v1/reports/regenerate"
        ? {
            enqueued: [{ report_id: 1, job_id: 9 }],
            skipped: [{ report_id: 2, reason: "active_job", job_id: 4 }],
          }
        : defaults(two)(call),
    );
    renderApp("/reports");
    const user = await openConfirm();
    await user.click(screen.getByRole("checkbox", { name: "Sync source data first" }));
    await user.click(screen.getByRole("button", { name: "Confirm" }));
    const status = await screen.findByRole("status");
    expect(status).toHaveTextContent("Skipped 1 (active job: 1).");
    expect(status).not.toHaveTextContent("Re-sync works only");
  });
});

describe("row actions and states", () => {
  it("retries a failed row and shows the API message on a 409", async () => {
    const calls = mockApi((call) =>
      call.path === "/api/v1/reports/1/regenerate"
        ? jsonResponse(
            { error: { code: "conflict", message: "Report 1 already has an active job." } },
            409,
          )
        : defaults([report(1, { status: "failed", last_error: "boom" })])(call),
    );
    renderApp("/reports");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Retry" }));
    expect(
      calls.some((c) => c.method === "POST" && c.path === "/api/v1/reports/1/regenerate"),
    ).toBe(true);
    expect(await screen.findByRole("status")).toHaveTextContent(
      "Report 1 already has an active job.",
    );
  });

  it("shows skeleton rows while loading", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(() => new Promise(() => undefined));
    renderApp("/reports");
    expect((await screen.findAllByTestId("skeleton-row")).length).toBeGreaterThan(0);
  });

  it("shows an inline error and refetches on Try again", async () => {
    let fail = true;
    const calls = mockApi((call) =>
      fail
        ? jsonResponse({ error: { code: "internal_error", message: "Database is locked" } }, 500)
        : defaults()(call),
    );
    renderApp("/reports");
    const user = userEvent.setup();
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Database is locked");
    fail = false;
    const before = calls.length;
    await user.click(within(alert).getByRole("button", { name: "Try again" }));
    await screen.findByRole("link", { name: "1 Aspen Rd" });
    expect(calls.length).toBeGreaterThan(before);
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("shows the empty card when there are no reports at all", async () => {
    mockApi((call) =>
      call.path === "/api/v1/reports"
        ? page([])
        : { ...COUNTS, total: 0, statuses: { ...COUNTS.statuses, ready: 0 }, risk_rates: [] },
    );
    renderApp("/reports");
    expect(await screen.findByText("No reports yet")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Go to batches" })).toHaveAttribute("href", "/batches");
  });

  it("shows No reports match with a way to clear the filter", async () => {
    mockApi((call) => (call.path === "/api/v1/reports" ? page([]) : { ...COUNTS, total: 0 }));
    const { router } = renderApp("/reports?q=zzzz");
    const user = userEvent.setup();
    expect(await screen.findByText("No reports match")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Clear filters" }));
    expect(router.state.location.search).toBe("");
  });

  it("polls while reports are queued or generating, and stops when none remain", async () => {
    vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
    let active = true;
    const calls = mockApi((call) =>
      call.path === "/api/v1/reports/counts"
        ? { ...COUNTS, statuses: { ...COUNTS.statuses, queued: active ? 1 : 0 } }
        : defaults()(call),
    );
    renderApp("/reports");
    await screen.findByRole("link", { name: "1 Aspen Rd" });
    const count = () => listCalls(calls).length;
    const first = count();
    await act(async () => {
      vi.advanceTimersByTime(5000);
    });
    await waitFor(() => expect(count()).toBe(first + 1));
    active = false;
    await act(async () => {
      vi.advanceTimersByTime(5000);
    });
    await waitFor(() => expect(count()).toBe(first + 2));
    await act(async () => {
      vi.advanceTimersByTime(15000);
    });
    expect(count()).toBe(first + 2);
  });
});

describe("top bar", () => {
  it("debounces search into q and keeps the other params", async () => {
    mockApi((call) =>
      call.path === "/api/v1/reports" ? page([report(1)], 200) : defaults()(call),
    );
    const { router } = renderApp("/reports?status=failed&page=2");
    const user = userEvent.setup();
    await screen.findByRole("link", { name: "1 Aspen Rd" });
    await user.type(screen.getByRole("searchbox", { name: "Search reports" }), "elm");
    expect(router.state.location.search).toBe("?status=failed&page=2");
    await waitFor(() => expect(router.state.location.search).toBe("?status=failed&q=elm"));
  });

  it("picks a batch, keeping other params and resetting the page", async () => {
    mockApi(defaults());
    const { router } = renderApp("/reports?status=failed&page=2");
    const user = userEvent.setup();
    await screen.findByRole("link", { name: "1 Aspen Rd" });
    await screen.findByRole("option", { name: "Summit Park" });
    await user.selectOptions(screen.getByRole("combobox", { name: "Batch" }), "Summit Park");
    expect(router.state.location.search).toBe("?status=failed&batch=3");
  });
});

describe("selection lifetime, paging edges, and the select-all cap", () => {
  function pagedApi(total: number) {
    return mockApi((call) => {
      if (call.path !== "/api/v1/reports") return COUNTS;
      const pageNo = Number(call.query.get("page") ?? 1);
      const perPage = Number(call.query.get("per_page") ?? 50);
      const start = (pageNo - 1) * perPage;
      const rows = Array.from({ length: Math.max(0, Math.min(perPage, total - start)) }, (_, i) =>
        report(start + i + 1),
      );
      return page(rows, total, pageNo, perPage);
    });
  }

  it("keeps the selection across sort and page-size changes", async () => {
    pagedApi(120);
    renderApp("/reports");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("checkbox", { name: "Select 1 Aspen Rd" }));
    await user.click(
      within(screen.getByRole("columnheader", { name: "Score" })).getByRole("button"),
    );
    await user.selectOptions(screen.getByLabelText("Rows per page"), "25");
    await screen.findByRole("link", { name: "1 Aspen Rd" });
    expect(screen.getByText("1 selected")).toBeInTheDocument();
  });

  it("clears the selection when the archived filter changes", async () => {
    pagedApi(10);
    const { router } = renderApp("/reports");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("checkbox", { name: "Select 1 Aspen Rd" }));
    await user.click(filters().getByRole("button", { name: /Show archived/ }));
    expect(router.state.location.search).toContain("archived=1");
    await waitFor(() => expect(screen.queryByText("1 selected")).toBeNull());
  });

  it("goes back a page with Previous and disables it on the first page", async () => {
    pagedApi(120);
    const { router } = renderApp("/reports?page=2");
    const user = userEvent.setup();
    await screen.findByRole("link", { name: "51 Aspen Rd" });
    await user.click(screen.getByRole("button", { name: "Previous page" }));
    expect(router.state.location.search).toBe("");
    await screen.findByRole("link", { name: "1 Aspen Rd" });
    expect(screen.getByRole("button", { name: "Previous page" })).toBeDisabled();
  });

  it("jumps to the last page when the page is past the end", async () => {
    pagedApi(120);
    const { router } = renderApp("/reports?page=9");
    await waitFor(() => expect(router.state.location.search).toBe("?page=3"));
  });

  it("allows select-all at exactly 1000 and fetches 10 pages of 100", async () => {
    const calls = pagedApi(1000);
    renderApp("/reports");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("checkbox", { name: "Select 1 Aspen Rd" }));
    const button = screen.getByRole("button", { name: /Select all 1,000 matching/ });
    expect(button).toBeEnabled();
    await user.click(button);
    expect(await screen.findByText("1,000 selected")).toBeInTheDocument();
    const idCalls = listCalls(calls).filter((c) => c.query.get("sort") === "id");
    expect(idCalls).toHaveLength(10);
    expect(idCalls.every((c) => c.query.get("per_page") === "100")).toBe(true);
  });
});
