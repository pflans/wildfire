import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { jsonResponse } from "../../test/render";
import { AISummaryBatchDialog } from "./AISummaryBatchDialog";

type Json = Record<string, unknown>;

interface Call {
  method: string;
  path: string;
  body: Json | null;
}

function estimate(force: boolean): Json {
  return {
    report_count: force ? 3 : 2,
    skipped: force ? [] : [{ report_id: 3, reason: "current" }],
    input_tokens: force ? 9000 : 6000,
    model: "claude-sonnet-5-5",
    cost_usd: force ? { low: 0.01, high: 0.07 } : { low: 0.006, high: 0.05 },
    note: "The system prompt is cached.",
  };
}

const RUN_REPORT = {
  processed: 1,
  skipped: 1,
  failed: 1,
  input_tokens: 2000,
  output_tokens: 900,
  cache_read_tokens: 1500,
  cache_write_tokens: 1500,
  total_tokens: 5900,
  cache_hit_rate: 0.3,
  skipped_reports: [{ report_id: 3, reason: "current" }],
  failures: [{ report_id: 2, error: "request errored" }],
};

function job(status: string, extra: Json = {}): Json {
  return {
    id: 9,
    type: "ai_summary_batch",
    status,
    payload: {},
    attempts: 0,
    max_attempts: 3,
    created_at: "2026-10-22T00:00:00+00:00",
    ...extra,
  };
}

function mockApi(jobs: Json[] = [job("succeeded", { result: { run_report: RUN_REPORT } })]) {
  const calls: Call[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const request = input as Request;
    const text = request.method === "GET" ? "" : await request.clone().text();
    const call = {
      method: request.method,
      path: new URL(request.url).pathname,
      body: text ? (JSON.parse(text) as Json) : null,
    };
    calls.push(call);
    if (call.path === "/api/v1/ai/summary/estimate")
      return jsonResponse(estimate(!!call.body?.force));
    if (call.path === "/api/v1/ai/summary/batch") return jsonResponse(job("queued"), 202);
    if (call.path === "/api/v1/jobs/9") return jsonResponse(jobs.shift() ?? job("running"));
    return jsonResponse({}, 404);
  });
  return calls;
}

const submit = () => screen.getByRole("button", { name: "Submit" });
const estimateList = () => within(screen.getByLabelText("Estimate"));

afterEach(() => vi.restoreAllMocks());

describe("AI summary batch dialog", () => {
  it("shows the estimate and keeps Submit disabled until confirmed", async () => {
    const calls = mockApi();
    render(<AISummaryBatchDialog reportIds={[1, 2, 3]} onClose={() => undefined} />);
    await screen.findByText("6,000");
    expect(calls[0]?.body).toEqual({ report_ids: [1, 2, 3], all_stale: false, force: false });
    expect(estimateList().getByText("$0.006 – $0.050")).toBeInTheDocument();
    expect(screen.getByText("The system prompt is cached.")).toBeInTheDocument();
    expect(submit()).toBeDisabled();
    await userEvent.click(screen.getByRole("checkbox", { name: /I understand/ }));
    expect(submit()).toBeEnabled();
  });

  it("refreshes the estimate when force changes and asks for confirmation again", async () => {
    const calls = mockApi();
    render(<AISummaryBatchDialog reportIds={[1, 2, 3]} onClose={() => undefined} />);
    await userEvent.click(await screen.findByRole("checkbox", { name: /I understand/ }));
    await userEvent.click(screen.getByRole("checkbox", { name: "Force (include current)" }));
    await screen.findByText("9,000");
    expect(calls.at(-1)?.body).toEqual({ report_ids: [1, 2, 3], all_stale: false, force: true });
    expect(screen.getByRole("checkbox", { name: /I understand/ })).not.toBeChecked();
    expect(submit()).toBeDisabled();
  });

  it("submits the confirmed request and shows the end-of-run report", async () => {
    const calls = mockApi([
      job("running", { progress: { stage: "batch", completed: 1, total: 3 } }),
      job("succeeded", { result: { run_report: RUN_REPORT } }),
    ]);
    render(<AISummaryBatchDialog reportIds={[1, 2, 3]} onClose={() => undefined} />);
    await userEvent.click(await screen.findByRole("checkbox", { name: "Force (include current)" }));
    await userEvent.click(await screen.findByRole("checkbox", { name: /I understand/ }));
    await userEvent.click(submit());
    const batch = calls.find((c) => c.path === "/api/v1/ai/summary/batch");
    expect(batch?.body).toEqual({
      report_ids: [1, 2, 3],
      all_stale: false,
      force: true,
      confirmed: true,
    });
    expect(await screen.findByText(/1 of 3 done/, {}, { timeout: 3000 })).toBeInTheDocument();
    const report = await screen.findByLabelText("Run report", {}, { timeout: 3000 });
    expect(within(report).getByText("30%")).toBeInTheDocument();
    expect(within(report).getByText(/5,900/)).toBeInTheDocument();
    expect(screen.getByText(/request errored/)).toBeInTheDocument();
  });

  it("asks for all stale summaries without a force option", async () => {
    const calls = mockApi();
    render(<AISummaryBatchDialog reportIds={null} onClose={() => undefined} />);
    await screen.findByText("6,000");
    expect(calls[0]?.body).toEqual({ all_stale: true, force: false });
    expect(screen.queryByRole("checkbox", { name: "Force (include current)" })).toBeNull();
  });
});
