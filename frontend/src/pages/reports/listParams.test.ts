import { describe, expect, it } from "vitest";
import {
  DEFAULT_STATE,
  apiStatuses,
  orderRiskRates,
  parseListParams,
  toCountsQuery,
  toListQuery,
  toSearchParams,
  withFilters,
} from "./listParams";

const parse = (search: string) => parseListParams(new URLSearchParams(search));

describe("listParams", () => {
  it("uses defaults for an empty query and omits them again", () => {
    expect(parse("")).toEqual(DEFAULT_STATE);
    expect(toSearchParams(DEFAULT_STATE).toString()).toBe("");
  });

  it("round-trips a full query to the API parameters", () => {
    const state = parse("status=failed&project=3&sort=-generated_at&page=2");
    expect(toListQuery(state)).toEqual({
      status: "failed",
      project_id: 3,
      sort: "-generated_at",
      page: 2,
      per_page: 50,
    });
    // sort=-generated_at is the default and is dropped from the URL
    expect(toSearchParams(state).toString()).toBe("status=failed&project=3&page=2");
  });

  it("drops unknown statuses, sorts and bad numbers", () => {
    const state = parse("status=bogus,ready&sort=nope&page=0&per_page=7&project=-2&score_min=abc");
    expect(state.statuses).toEqual(["ready"]);
    expect(state.sort).toBe("-generated_at");
    expect(state.page).toBe(1);
    expect(state.perPage).toBe(50);
    expect(state.project).toBeNull();
    expect(state.scoreMin).toBeNull();
  });

  it("sends all six statuses for archived=1 without a status", () => {
    expect(apiStatuses(parse("archived=1"))).toHaveLength(6);
    expect(toListQuery(parse("archived=1&status=failed")).status).toBe("failed,archived");
    expect(toListQuery(parse("")).status).toBeUndefined();
  });

  it("swaps a reversed score range", () => {
    expect(toCountsQuery(parse("score_min=50&score_max=10"))).toEqual({
      total_score_min: 10,
      total_score_max: 50,
    });
  });

  it("resets the page when a filter changes", () => {
    expect(withFilters(parse("page=4"), { risk: "High" }).page).toBe(1);
  });

  it("orders ratings Low to Extreme, others, then not rated", () => {
    const rates = [
      { risk_rate: null },
      { risk_rate: "Zeta" },
      { risk_rate: "High" },
      { risk_rate: "Low" },
      { risk_rate: "Alpha" },
    ];
    expect(orderRiskRates(rates).map((r) => r.risk_rate)).toEqual([
      "Low",
      "High",
      "Alpha",
      "Zeta",
      null,
    ]);
  });
});
