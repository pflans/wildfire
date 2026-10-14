import { useEffect, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router";
import { ApiError, api, unwrap, type Schemas } from "../../../api/client";
import { ReportTabs } from "../ReportTabs";
import { addressOf, errorMessage, formatDateTime } from "../../../lib/format";
import { FILTERS, actorText, describe, type AuditEvent, type Category } from "./events";
import { CompareCard } from "./CompareCard";
import { parseCompare } from "./compare";
import { VersionsCard } from "./VersionsCard";

type Report = Schemas["ReportDetail"];
type Version = Schemas["ReportVersionSummary"];

type Load =
  | { kind: "loading" }
  | { kind: "not-found"; message: string }
  | { kind: "error"; message: string }
  | { kind: "ok"; report: Report; versions: Version[]; events: AuditEvent[]; total: number };

const PER_PAGE = 100;

function fetchEvents(id: number, page: number) {
  return api
    .GET("/api/v1/reports/{report_id}/audit-events", {
      params: { path: { report_id: id }, query: { page, per_page: PER_PAGE, sort: "-id" } },
    })
    .then(unwrap);
}

/** Every version of the report, newest first. */
async function fetchVersions(id: number) {
  const versions: Version[] = [];
  for (let page = 1; ; page++) {
    const { data, meta } = await api
      .GET("/api/v1/reports/{report_id}/versions", {
        params: { path: { report_id: id }, query: { page, per_page: 100, sort: "-version" } },
      })
      .then(unwrap);
    versions.push(...data);
    if (page >= meta.total_pages) return versions;
  }
}

/** Report history (wireframe 06): every audit event for the report, newest first. */
export function ReportHistoryPage() {
  const id = Number(useParams().id);
  const [load, setLoad] = useState<Load>({ kind: "loading" });
  const [attempt, setAttempt] = useState(0);
  const [filter, setFilter] = useState<Category | "all">("all");
  const [more, setMore] = useState<{ busy: boolean; error?: string }>({ busy: false });
  const [params, setParams] = useSearchParams();
  const compare = parseCompare(params.get("compare"));
  // A single ticked version waits here for the second; two go to `?compare=`.
  const [picked, setPicked] = useState<number[]>([]);
  const selected = compare ?? picked;

  function toggleVersion(version: number) {
    const next = selected.includes(version)
      ? selected.filter((v) => v !== version)
      : [...selected.slice(-1), version];
    setPicked(next.length < 2 ? next : []);
    setParams(
      (prev) => {
        const out = new URLSearchParams(prev);
        if (next.length === 2) out.set("compare", `${Math.min(...next)}..${Math.max(...next)}`);
        else out.delete("compare");
        return out;
      },
      { replace: true },
    );
  }

  useEffect(() => {
    let cancelled = false;
    Promise.all([
      api.GET("/api/v1/reports/{report_id}", { params: { path: { report_id: id } } }).then(unwrap),
      fetchEvents(id, 1),
      fetchVersions(id),
    ]).then(
      ([report, page, versions]) =>
        !cancelled &&
        setLoad({ kind: "ok", report, versions, events: page.data, total: page.meta.total }),
      (error: unknown) => {
        if (cancelled) return;
        if (error instanceof ApiError && error.status === 404) {
          setLoad({ kind: "not-found", message: error.message });
        } else {
          setLoad({ kind: "error", message: errorMessage(error) });
        }
      },
    );
    return () => {
      cancelled = true;
    };
  }, [id, attempt]);

  async function loadMore() {
    if (load.kind !== "ok") return;
    setMore({ busy: true });
    try {
      // Pages are by id, newest first; skip events that arrived since the first page shifted it.
      const page = await fetchEvents(id, Math.floor(load.events.length / PER_PAGE) + 1);
      const seen = new Set(load.events.map((e) => e.id));
      setLoad({
        ...load,
        events: [...load.events, ...page.data.filter((e) => !seen.has(e.id))],
        total: page.meta.total,
      });
      setMore({ busy: false });
    } catch (error) {
      setMore({ busy: false, error: errorMessage(error) });
    }
  }

  if (load.kind === "loading") {
    return (
      <div aria-busy="true" aria-label="Loading history">
        <div className="page-header">
          <div className="ph-line" style={{ width: 320, height: 20 }}></div>
        </div>
        <section className="card">
          <div className="card-body stack editor-loading">
            <div className="ph-line"></div>
            <div className="ph-line" style={{ width: "70%" }}></div>
          </div>
        </section>
      </div>
    );
  }
  if (load.kind === "not-found") {
    return (
      <>
        <div className="page-header">
          <h1>Report not found</h1>
        </div>
        <p className="muted">{load.message}</p>
        <p>
          <Link to="/reports">Go to reports</Link>
        </p>
      </>
    );
  }
  if (load.kind === "error") {
    return (
      <div className="banner bad" role="alert">
        <span className="i i-error" aria-hidden="true"></span>
        <div className="body">
          <b>The report history could not be loaded.</b> {load.message}
        </div>
        <div className="acts">
          <button type="button" className="btn text" onClick={() => setAttempt((n) => n + 1)}>
            Try again
          </button>
        </div>
      </div>
    );
  }

  const { report, versions, events, total } = load;
  const title = addressOf(report.address) ?? `Report ${report.id}`;
  const labels = Object.fromEntries(Object.entries(report.fields).map(([n, f]) => [n, f.label]));
  const shown = events
    .map((event) => ({ event, line: describe(event, labels) }))
    .filter(({ line }) => filter === "all" || line.category === filter);

  return (
    <>
      <nav className="crumbs" aria-label="Breadcrumb">
        <Link to="/reports">Reports</Link>
        <span className="i xs i-right" aria-hidden="true"></span>
        <Link to={`/reports/${id}`}>{title}</Link>
      </nav>
      <div className="page-header">
        <h1>{title}</h1>
      </div>
      <ReportTabs id={id} edits={report.override_count} />

      <div className="history">
        <section className="card" aria-labelledby="activity-title">
          <div className="card-head">
            <h2 id="activity-title">Activity</h2>
            <span className="spacer"></span>
            <select
              className="input history-filter"
              aria-label="Show"
              value={filter}
              onChange={(event) => setFilter(event.target.value as Category | "all")}
            >
              {FILTERS.map((f) => (
                <option key={f.value} value={f.value}>
                  {f.label}
                </option>
              ))}
            </select>
          </div>
          <div className="card-body">
            {shown.length === 0 ? (
              <p className="muted">No events to show.</p>
            ) : (
              <ul className="timeline">
                {shown.map(({ event, line }) => (
                  <li key={event.id}>
                    <span className={`ev ${line.tone}`.trim()}>
                      <span className={`i ${line.icon}`} aria-hidden="true"></span>
                    </span>
                    <div>
                      <div className="what">{line.what}</div>
                      <div className="when">
                        {[formatDateTime(event.occurred_at), actorText(event), ...line.extra].join(
                          " · ",
                        )}
                      </div>
                    </div>
                  </li>
                ))}
              </ul>
            )}
            {events.length < total && (
              <div className="history-more">
                {more.error && (
                  <span className="small" role="alert">
                    {more.error}
                  </span>
                )}
                <button type="button" className="btn text" disabled={more.busy} onClick={loadMore}>
                  Show older events
                </button>
              </div>
            )}
          </div>
        </section>
        <div className="stack">
          <VersionsCard
            id={id}
            current={report.current_version}
            versions={versions}
            selected={selected}
            onToggle={toggleVersion}
          />
          {compare && (
            <CompareCard key={compare.join("..")} id={id} from={compare[0]} to={compare[1]} />
          )}
        </div>
      </div>
    </>
  );
}
