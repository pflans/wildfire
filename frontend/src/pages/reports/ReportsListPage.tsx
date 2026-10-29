import { useCallback, useEffect, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router";
import { ApiError, api, unwrap, type Schemas } from "../../api/client";
import { addressOf, errorMessage } from "../../lib/format";
import { AISummaryBatchDialog } from "./AISummaryBatchDialog";
import { AISummaryBatchStatus } from "./AISummaryBatchStatus";
import { FilterBar } from "./FilterBar";
import {
  clearedFilters,
  filterKey,
  hasFilters,
  parseListParams,
  toCountsQuery,
  toListQuery,
  toSearchParams,
  withFilters,
  type FilterPatch,
  type ListState,
  type Status,
} from "./listParams";
import { Pager } from "./Pager";
import { ReportsTable } from "./ReportsTable";
import { Scorecards } from "./Scorecards";
import { BULK_LIMIT, SelectionBar } from "./SelectionBar";
import { useSelection } from "./useSelection";

type Report = Schemas["ReportSummary"];
type Counts = Schemas["ReportCounts"];
type Meta = Schemas["PageMeta"];

const POLL_MS = 5000;
const ID_PAGE_SIZE = 100;
/** The batch AI summary job shown on this page, kept across reloads. */
const AI_JOB_KEY = "wildfire.aiSummaryBatchJob";

interface Loaded {
  /** Key of the request that produced this data. */
  key: string;
  rows?: Report[];
  meta?: Meta;
  counts?: Counts;
  error?: string;
}

function isList(value: unknown): value is { data: Report[]; meta: Meta } {
  return (
    typeof value === "object" && value !== null && Array.isArray((value as { data?: unknown }).data)
  );
}

function isCounts(value: unknown): value is Counts {
  return (
    typeof value === "object" && value !== null && "statuses" in value && "risk_rates" in value
  );
}

function skippedText(skipped: Schemas["Skipped"][]): string {
  const byReason = new Map<string, number>();
  for (const { reason } of skipped) byReason.set(reason, (byReason.get(reason) ?? 0) + 1);
  return [...byReason].map(([reason, n]) => `${reason.replaceAll("_", " ")}: ${n}`).join(", ");
}

/** Reports list and dashboard (wireframe 01). All state lives in the query string. */
export function ReportsListPage() {
  const [params, setParams] = useSearchParams();
  const paramsKey = params.toString();
  const state = useMemo(() => parseListParams(new URLSearchParams(paramsKey)), [paramsKey]);
  const listQuery = useMemo(() => toListQuery(state), [state]);
  const countsQuery = useMemo(() => toCountsQuery(state), [state]);

  const [reload, setReload] = useState(0);
  const [tick, setTick] = useState(0);
  const [loaded, setLoaded] = useState<Loaded | null>(null);
  const [snack, setSnack] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [selectingAll, setSelectingAll] = useState(false);
  const [projectNames, setProjectNames] = useState<Record<number, string>>({});
  // The reports of the open AI summary dialog; "stale" for every stale summary.
  const [aiDialog, setAiDialog] = useState<number[] | "stale" | null>(null);
  const [aiJobId, setAiJobId] = useState<number | null>(() => {
    const stored = Number(localStorage.getItem(AI_JOB_KEY));
    return stored > 0 ? stored : null;
  });

  function showAiJob(jobId: number | null) {
    if (jobId === null) localStorage.removeItem(AI_JOB_KEY);
    else localStorage.setItem(AI_JOB_KEY, String(jobId));
    setAiJobId(jobId);
  }

  const selection = useSelection(useMemo(() => filterKey(state), [state]));
  const requestKey = JSON.stringify([listQuery, countsQuery, reload]);

  const update = useCallback(
    (next: ListState, replace = false) => setParams(toSearchParams(next), { replace }),
    [setParams],
  );
  const changeFilters = (patch: FilterPatch) => update(withFilters(state, patch));

  // Fetch the list and the counts together; a newer request cancels the older one.
  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    Promise.all([
      api.GET("/api/v1/reports", { params: { query: listQuery }, signal }).then(unwrap),
      api.GET("/api/v1/reports/counts", { params: { query: countsQuery }, signal }).then(unwrap),
    ]).then(
      ([page, counts]) => {
        if (signal.aborted) return;
        if (!isList(page) || !isCounts(counts)) {
          setLoaded((prev) => ({
            ...prev,
            key: requestKey,
            error: "The API sent an unexpected response.",
          }));
          return;
        }
        setLoaded({ key: requestKey, rows: page.data, meta: page.meta, counts });
      },
      (error: unknown) => {
        if (signal.aborted) return;
        setLoaded((prev) => ({ ...prev, key: requestKey, error: errorMessage(error) }));
      },
    );
    return () => controller.abort();
  }, [listQuery, countsQuery, requestKey, tick]);

  // Poll while reports are queued or generating; not while the tab is hidden.
  const active =
    (loaded?.counts?.statuses.queued ?? 0) + (loaded?.counts?.statuses.generating ?? 0) > 0;
  useEffect(() => {
    if (!active) return;
    const id = setInterval(() => {
      if (!document.hidden) setTick((t) => t + 1);
    }, POLL_MS);
    return () => clearInterval(id);
  }, [active]);

  // Names for the "in <project>" sub-line (the top bar loads the same list for its picker).
  useEffect(() => {
    if (state.project == null) return;
    const controller = new AbortController();
    api
      .GET("/api/v1/projects", {
        params: { query: { per_page: 100, sort: "-created_at" } },
        signal: controller.signal,
      })
      .then(unwrap)
      .then(
        (page) => {
          if (!Array.isArray(page?.data)) return;
          setProjectNames(Object.fromEntries(page.data.map((b) => [b.id, b.name])));
        },
        () => undefined,
      );
    return () => controller.abort();
  }, [state.project]);

  // Auto-dismiss the snackbar.
  useEffect(() => {
    if (!snack) return;
    const id = setTimeout(() => setSnack(null), 8000);
    return () => clearTimeout(id);
  }, [snack]);

  const fresh = loaded?.key === requestKey;
  const rows = loaded?.rows;
  const meta = loaded?.meta;
  const counts = loaded?.counts;
  const error = fresh ? loaded?.error : undefined;

  // A page past the end (rows were removed, or a stale link): jump to the last page.
  useEffect(() => {
    if (fresh && meta && meta.total_pages >= 1 && state.page > meta.total_pages) {
      update({ ...state, page: meta.total_pages }, true);
    } else if (fresh && meta && meta.total_pages === 0 && state.page > 1) {
      update({ ...state, page: 1 }, true);
    }
  }, [fresh, meta, state, update]);

  const filtered = hasFilters(state);

  function onSort(field: string) {
    const current = state.sort.replace(/^-/, "");
    const next = current === field && !state.sort.startsWith("-") ? `-${field}` : field;
    update({ ...state, sort: next, page: 1 });
  }

  async function selectAllMatching() {
    if (!meta || meta.total > BULK_LIMIT) return;
    setSelectingAll(true);
    try {
      const ids: number[] = [];
      const pages = Math.ceil(meta.total / ID_PAGE_SIZE);
      for (let page = 1; page <= pages; page++) {
        const result = unwrap(
          await api.GET("/api/v1/reports", {
            params: { query: { ...countsQuery, sort: "id", page, per_page: ID_PAGE_SIZE } },
          }),
        );
        ids.push(...result.data.map((r) => r.id));
      }
      selection.replace(ids);
    } catch (e) {
      setSnack(errorMessage(e));
    } finally {
      setSelectingAll(false);
    }
  }

  async function regenerateSelected(resync: boolean) {
    const ids = [...selection.ids];
    setBusy(true);
    try {
      const result = unwrap(
        await api.POST("/api/v1/reports/regenerate", {
          body: { report_ids: ids, resync },
        }),
      );
      const queued = result.enqueued.length;
      selection.remove(result.enqueued.map((e) => e.report_id));
      setSnack(
        `Queued ${queued} ${queued === 1 ? "report" : "reports"}.` +
          (result.skipped.length
            ? ` Skipped ${result.skipped.length} (${skippedText(result.skipped)}).`
            : "") +
          (result.skipped.some((s) => s.reason === "resync_unsupported")
            ? " Re-sync works only for default-profile reports; regenerate those without re-sync."
            : ""),
      );
    } catch (e) {
      setSnack(errorMessage(e));
    } finally {
      setBusy(false);
      setReload((n) => n + 1);
    }
  }

  async function regenerateRow(report: Report) {
    try {
      unwrap(
        await api.POST("/api/v1/reports/{report_id}/regenerate", {
          params: { path: { report_id: report.id } },
        }),
      );
      setSnack(
        `Queued ${report.status === "draft" ? "generation" : "regeneration"} of ${addressOf(report.address) ?? `report #${report.id}`}.`,
      );
    } catch (e) {
      setSnack(e instanceof ApiError ? e.message : errorMessage(e));
    } finally {
      setReload((n) => n + 1);
    }
  }

  const noMatch = rows !== undefined && rows.length === 0 && meta?.total === 0 && !error;
  const noReports =
    fresh && !error && counts != null && counts.total === 0 && !filtered && meta?.total === 0;

  return (
    <>
      <div className="page-header">
        <h1>Reports</h1>
        <button type="button" className="btn" onClick={() => setAiDialog("stale")}>
          Regenerate stale AI summaries
        </button>
      </div>

      {aiJobId !== null && (
        <AISummaryBatchStatus key={aiJobId} jobId={aiJobId} onDismiss={() => showAiJob(null)} />
      )}

      {noReports ? (
        <section className="card">
          <div className="card-body empty">
            <h2>No reports yet</h2>
            <p className="muted">
              Create a project to start generating reports.{" "}
              <Link to="/projects">Go to projects</Link>
            </p>
          </div>
        </section>
      ) : (
        <>
          <section className="card" style={{ marginBottom: "var(--s5)" }} aria-label="Overview">
            <Scorecards
              counts={counts}
              state={state}
              projectName={
                state.project != null
                  ? (projectNames[state.project] ?? `project ${state.project}`)
                  : null
              }
              onSelect={(statuses: Status[]) => changeFilters({ statuses })}
            />
          </section>

          <section className="card" aria-label="Reports">
            <FilterBar
              state={state}
              counts={counts}
              hasFilters={filtered && !noMatch}
              onStatuses={(statuses) => changeFilters({ statuses })}
              onRisk={(risk) => changeFilters({ risk })}
              onScore={(scoreMin, scoreMax) => changeFilters({ scoreMin, scoreMax })}
              onArchived={(archived) => changeFilters({ archived })}
              onClear={() => update(clearedFilters(state))}
            />
            {!fresh && !error && (
              <div className="loadbar" role="progressbar" aria-label="Loading" />
            )}
            {error && (
              <div className="banner bad" role="alert" style={{ margin: "0 var(--s3) var(--s3)" }}>
                <span className="i i-error" aria-hidden="true"></span>
                <div className="body">
                  <b>Could not load reports.</b> {error}
                </div>
                <div className="acts">
                  <button
                    type="button"
                    className="btn text"
                    onClick={() => setReload((n) => n + 1)}
                  >
                    Try again
                  </button>
                </div>
              </div>
            )}
            {selection.size > 0 && (
              <SelectionBar
                selected={selection.size}
                matching={meta?.total ?? 0}
                selectingAll={selectingAll}
                busy={busy}
                onSelectAll={selectAllMatching}
                onRegenerate={regenerateSelected}
                onAISummaries={() => setAiDialog([...selection.ids])}
                onClear={selection.clear}
              />
            )}
            {!(error && rows === undefined) && (
              <ReportsTable
                rows={rows}
                counts={counts}
                sort={state.sort}
                perPage={state.perPage}
                selection={selection}
                onSort={onSort}
                onRowAction={regenerateRow}
              />
            )}
            {noMatch && (
              <div className="empty">
                <h2>No reports match</h2>
                <p className="muted">Try different filters.</p>
                <button type="button" className="btn" onClick={() => update(clearedFilters(state))}>
                  Clear filters
                </button>
              </div>
            )}
            {meta && (
              <Pager
                page={Math.min(state.page, Math.max(1, meta.total_pages))}
                perPage={state.perPage}
                total={meta.total}
                totalPages={meta.total_pages}
                onPage={(page) => update({ ...state, page })}
                onPerPage={(perPage) => update({ ...state, perPage, page: 1 })}
              />
            )}
          </section>
        </>
      )}

      {aiDialog && (
        <AISummaryBatchDialog
          reportIds={aiDialog === "stale" ? null : aiDialog}
          onClose={() => setAiDialog(null)}
          onStarted={(jobId) => {
            setAiDialog(null);
            showAiJob(jobId);
          }}
        />
      )}

      {snack && (
        <div className="snackbar toast" role="status">
          <span>{snack}</span>
          <button type="button" className="btn text sm" onClick={() => setSnack(null)}>
            Dismiss
          </button>
        </div>
      )}
    </>
  );
}
