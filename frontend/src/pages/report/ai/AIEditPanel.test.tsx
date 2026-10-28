import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { Schemas } from "../../../api/client";
import { jsonResponse } from "../../../test/render";
import { AIEditPanel } from "./AIEditPanel";

type View = Schemas["AIEdit"];
type AIField = Schemas["AIField"];

function aiField(field: string, original: string, polished: string, extra: Partial<AIField> = {}) {
  return { field, original, polished, text: original, state: "human", accepted: false, ...extra };
}

function makeView(overrides: Partial<View> = {}): View {
  return {
    enabled: true,
    job: null,
    result: {
      result_id: 7,
      status: "pending_review",
      prompt_version: "v1",
      model: "claude-sonnet-5-5",
      created_at: "2026-10-20T09:00:00+00:00",
      stale: false,
      flags: [{ id: "m2", issue: "Text says no gaps but the score is 3." }],
      items: [
        {
          id: "m2",
          type: "marker",
          number: 2,
          finding: aiField("item:m2:finding", "dry grass by the deck", "Dry grass near the deck."),
          recommendation: aiField(
            "item:m2:recommendation",
            "mow it",
            "Mow the grass to 4 inches.",
            { text: "Mow the grass to 4 inches.", state: "ai", accepted: true },
          ),
        },
      ],
      notes: [{ id: "n1", ...aiField("note:n1", "Gutters clean.", "Gutters clean.") }],
      sections: [],
    },
    ...overrides,
  };
}

/** Fake the AI edit API; accept and revert answer with `after`. */
function mockApi(view: View, after: View = view, job?: Schemas["Job"]) {
  const requests: { method: string; path: string; body?: unknown }[] = [];
  let current = view;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const request = input as Request;
    const path = new URL(request.url).pathname;
    const body = request.method === "GET" ? undefined : await request.clone().json();
    requests.push({ method: request.method, path, body });
    if (path === "/api/v1/reports/4/ai/edit" && request.method === "POST") {
      return jsonResponse({ ...job, status: "queued" }, 202);
    }
    if (path === "/api/v1/reports/4/ai/edit") return jsonResponse(current);
    if (path.startsWith("/api/v1/reports/4/ai/edit/")) {
      current = after;
      return jsonResponse(after);
    }
    if (path.startsWith("/api/v1/jobs/")) {
      current = after;
      return jsonResponse({ ...job, status: "succeeded" });
    }
    return jsonResponse({ error: { code: "not_found", message: `No route ${path}` } }, 404);
  });
  return { posts: () => requests.filter((r) => r.method === "POST") };
}

const NARRATIVE = [
  { name: "n1", label: "Comments" },
  { name: "notes", label: "Internal notes" },
];

function panel(props: Partial<Parameters<typeof AIEditPanel>[0]> = {}) {
  return (
    <AIEditPanel
      reportId={4}
      disabled={false}
      reloadKey={0}
      drafts={{}}
      narrative={NARRATIVE}
      renderField={(name) => <p>Field {name}</p>}
      onChanged={vi.fn()}
      onDraft={vi.fn()}
      {...props}
    />
  );
}

async function renderPanel(
  onChanged = vi.fn(),
  props: Partial<Parameters<typeof AIEditPanel>[0]> = {},
) {
  render(panel({ onChanged, ...props }));
  await screen.findByText(/Prompt v1/);
  return onChanged;
}

afterEach(() => {
  vi.useRealTimers();
});

