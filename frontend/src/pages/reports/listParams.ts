/**
 * The reports list's state lives in the query string. This module converts between the URL,
 * a typed state, and the API's query parameters. Defaults are omitted from the URL.
 */

export const ALL_STATUSES = [
  "draft",
  "queued",
  "generating",
  "ready",
  "failed",
  "archived",
] as const;
export type Status = (typeof ALL_STATUSES)[number];

export const SORT_FIELDS = [
  "address",
  "parcel_id",
  "building_id",
  "assessor",
  "assess_date",
  "total_score",
  "status",
  "generated_at",
] as const;
export type SortField = (typeof SORT_FIELDS)[number];

export const DEFAULT_SORT = "-generated_at";
export const PER_PAGE_OPTIONS = [25, 50, 100] as const;
export const DEFAULT_PER_PAGE = 50;

export interface ListState {
  q: string;
  /** Selected statuses, in canonical order. Empty means no status filter. */
  statuses: Status[];
  /** "Show archived": adds archived to the statuses (or all six when none are selected). */
  archived: boolean;
  project: number | null;
  risk: string | null;
  scoreMin: number | null;
  scoreMax: number | null;
  sort: string;
  page: number;
  perPage: number;
}

export const DEFAULT_STATE: ListState = {
  q: "",
  statuses: [],
  archived: false,
  project: null,
  risk: null,
  scoreMin: null,
  scoreMax: null,
  sort: DEFAULT_SORT,
  page: 1,
  perPage: DEFAULT_PER_PAGE,
};

export type FilterPatch = Partial<
  Pick<ListState, "q" | "statuses" | "archived" | "project" | "risk" | "scoreMin" | "scoreMax">
>;

function positiveInt(raw: string | null): number | null {
  if (raw == null || !/^\d+$/.test(raw.trim())) return null;
  const n = Number(raw);
  return n > 0 && Number.isSafeInteger(n) ? n : null;
}

function finiteNumber(raw: string | null): number | null {
  if (raw == null || raw.trim() === "") return null;
  const n = Number(raw);
  return Number.isFinite(n) ? n : null;
}

function canonicalStatuses(values: Iterable<string>): Status[] {
  const wanted = new Set(values);
  return ALL_STATUSES.filter((s) => wanted.has(s));
}

export function normalizeSort(raw: string | null | undefined): string {
  const field = (raw ?? "").replace(/^-/, "");
  return (SORT_FIELDS as readonly string[]).includes(field) ? (raw as string) : DEFAULT_SORT;
}

export function parseListParams(params: URLSearchParams): ListState {
  let scoreMin = finiteNumber(params.get("score_min"));
  let scoreMax = finiteNumber(params.get("score_max"));
  if (scoreMin != null && scoreMax != null && scoreMin > scoreMax) {
    [scoreMin, scoreMax] = [scoreMax, scoreMin];
  }
  const perPage = Number(params.get("per_page"));
  return {
    q: (params.get("q") ?? "").trim(),
    statuses: canonicalStatuses((params.get("status") ?? "").split(",").map((s) => s.trim())),
    archived: params.get("archived") === "1",
    project: positiveInt(params.get("project")),
    risk: params.get("risk")?.trim() || null,
    scoreMin,
    scoreMax,
    sort: normalizeSort(params.get("sort")),
    page: positiveInt(params.get("page")) ?? 1,
    perPage: (PER_PAGE_OPTIONS as readonly number[]).includes(perPage) ? perPage : DEFAULT_PER_PAGE,
  };
}

/** The URL query for `state`, with every default left out. */
export function toSearchParams(state: ListState): URLSearchParams {
  const params = new URLSearchParams();
  if (state.q) params.set("q", state.q);
  if (state.statuses.length) params.set("status", state.statuses.join(","));
  if (state.archived) params.set("archived", "1");
  if (state.project != null) params.set("project", String(state.project));
  if (state.risk) params.set("risk", state.risk);
  if (state.scoreMin != null) params.set("score_min", String(state.scoreMin));
  if (state.scoreMax != null) params.set("score_max", String(state.scoreMax));
  if (state.sort !== DEFAULT_SORT) params.set("sort", state.sort);
  if (state.page > 1) params.set("page", String(state.page));
  if (state.perPage !== DEFAULT_PER_PAGE) params.set("per_page", String(state.perPage));
  return params;
}

/** The statuses the API should return, or undefined for its default (all but archived). */
export function apiStatuses(state: ListState): Status[] | undefined {
  const wanted = new Set<string>(state.statuses);
  if (state.archived) {
    if (wanted.size === 0) return [...ALL_STATUSES];
    wanted.add("archived");
  }
  return wanted.size ? canonicalStatuses(wanted) : undefined;
}

export interface CountsQuery {
  q?: string;
  status?: string;
  project_id?: number;
  risk_rate?: string;
  total_score_min?: number;
  total_score_max?: number;
}

export interface ListQuery extends CountsQuery {
  sort: string;
  page: number;
  per_page: number;
}

/** Filters only; the server ignores the status and risk filters for their own breakdowns. */
export function toCountsQuery(state: ListState): CountsQuery {
  const query: CountsQuery = {};
  if (state.q) query.q = state.q;
  const statuses = apiStatuses(state);
  if (statuses) query.status = statuses.join(",");
  if (state.project != null) query.project_id = state.project;
  if (state.risk) query.risk_rate = state.risk;
  if (state.scoreMin != null) query.total_score_min = state.scoreMin;
  if (state.scoreMax != null) query.total_score_max = state.scoreMax;
  return query;
}

export function toListQuery(state: ListState): ListQuery {
  return {
    ...toCountsQuery(state),
    sort: state.sort,
    page: state.page,
    per_page: state.perPage,
  };
}

/** Change filters: the page resets to 1. */
export function withFilters(state: ListState, patch: FilterPatch): ListState {
  return { ...state, ...patch, page: 1 };
}

export function hasFilters(state: ListState): boolean {
  return (
    state.q !== "" ||
    state.statuses.length > 0 ||
    state.archived ||
    state.project != null ||
    state.risk != null ||
    state.scoreMin != null ||
    state.scoreMax != null
  );
}

/** Key of the filters only (no sort or paging), to detect "the filter changed". */
export function filterKey(state: ListState): string {
  return JSON.stringify([
    state.q,
    state.statuses,
    state.archived,
    state.project,
    state.risk,
    state.scoreMin,
    state.scoreMax,
  ]);
}

/** Clear every filter (the project too), keeping the sort and page size. */
export function clearedFilters(state: ListState): ListState {
  return { ...DEFAULT_STATE, sort: state.sort, perPage: state.perPage };
}

const KNOWN = ["low", "moderate", "high", "extreme"];

/** Low to Extreme first, other ratings alphabetically, "Not rated" (null) last. */
export function orderRiskRates<T extends { risk_rate?: string | null }>(rates: T[]): T[] {
  const rank = (name: string | null | undefined) => {
    if (name == null) return Number.MAX_SAFE_INTEGER;
    const known = KNOWN.indexOf(name.toLowerCase());
    return known >= 0 ? known : KNOWN.length;
  };
  return [...rates].sort((a, b) => {
    const diff = rank(a.risk_rate) - rank(b.risk_rate);
    return diff || (a.risk_rate ?? "").localeCompare(b.risk_rate ?? "");
  });
}
