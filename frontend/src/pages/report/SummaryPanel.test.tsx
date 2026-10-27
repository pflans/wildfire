import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import type { Schemas } from "../../api/client";
import { jsonResponse } from "../../test/render";
import { SummaryPanel } from "./SummaryPanel";

type Summary = Schemas["AISummary"];

function part(name: string, text: string, state = "ai") {
  return { field: `summary:${name}`, text, ai_text: text, state };
}

function makeSummary(extra: Partial<Schemas["AISummaryResult"]> = {}): Summary {
  return {
    enabled: true,
    job: null,
    result: {
      result_id: 7,
      prompt_version: "v1",
      model: "claude-sonnet-5-5",
      created_at: "2026-10-11T09:00:00+00:00",
      rating_band: "Moderate",
      stale: false,
      strengths: part("strengths", "The roof is Class A."),
      improvements: part("improvements", "Clear the gutters."),
      conclusion: part("conclusion", "The home has moderate risk."),
      ...extra,
    },
  };
}

const PROMPT: Schemas["AISummaryPrompt"] = {
  result_id: 7,
  prompt_version: "v1",
  model: "claude-sonnet-5-5",
  system_prompt: "You write the summary of a wildfire report.",
  user_message: '{"rating_band": "Moderate"}',
  payload: { rating_band: "Moderate" },
};

/** Fake the summary API. `summaries` are returned by successive GETs (the last one repeats). */
function mockApi(summaries: Summary[], jobs: Schemas["Job"][] = []) {
  const requests: { method: string; path: string; body?: unknown }[] = [];
  let gets = 0;
  let polls = 0;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const request = input as Request;
    const path = new URL(request.url).pathname;
    const body = request.method === "GET" ? undefined : await request.clone().json();
    requests.push({ method: request.method, path, body });
    if (path === "/api/v1/reports/4/ai/summary" && request.method === "POST") {
      return jsonResponse(job("queued"), 202);
    }
    if (path === "/api/v1/reports/4/ai/summary") {
      return jsonResponse(summaries[Math.min(gets++, summaries.length - 1)]);
    }
    if (path === "/api/v1/reports/4/ai/summary/prompt") return jsonResponse(PROMPT);
    if (path === "/api/v1/jobs/12") return jsonResponse(jobs[Math.min(polls++, jobs.length - 1)]);
    return jsonResponse({ error: { code: "not_found", message: `No route ${path}` } }, 404);
  });
  return requests;
}

function job(status: string, error: string | null = null): Schemas["Job"] {
  return {
    id: 12,
    type: "ai_summary",
    status,
    report_id: 4,
    payload: {},
    attempts: 1,
    max_attempts: 3,
    error,
    created_at: "2026-10-11T09:00:00+00:00",
  };
}

describe("AI summary panel", () => {
  it("shows the summary fields it is given, the details and no stale banner", async () => {
    mockApi([makeSummary()]);
    render(
      <SummaryPanel reportId={4}>
        <p>Summary fields</p>
      </SummaryPanel>,
    );

    expect(await screen.findByText("Summary fields")).toBeInTheDocument();
    expect(screen.getByRole("group", { name: "Summary" })).toBeInTheDocument();
    expect(screen.getByText(/for the Moderate band · prompt v1/)).toBeInTheDocument();
    expect(screen.queryByText("Out of date.")).not.toBeInTheDocument();
  });

  it("shows the stale banner and does not regenerate on its own", async () => {
    const requests = mockApi([makeSummary({ stale: true })]);
    render(<SummaryPanel reportId={4} />);

    expect(await screen.findByText("Out of date.")).toBeInTheDocument();
    expect(requests.filter((r) => r.method === "POST")).toEqual([]);
  });

  it("regenerates on click, shows the job, then the new summary", async () => {
    const newer = makeSummary({ result_id: 8, conclusion: part("conclusion", "A new summary.") });
    const requests = mockApi(
      [makeSummary({ stale: true }), newer],
      [job("running"), job("succeeded")],
    );
    const onLoad = vi.fn();
    render(<SummaryPanel reportId={4} onLoad={onLoad} />);

    await userEvent.click(await screen.findByRole("button", { name: "Regenerate summary" }));
    expect(requests.find((r) => r.method === "POST")).toMatchObject({
      path: "/api/v1/reports/4/ai/summary",
      body: { force: true },
    });
    expect(await screen.findByText("Queued")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Regenerate summary" })).toBeDisabled();
    await waitFor(() => expect(onLoad).toHaveBeenLastCalledWith(newer), { timeout: 5000 });
    expect(screen.queryByText("Out of date.")).not.toBeInTheDocument();
  });

  it("shows why a summary job failed", async () => {
    mockApi([makeSummary()], [job("failed", "The rating band did not match.")]);
    render(<SummaryPanel reportId={4} />);

    await userEvent.click(await screen.findByRole("button", { name: "Regenerate summary" }));
    expect(
      await screen.findByText(/The rating band did not match/, {}, { timeout: 3000 }),
    ).toBeInTheDocument();
  });

  it("asks before replacing hand-edited text", async () => {
    const requests = mockApi([
      makeSummary({ strengths: part("strengths", "Mine.", "ai-edited-by-human") }),
    ]);
    render(<SummaryPanel reportId={4} />);

    await userEvent.click(await screen.findByRole("button", { name: "Regenerate summary" }));
    const dialog = screen.getByRole("dialog", { name: "Replace the edited summary?" });
    await userEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(requests.filter((r) => r.method === "POST")).toEqual([]);
  });

  it("shows the stored prompt read-only, with copy buttons", async () => {
    const requests = mockApi([makeSummary()]);
    const user = userEvent.setup();
    render(<SummaryPanel reportId={4} />);

    await user.click(await screen.findByRole("button", { name: "View prompt" }));
    const dialog = await screen.findByRole("dialog", { name: "Summary prompt" });
    expect(await within(dialog).findByText(PROMPT.system_prompt)).toBeInTheDocument();
    expect(within(dialog).getByText(PROMPT.user_message)).toBeInTheDocument();
    expect(within(dialog).getByText(/Prompt version v1 · claude-sonnet-5-5/)).toBeInTheDocument();
    expect(within(dialog).queryByRole("textbox")).not.toBeInTheDocument();
    expect(requests.map((r) => r.path)).toContain("/api/v1/reports/4/ai/summary/prompt");

    await user.click(within(dialog).getByRole("button", { name: "Copy User message" }));
    expect(await navigator.clipboard.readText()).toBe(PROMPT.user_message);
    expect(within(dialog).getByRole("button", { name: "Copy User message" })).toHaveTextContent(
      "Copied",
    );
  });

  it("says when there is no summary yet", async () => {
    mockApi([{ enabled: true, job: null, result: null }]);
    render(<SummaryPanel reportId={4} />);

    expect(await screen.findByText("No summary yet.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Generate summary" })).toBeEnabled();
  });

  it("explains when AI is not configured", async () => {
    mockApi([{ enabled: false, job: null, result: null }]);
    render(<SummaryPanel reportId={4} />);

    expect(await screen.findByText(/AI is not configured/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /summary/ })).not.toBeInTheDocument();
  });

  it("loads again when reloadKey changes", async () => {
    const requests = mockApi([makeSummary()]);
    const { rerender } = render(<SummaryPanel reportId={4} reloadKey={0} />);
    await screen.findByRole("button", { name: "View prompt" });
    rerender(<SummaryPanel reportId={4} reloadKey={1} />);
    await waitFor(() =>
      expect(requests.filter((r) => r.path === "/api/v1/reports/4/ai/summary")).toHaveLength(2),
    );
  });
});