describe("AI edit panel", () => {
  it("shows flags above the edits, linked to their item", async () => {
    mockApi(makeView());
    await renderPanel();

    const flags = screen.getByRole("group", { name: "Flags" });
    expect(flags).toHaveTextContent("1 flag to check");
    expect(flags).toHaveTextContent("Marker 2: Text says no gaps but the score is 3.");
    expect(within(flags).getByRole("link", { name: "Marker 2" })).toHaveAttribute(
      "href",
      "#ai-edit-m2",
    );
    const marker = screen.getByRole("region", { name: "Marker 2" });
    expect(flags.compareDocumentPosition(marker) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("shows the AI text above the original, with the badge and actions of each field", async () => {
    mockApi(makeView());
    await renderPanel();
    expect(screen.queryByText(/Flags are advisory/)).toBeNull();

    const finding = screen.getByRole("group", { name: "Finding" });
    expect([...finding.querySelectorAll(".ai-text")].map((e) => e.textContent)).toEqual([
      "AI textDry grass near the deck.",
      "Originaldry grass by the deck",
    ]);
    expect(finding.querySelector("del, ins")).toBeNull();
    expect(within(finding).getByRole("button", { name: "Accept" })).toBeEnabled();
    expect(within(finding).queryByRole("button", { name: "Revert" })).toBeNull();

    // Accepted: the report text in an input, no comparison.
    const recommendation = screen.getByRole("group", { name: "Recommendation" });
    expect(within(recommendation).getByText("AI")).toBeInTheDocument();
    expect(within(recommendation).getByRole("textbox", { name: "Recommendation" })).toHaveValue(
      "Mow the grass to 4 inches.",
    );
    expect(recommendation.querySelector(".ai-text")).toBeNull();
    expect(within(recommendation).queryByRole("button", { name: "Accept" })).toBeNull();
    expect(within(recommendation).getByRole("button", { name: "Revert" })).toBeEnabled();

    // A note with no change leaves its narrative field in place.
    const narrative = screen.getByRole("group", { name: "Narrative" });
    expect(within(narrative).getByText("Field n1")).toBeInTheDocument();
    expect(within(narrative).getByText("Field notes")).toBeInTheDocument();
  });

  it("puts a pending note in place of its narrative field", async () => {
    const view = makeView();
    (view.result as Schemas["AIEditResult"]).notes[0]!.polished = "The gutters are clean.";
    mockApi(view);
    await renderPanel();

    const narrative = screen.getByRole("group", { name: "Narrative" });
    expect(within(narrative).queryByText("Field n1")).toBeNull();
    const note = within(narrative).getByRole("group", { name: "Comments" });
    expect(note).toHaveTextContent("AI textThe gutters are clean.");
    expect(within(note).getByRole("button", { name: "Accept" })).toBeEnabled();
  });

  it("never offers to accept over a hand edit of accepted text", async () => {
    const view = makeView();
    const item = (view.result as Schemas["AIEditResult"]).items[0]!;
    item.recommendation = {
      ...item.recommendation,
      text: "Mow it short.",
      state: "ai-edited-by-human",
    };
    mockApi(view);
    await renderPanel();

    const recommendation = screen.getByRole("group", { name: "Recommendation" });
    expect(within(recommendation).getByRole("textbox")).toHaveValue("Mow it short.");
    expect(within(recommendation).queryByRole("button", { name: "Accept" })).toBeNull();
    expect(within(recommendation).getByRole("button", { name: "Revert" })).toBeEnabled();
  });

  it("edits accepted text as a draft for the page to save", async () => {
    mockApi(makeView());
    const onDraft = vi.fn();
    const { rerender } = render(panel({ onDraft }));
    const input = await screen.findByRole("textbox", { name: "Recommendation" });

    await userEvent.type(input, "!");
    expect(onDraft).toHaveBeenLastCalledWith(
      "item:m2:recommendation",
      "Mow the grass to 4 inches.!",
    );

    rerender(panel({ onDraft, drafts: { "item:m2:recommendation": "Mow it short." } }));
    const recommendation = screen.getByRole("group", { name: "Recommendation" });
    expect(within(recommendation).getByRole("textbox")).toHaveValue("Mow it short.");
    expect(within(recommendation).getByText("Unsaved")).toBeInTheDocument();
  });

  it("accepts one field, then all, even with flags", async () => {
    const after = makeView();
    const { posts } = mockApi(makeView(), after);
    const onChanged = await renderPanel();

    const finding = screen.getByRole("group", { name: "Finding" });
    await userEvent.click(within(finding).getByRole("button", { name: "Accept" }));
    await userEvent.click(screen.getByRole("button", { name: "Accept all" }));

    await waitFor(() => expect(posts()).toHaveLength(2));
    expect(posts()[0]).toMatchObject({
      path: "/api/v1/reports/4/ai/edit/accept",
      body: { result_id: 7, fields: ["item:m2:finding"] },
    });
    // Accept all names the pending fields; the accepted recommendation is left alone.
    expect(posts()[1]).toMatchObject({
      path: "/api/v1/reports/4/ai/edit/accept",
      body: { result_id: 7, fields: ["item:m2:finding"] },
    });
    expect(onChanged).toHaveBeenCalledWith("AI edit accepted. Regenerate to update the report.");
  });

  it("reverts a field and shows its new state", async () => {
    const after = makeView();
    const item = (after.result as Schemas["AIEditResult"]).items[0]!;
    item.recommendation = { ...item.recommendation, text: "mow it", state: "human" };
    const { posts } = mockApi(makeView(), after);
    await renderPanel();

    const recommendation = screen.getByRole("group", { name: "Recommendation" });
    await userEvent.click(within(recommendation).getByRole("button", { name: "Revert" }));

    expect(
      await within(recommendation).findByRole("button", { name: "Accept" }),
    ).toBeInTheDocument();
    expect(within(recommendation).queryByText("AI")).toBeNull();
    expect(posts()).toEqual([
      expect.objectContaining({
        path: "/api/v1/reports/4/ai/edit/revert",
        body: { fields: ["item:m2:recommendation"] },
      }),
    ]);
  });

  it("re-runs only on click, shows the job, then loads the new result", async () => {
    vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
    const after = makeView();
    (after.result as Schemas["AIEditResult"]).prompt_version = "v2";
    const job = { id: 31, type: "ai_edit" } as Schemas["Job"];
    const { posts } = mockApi(makeView(), after, job);
    await renderPanel();
    expect(posts()).toEqual([]);

    await userEvent.click(screen.getByRole("button", { name: "Run AI edit" }));
    expect(await screen.findByText("AI edit queued")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Run AI edit" })).toBeDisabled();
    expect(posts()[0]).toMatchObject({ path: "/api/v1/reports/4/ai/edit", body: { force: true } });

    await vi.advanceTimersByTimeAsync(1500);
    expect(await screen.findByText(/Prompt v2/)).toBeInTheDocument();
    expect(screen.queryByText("AI edit queued")).toBeNull();
  });

  it("shows an empty state without a run button when AI is off", async () => {
    mockApi(makeView({ enabled: false, result: null }));
    render(panel());

    expect(await screen.findByText(/AI is turned off for this app/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Run AI edit" })).toBeNull();
  });

  it("warns when the result is stale", async () => {
    const view = makeView();
    (view.result as Schemas["AIEditResult"]).stale = true;
    mockApi(view);
    await renderPanel();

    expect(
      screen.getByText(/The findings, notes or section recommendations changed after this edit/),
    ).toBeInTheDocument();
  });

  it("reviews each section's recommendations: AI text over the original, accept and a flag link", async () => {
    const view = makeView();
    const result = view.result as Schemas["AIEditResult"];
    result.sections = [
      {
        id: "zone_1",
        recommendations: aiField(
          "section:zone_1:recommendations",
          "pull the junipers\nRake.",
          "Remove the junipers.\nRake.",
        ),
      },
    ];
    result.flags = [{ id: "zone_1", issue: "Zone 1 has no mulch item." }];
    const onLoad = vi.fn();
    const { posts } = mockApi(view, makeView());
    await renderPanel(vi.fn(), { onLoad });

    const zone = screen.getByRole("region", { name: "Zone 1 recommendations" });
    expect(within(zone).getByRole("heading", { name: "Zone 1" })).toBeInTheDocument();
    const field = within(zone).getByRole("group", { name: "Recommendations" });
    expect(field).toHaveTextContent("AI textRemove the junipers.");
    expect(field).toHaveTextContent("Originalpull the junipers");
    const flags = screen.getByRole("group", { name: "Flags" });
    expect(within(flags).getByRole("link", { name: "Zone 1 recommendations" })).toHaveAttribute(
      "href",
      "#ai-edit-zone_1",
    );
    expect(onLoad).toHaveBeenCalledWith(view);

    await userEvent.click(within(field).getByRole("button", { name: "Accept" }));
    await waitFor(() => expect(posts()).toHaveLength(1));
    expect(posts()[0]).toMatchObject({
      body: { result_id: 7, fields: ["section:zone_1:recommendations"] },
    });
  });

  it("accepts pending section recommendations with Accept all", async () => {
    const view = makeView();
    (view.result as Schemas["AIEditResult"]).sections = [
      {
        id: "structural",
        recommendations: aiField("section:structural:recommendations", "seal gaps", "Seal gaps."),
      },
    ];
    const { posts } = mockApi(view, makeView());
    await renderPanel();

    await userEvent.click(screen.getByRole("button", { name: "Accept all" }));
    await waitFor(() => expect(posts()).toHaveLength(1));
    expect(posts()[0]!.body).toMatchObject({
      fields: expect.arrayContaining(["section:structural:recommendations"]),
    });
  });
});
