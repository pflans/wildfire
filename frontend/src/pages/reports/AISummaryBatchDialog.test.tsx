import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { jsonResponse } from "../../test/render";
import { AISummaryBatchDialog } from "./AISummaryBatchDialog";
import { AISummaryBatchStatus } from "./AISummaryBatchStatus";

type Json = Record<string, unknown>;

interface Call {
  method: string;
  path: string;
  body: Json | null;
}

function mockApi(handle: (call: Call) => unknown): Call[] {
  const calls: Call[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const request = input as Request;
    const text = request.method === "GET" ? "" : await request.clone().text();
    const call: Call = {
      method: request.method,
      path: new URL(request.url).pathname,
      body: text ? (JSON.parse(text) as Json) : null,
    };
    calls.push(call);
    const result = handle(call);
    return result instanceof Response ? result : jsonResponse(result ?? {});
  });
  return calls;
}

function estimate(force: boolean): Json {
  return {
    report_count: force ? 3 : 2,
    skipped: force ? [] : [{ report_id: 3, reason: "current" }],
    input_tokens: force ? 9000 : 6000,
    model: "claude-sonnet-5-5",
    cost_usd: force ? { low: 0.02, high: 0.07 } : { low: 0.012, high: 0.05 },
    note: "The system prompt is cached.",
  };
}

function api(calls?: { job?: Json }) {
  return mockApi((call) => {
    if (call.path === "/api/v1/ai/summary/estimate") return estimate(!!call.body?.force);
    if (call.path === "/api/v1/ai/summary/batch")
      return jsonResponse(calls?.job ?? { id: 41, status: "queued" }, 202);
    return undefined;
  });
}

afterEach(() => vi.restoreAllMocks());

describe("AISummaryBatchDialog", () => {
  it("enables Submit only after the confirmation and sends the selection", async () => {
    const calls = api();
    const onStarted = vi.fn();
    render(<AISummaryBatchDialog reportIds={[1, 2, 3]} onClose={vi.fn()} onStarted={onStarted} />);

    expect(await screen.findByText("6,000")).toBeInTheDocument();
    expect(screen.getByText("$0.012 to $0.050")).toBeInTheDocument();
    const submit = screen.getByRole("button", { name: "Submit" });
    expect(submit).toBeDisabled();

    await userEvent.click(screen.getByRole("checkbox", { name: /I understand/ }));
    expect(submit).toBeEnabled();
    await userEvent.click(submit);

    await waitFor(() => expect(onStarted).toHaveBeenCalledWith(41));
    expect(calls.map((c) => [c.path, c.body])).toEqual([
      ["/api/v1/ai/summary/estimate", { report_ids: [1, 2, 3], all_stale: false, force: false }],
      [
        "/api/v1/ai/summary/batch",
        { report_ids: [1, 2, 3], all_stale: false, force: false, confirmed: true },
      ],
    ]);
  });

  it("refreshes the estimate when Force is ticked and asks for a new confirmation", async () => {
    const calls = api();
    render(<AISummaryBatchDialog reportIds={[1, 2, 3]} onClose={vi.fn()} onStarted={vi.fn()} />);
    await screen.findByText("6,000");
    await userEvent.click(screen.getByRole("checkbox", { name: /I understand/ }));

    await userEvent.click(screen.getByRole("checkbox", { name: /Force/ }));
    expect(await screen.findByText("9,000")).toBeInTheDocument();
    expect(screen.getByRole("checkbox", { name: /I understand/ })).not.toBeChecked();
    expect(screen.getByRole("button", { name: "Submit" })).toBeDisabled();
    expect(calls.at(-1)?.body).toEqual({ report_ids: [1, 2, 3], all_stale: false, force: true });
  });

  it("asks for every stale summary without a Force option", async () => {
    const calls = api();
    render(<AISummaryBatchDialog reportIds={null} onClose={vi.fn()} onStarted={vi.fn()} />);
    await screen.findByText("6,000");
    expect(screen.queryByRole("checkbox", { name: /Force/ })).not.toBeInTheDocument();
    expect(calls[0]?.body).toEqual({ all_stale: true, force: false });
  });

  it("shows the running job when one is already active", async () => {
    mockApi((call) =>
      call.path.endsWith("/estimate")
        ? estimate(false)
        : jsonResponse(
            { error: { code: "conflict", message: "Already running.", details: { job_id: 7 } } },
            409,
          ),
    );
    const onStarted = vi.fn();
    render(<AISummaryBatchDialog reportIds={[1]} onClose={vi.fn()} onStarted={onStarted} />);
    await screen.findByText("6,000");
    await userEvent.click(screen.getByRole("checkbox", { name: /I understand/ }));
    await userEvent.click(screen.getByRole("button", { name: "Submit" }));
    await waitFor(() => expect(onStarted).toHaveBeenCalledWith(7));
  });
});

describe("AISummaryBatchStatus", () => {
  it("shows the end-of-run report", async () => {
    mockApi(() => ({
      id: 41,
      type: "ai_summary_batch",
      status: "succeeded",
      payload: {},
      attempts: 1,
      max_attempts: 3,
      created_at: "2026-10-22T00:00:00+00:00",
      result: {
        run_report: {
          processed: 2,
          skipped: 1,
          failed: 1,
          input_tokens: 1000,
          output_tokens: 800,
          cache_read_tokens: 3000,
          cache_write_tokens: 2000,
          total_tokens: 6800,
          cache_hit_rate: 0.5,
          skipped_reports: [{ report_id: 3, reason: "current" }],
          failures: [{ report_id: 4, error: "request errored" }],
        },
      },
    }));
    render(<AISummaryBatchStatus jobId={41} onDismiss={vi.fn()} />);
    expect(await screen.findByText("Done")).toBeInTheDocument();
    expect(screen.getByText("50%")).toBeInTheDocument();
    expect(screen.getByText(/6,800/)).toBeInTheDocument();
    expect(screen.getByText("Report #4: request errored")).toBeInTheDocument();
  });
});
