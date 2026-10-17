import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";
import type { Schemas } from "../../api/client";
import { componentLevel, totalLevel } from "../../lib/format";
import { ScoreSummary } from "./ScoreSummary";

type Report = Schemas["ReportDetail"];

function field(label: string, value: unknown, overridden = false) {
  return { label, origin: "attributes", kind: "integer", value, overridden };
}

function makeReport(id = 4): Report {
  return {
    id,
    objectid: 410,
    profile: "eagle_cove",
    status: "ready",
    risk_rate: "Moderate",
    total_score: 17,
    override_count: 1,
    created_at: "2026-09-30T10:00:00+00:00",
    updated_at: "2026-10-10T15:03:00+00:00",
    version_count: 3,
    fields: {
      parcel_acres: { ...field("Parcel acres", 1.2), origin: "version", kind: "number" },
      risk_rate: { ...field("Overall Ignition Vulnerability Rating", "Moderate"), kind: "string" },
      score_z1: field("Zone 1", 0),
      score_z2: field("Zone 2", 3),
      score_z3: field("Zone 3", 6, true),
      score_str: field("Structural Hardening and Ember Resistance", 8),
      score_acc: field("Site and Access", null),
    },
    overrides: [],
    cover: { source: "streetview", upload_url: null },
  };
}

function tile(label: string) {
  const term = screen.getByText(label, { selector: "dt" });
  return within(term.parentElement as HTMLElement);
}

afterEach(() => localStorage.clear());

describe("score summary", () => {
  it("shows the rating, the total, and every score component", () => {
    render(<ScoreSummary report={makeReport()} />);

    expect(tile("Overall Ignition Vulnerability Rating").getByText("Moderate")).toBeInTheDocument();
    expect(tile("Total score").getByText("17")).toBeInTheDocument();
    expect(tile("Total score").getByText("Moderate")).toHaveClass("score-level", "warn");
    expect(tile("Zone 1").getByText("Low")).toHaveClass("ok");
    expect(tile("Zone 2").getByText("Medium")).toHaveClass("warn");
    expect(tile("Zone 3").getByText("High")).toHaveClass("bad");
    expect(tile("Zone 3").getByText("Edited")).toBeInTheDocument();
    expect(tile("Structural Hardening and Ember Resistance").getByText("8")).toBeInTheDocument();
    expect(tile("Site and Access").getByText("–")).toBeInTheDocument();
    expect(screen.queryByText("Parcel acres")).not.toBeInTheDocument();
  });

  it("collapses to a one-line summary and remembers it per report", async () => {
    const user = userEvent.setup();
    const { unmount } = render(<ScoreSummary report={makeReport(4)} />);

    await user.click(screen.getByRole("button", { name: "Scores" }));
    expect(screen.getByRole("button", { name: "Scores" })).toHaveAttribute(
      "aria-expanded",
      "false",
    );
    expect(screen.queryByText("Zone 1")).not.toBeInTheDocument();
    expect(screen.getByText("Total")).toHaveTextContent("Total 17");
    expect(localStorage.getItem("report-scores-collapsed:4")).toBe("1");
    unmount();

    // Another report keeps its own state.
    const other = render(<ScoreSummary report={makeReport(5)} />);
    expect(screen.getByText("Zone 1")).toBeInTheDocument();
    other.unmount();

    // The first report opens collapsed again, and expanding it forgets the state.
    render(<ScoreSummary report={makeReport(4)} />);
    expect(screen.queryByText("Zone 1")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Scores" }));
    expect(screen.getByText("Zone 1")).toBeInTheDocument();
    expect(localStorage.getItem("report-scores-collapsed:4")).toBeNull();
  });

  it("bands scores the same way as the generated report", () => {
    expect([0, 1, 3, 4].map((n) => componentLevel(n)?.text)).toEqual([
      "Low",
      "Medium",
      "Medium",
      "High",
    ]);
    expect([14, 15, 29, 30].map((n) => totalLevel(n)?.text)).toEqual([
      "Low",
      "Moderate",
      "Moderate",
      "High",
    ]);
    expect(totalLevel(null)).toBeNull();
  });
});
