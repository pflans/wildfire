import { useEffect, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router";
import { ApiError, api, unwrap, type Schemas } from "../../api/client";
import { Menu } from "./Menu";
import { ReportTabs } from "./ReportTabs";
import { addressOf, errorMessage, formatDateTime, isStale, statusLabel } from "../../lib/format";
import { exportUrl, previewUrl, viewPdfUrl } from "./urls";

type Report = Schemas["ReportDetail"];
type Version = Schemas["ReportVersionSummary"];
type Job = Schemas["Job"];

type Load =
  | { kind: "loading" }
  | { kind: "not-found"; message: string }
  | { kind: "error"; message: string }
  | { kind: "ok"; report: Report; versions: Version[] };

const POLL_MS = 1500;
const ACTIVE_JOB = ["queued", "running"];

async function fetchReport(id: number) {
  const params = { path: { report_id: id } };
  const [report, versions] = await Promise.all([
    api.GET("/api/v1/reports/{report_id}", { params }).then(unwrap),
    api
      .GET("/api/v1/reports/{report_id}/versions", {
        params: { ...params, query: { per_page: 100, sort: "-version" } },
      })
      .then(unwrap),
  ]);
  return { report, versions: versions.data };
}

/** Report detail (wireframe 02): the report as delivered, its metadata, actions, and versions. */
export function ReportDetailPage() {
  const id = Number(useParams().id);
  const [params, setParams] = useSearchParams();
  const [load, setLoad] = useState<Load>({ kind: "loading" });
  const [attempt, setAttempt] = useState(0);
  const [job, setJob] = useState<Job | null>(null);
  const [notice, setNotice] = useState<{ kind: "bad" | "info"; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [confirmArchive, setConfirmArchive] = useState(false);
  const [regenDialog, setRegenDialog] = useState<{ resync: boolean } | null>(null);

  useEffect(() => {
    let cancelled = false;
    fetchReport(id).then(
      (data) => !cancelled && setLoad({ kind: "ok", ...data }),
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

  // Poll the regeneration this page started until it ends (architecture D4).
  const jobId = job && ACTIVE_JOB.includes(job.status) ? job.id : null;
  useEffect(() => {
    if (jobId === null) return;
    let cancelled = false;
    const timer = setInterval(async () => {
      let next: Job;
      try {
        next = unwrap(
          await api.GET("/api/v1/jobs/{job_id}", { params: { path: { job_id: jobId } } }),
        );
      } catch {
        return; // A blip; the next tick tries again.
      }
      if (cancelled) return;
      if (ACTIVE_JOB.includes(next.status)) {
        setJob(next);
        return;
      }
      setJob(null);
      if (next.status === "succeeded") {
        const version = next.result && "version" in next.result ? next.result.version : null;
        setNotice({
          kind: "info",
          text: version ? `Version ${version} generated.` : "Report generated.",
        });
        // Show the new current version.
        setParams(
          (prev) => {
            const params = new URLSearchParams(prev);
            params.delete("version");
            return params;
          },
          { replace: true },
        );
      } else {
        setNotice({
          kind: "bad",
          text: `Regeneration failed. ${next.error ?? ""} The previous version is unchanged.`,
        });
      }
      setAttempt((n) => n + 1);
    }, POLL_MS);
    return () => {
      cancelled = true;
      clearInterval(timer);
    };
  }, [jobId, setParams]);

  function reload() {
    setAttempt((n) => n + 1);
  }

  function showVersion(version: number | null) {
    setParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        if (version === null) next.delete("version");
        else next.set("version", String(version));
        return next;
      },
      { replace: true },
    );
  }

  async function act(run: () => Promise<unknown>) {
    setBusy(true);
    setNotice(null);
    try {
      await run();
    } catch (error) {
      setNotice({ kind: "bad", text: errorMessage(error) });
    } finally {
      setBusy(false);
    }
  }

  const path = { params: { path: { report_id: id } } };
  const regenerate = (resync = false) =>
    act(async () => {
      const started = unwrap(
        await api.POST("/api/v1/reports/{report_id}/regenerate", {
          ...path,
          body: { resync },
        }),
      );
      setJob(started);
    });
  const archive = () =>
    act(async () => {
      setConfirmArchive(false);
      unwrap(await api.DELETE("/api/v1/reports/{report_id}", path));
      reload();
    });
  const restore = () =>
    act(async () => {
      unwrap(await api.POST("/api/v1/reports/{report_id}/restore", path));
      reload();
    });

  if (load.kind === "loading") return <LoadingDetail />;
  if (load.kind === "not-found") {
    return (
      <>
        <Crumbs />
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
      <>
        <Crumbs />
        <div className="banner bad" role="alert">
          <span className="i i-error" aria-hidden="true"></span>
          <div className="body">
            <b>The report could not be loaded.</b> {load.message}
          </div>
          <div className="acts">
            <button type="button" className="btn text" onClick={reload}>
              Try again
            </button>
          </div>
        </div>
      </>
    );
  }

  const { report, versions } = load;
  const title = addressOf(report.address) ?? `Report ${report.id}`;
  const archived = report.status === "archived";
  const requested = params.get("version");
  const shownNumber = requested !== null ? Number(requested) : (report.current_version ?? null);
  const shown = versions.find((v) => v.version === shownNumber) ?? null;
  const canResync = report.profile === "default" && report.objectid >= 0;
  const working = job !== null || report.status === "queued" || report.status === "generating";

  return (
    <>
      <Crumbs current={title} />
      <div className="page-header">
        <h1>{title}</h1>
        <StatusBadge report={report} />
        {report.override_count > 0 && (
          <span className="tag override">
            {report.override_count} {report.override_count === 1 ? "edit" : "edits"}
          </span>
        )}
        <span className="spacer"></span>
        {archived ? (
          <button type="button" className="btn primary" disabled={busy} onClick={restore}>
            Restore
          </button>
        ) : (
          <>
            <Link className="btn" to={`/reports/${report.id}/edit`}>
              <span className="i i-edit sm" aria-hidden="true"></span>Edit
            </Link>
            {shown?.storage_path && (
              <Menu
                label="Export"
                icon="i-download"
                items={[
                  { label: "View PDF", href: viewPdfUrl(report.id, shown.version), newTab: true },
                  { label: "Download PDF", href: exportUrl(report.id, shown.version, "pdf") },
                  { label: "HTML zip", href: exportUrl(report.id, shown.version, "html") },
                ]}
              />
            )}
            <button
              type="button"
              className="btn primary"
              disabled={busy || working}
              onClick={() =>
                setRegenDialog({ resync: report.source_synced_at == null && canResync })
              }
            >
              Regenerate
            </button>
            <Menu
              label="More actions"
              iconOnly
              icon="i-more"
              items={[{ label: "Archive…", onSelect: () => setConfirmArchive(true) }]}
            />
          </>
        )}
      </div>
      <ReportTabs id={report.id} edits={report.override_count} />

      <div className="stack detail-banners">
        {job && <JobBanner job={job} />}
        {!job && working && (
          <div className="banner info" role="status">
            <span className="i i-sync" aria-hidden="true"></span>
            <div className="body">
              <b>Regeneration in progress.</b> The preview shows the last ready version until it
              finishes.
            </div>
            <div className="acts">
              <button type="button" className="btn text sm" onClick={reload}>
                Refresh
              </button>
            </div>
          </div>
        )}
        {report.status === "failed" && !job && (
          <div className="banner bad">
            <span className="i i-error" aria-hidden="true"></span>
            <div className="body">
              <b>The last generation failed.</b> The preview shows the last good version.
            </div>
            <div className="acts">
              <button
                type="button"
                className="btn text sm"
                disabled={busy}
                onClick={() => regenerate()}
              >
                Retry
              </button>
            </div>
          </div>
        )}
        {isStale(report) && !working && (
          <div className="banner warn">
            <span className="i i-warning" aria-hidden="true"></span>
            <div className="body">
              <b>Source data changed.</b> The ArcGIS record was updated on{" "}
              {formatDateTime(report.source_synced_at)}, after the current version was generated.
              Regenerate to include the new data.
              {report.override_count > 0 &&
                ` Your ${report.override_count === 1 ? "edit is" : `${report.override_count} edits are`} kept.`}
            </div>
            <div className="acts">
              <button
                type="button"
                className="btn text sm"
                disabled={busy}
                onClick={() => setRegenDialog({ resync: false })}
              >
                Regenerate
              </button>
            </div>
          </div>
        )}
        {archived && (
          <div className="banner quiet">
            <span className="i i-archive" aria-hidden="true"></span>
            <div className="body">
              <b>This report is archived.</b> It is read-only and hidden from the reports list.
              Restore it to edit or regenerate it.
            </div>
          </div>
        )}
        {notice && (
          <div
            className={`banner ${notice.kind}`}
            role={notice.kind === "bad" ? "alert" : "status"}
          >
            <span
              className={`i ${notice.kind === "bad" ? "i-error" : "i-check"}`}
              aria-hidden="true"
            ></span>
            <div className="body">{notice.text}</div>
            <div className="acts">
              <button type="button" className="btn text sm" onClick={() => setNotice(null)}>
                Dismiss
              </button>
            </div>
          </div>
        )}
      </div>

      <div className="detail">
        <section className="card" aria-label="Preview">
          <div className="card-head">
            {versions.length > 0 && (
              <select
                className="input version-select"
                aria-label="Version"
                value={shown?.version ?? ""}
                onChange={(event) => {
                  const n = Number(event.target.value);
                  showVersion(n === report.current_version ? null : n);
                }}
              >
                {!shown && <option value="">Version {requested}</option>}
                {versions.map((v) => (
                  <option key={v.version} value={v.version}>
                    Version {v.version}
                    {v.version === report.current_version && " (current)"} ·{" "}
                    {formatDateTime(v.generated_at ?? v.created_at)}
                  </option>
                ))}
              </select>
            )}
            <span className="spacer"></span>
            {shown?.storage_path && (
              <a
                className="btn text sm"
                href={previewUrl(report.id, shown.version)}
                target="_blank"
                rel="noreferrer"
              >
                <span className="i i-open sm" aria-hidden="true"></span>Open in new tab
              </a>
            )}
          </div>
          <div className="card-body">
            <Preview report={report} versions={versions} shown={shown} requested={requested} />
          </div>
        </section>

        <aside className="stack">
          <section className="card" aria-labelledby="details-title">
            <div className="card-head">
              <h2 id="details-title">Details</h2>
            </div>
            <div className="card-body">
              <dl className="meta">
                <dt>Status</dt>
                <dd>
                  <StatusBadge report={report} small />
                </dd>
                <dt>Version</dt>
                <dd>
                  {shown
                    ? `${shown.version} of ${report.version_count}${
                        shown.version === report.current_version ? " (current)" : ""
                      }`
                    : "None yet"}
                </dd>
                <dt>Generated</dt>
                <dd>
                  {shown ? formatDateTime(shown.generated_at ?? shown.created_at) : "—"}
                  {shown?.created_by && <> by {shown.created_by}</>}
                </dd>
                <dt>Source synced</dt>
                <dd>{formatDateTime(report.source_synced_at)}</dd>
                <dt>Batch</dt>
                <dd>
                  {report.batch_id != null ? (
                    <Link to={`/batches/${report.batch_id}`}>Batch {report.batch_id}</Link>
                  ) : (
                    "—"
                  )}
                </dd>
                <dt>Profile</dt>
                <dd>{report.profile}</dd>
                <dt>ParcelID</dt>
                <dd className="mono">{String(report.parcel_id ?? "—")}</dd>
                <dt>BuildingID</dt>
                <dd className="mono">{String(report.building_id ?? "—")}</dd>
              </dl>
            </div>
          </section>
        </aside>
      </div>

      {regenDialog && (
        <div className="scrim" onClick={() => setRegenDialog(null)}>
          <div
            className="modal"
            role="dialog"
            aria-modal="true"
            aria-labelledby="regenerate-title"
            onClick={(event) => event.stopPropagation()}
            onKeyDown={(event) => event.key === "Escape" && setRegenDialog(null)}
          >
            <h2 id="regenerate-title">Regenerate this report?</h2>
            <div className="card-body stack">
              {canResync ? (
                <div>
                  <label className="check">
                    <input
                      type="checkbox"
                      checked={regenDialog.resync}
                      onChange={(event) => setRegenDialog({ resync: event.target.checked })}
                    />
                    Sync source data from ArcGIS first
                  </label>
                  <p className="field-help">
                    Fetches the latest attributes for this property before generating.
                  </p>
                </div>
              ) : (
                <p className="field-help">
                  Re-sync is not available for this report&apos;s profile.
                </p>
              )}
              {report.override_count > 0 && (
                <p>
                  <span className="tag override">
                    {report.override_count} {report.override_count === 1 ? "edit" : "edits"}
                  </span>{" "}
                  {report.override_count === 1 ? "is" : "are"} kept and applied on top of the new
                  data.
                </p>
              )}
            </div>
            <div className="modal-foot">
              <button
                type="button"
                className="btn text"
                autoFocus
                onClick={() => setRegenDialog(null)}
              >
                Cancel
              </button>
              <button
                type="button"
                className="btn primary"
                disabled={busy}
                onClick={() => {
                  const resync = canResync && regenDialog.resync;
                  setRegenDialog(null);
                  regenerate(resync);
                }}
              >
                Regenerate
              </button>
            </div>
          </div>
        </div>
      )}

      {confirmArchive && (
        <div className="scrim" onClick={() => setConfirmArchive(false)}>
          <div
            className="modal"
            role="dialog"
            aria-modal="true"
            aria-labelledby="archive-title"
            onClick={(event) => event.stopPropagation()}
            onKeyDown={(event) => event.key === "Escape" && setConfirmArchive(false)}
          >
            <h2 id="archive-title">Archive this report?</h2>
            <div className="card-body">
              <p>
                {title} is hidden from the reports list and becomes read-only. Its versions and
                history are kept, and you can restore it at any time.
              </p>
            </div>
            <div className="modal-foot">
              <button
                type="button"
                className="btn text"
                autoFocus
                onClick={() => setConfirmArchive(false)}
              >
                Cancel
              </button>
              <button type="button" className="btn primary" disabled={busy} onClick={archive}>
                Archive
              </button>
            </div>
          </div>
        </div>
      )}
    </>
  );
}

function Crumbs({ current }: { current?: string }) {
  return (
    <nav className="crumbs" aria-label="Breadcrumb">
      <Link to="/reports">Reports</Link>
      {current && (
        <>
          <span className="i xs i-right" aria-hidden="true"></span>
          <span>{current}</span>
        </>
      )}
    </nav>
  );
}

function JobBanner({ job }: { job: Job }) {
  const progress = job.progress && "stage" in job.progress ? job.progress : null;
  const step = progress
    ? `: ${progress.stage}, step ${progress.completed} of ${progress.total}`
    : "";
  const retry = job.attempts > 1 ? ` (attempt ${job.attempts} of ${job.max_attempts})` : "";
  return (
    <div className="banner info" role="status">
      <span className="i i-sync" aria-hidden="true"></span>
      <div className="body">
        <b>{job.status === "queued" ? "Queued" : "Generating"}</b>
        {step}
        {retry}. The preview shows the last ready version until the new one is done.
        {progress && progress.total > 0 && (
          <div className="progress job-progress">
            <span
              className="run"
              style={{ width: `${(100 * progress.completed) / progress.total}%` }}
            />
          </div>
        )}
      </div>
    </div>
  );
}

function Preview({
  report,
  versions,
  shown,
  requested,
}: {
  report: Report;
  versions: Version[];
  shown: Version | null;
  requested: string | null;
}) {
  if (versions.length === 0) {
    return (
      <div className="preview-desk preview-empty">
        <p>
          <b>No version yet.</b> Regenerate the report to create the first one.
        </p>
      </div>
    );
  }
  if (!shown) {
    return (
      <div className="banner bad" role="alert">
        <span className="i i-error" aria-hidden="true"></span>
        <div className="body">
          <b>Version {requested} does not exist.</b> This report has versions 1 to{" "}
          {report.version_count}.
        </div>
      </div>
    );
  }
  if (!shown.storage_path) {
    return (
      <div className="preview-desk preview-empty">
        <p>
          <b>Version {shown.version} has no stored files.</b> It was generated by the legacy page,
          so it cannot be previewed or exported. Regenerate the report to create a version that can.
        </p>
      </div>
    );
  }
  return (
    <div className="preview-desk">
      <iframe
        className="preview-frame"
        title={`Report preview, version ${shown.version}`}
        src={previewUrl(report.id, shown.version)}
      />
    </div>
  );
}

function LoadingDetail() {
  return (
    <div aria-busy="true" aria-label="Loading report">
      <div className="page-header">
        <div className="ph-line" style={{ width: 320, height: 20 }}></div>
      </div>
      <div className="detail">
        <section className="card">
          <div className="card-body detail-loading">
            <div className="preview-desk preview-empty"></div>
          </div>
        </section>
        <section className="card">
          <div className="card-body detail-loading stack">
            <div className="ph-line"></div>
            <div className="ph-line" style={{ width: "70%" }}></div>
            <div className="ph-line" style={{ width: "85%" }}></div>
          </div>
        </section>
      </div>
    </div>
  );
}

function StatusBadge({ report, small = false }: { report: Report; small?: boolean }) {
  const stale = isStale(report);
  return (
    <span className={`badge${small ? " sm" : ""} ${stale ? "stale" : report.status}`}>
      {stale ? "Stale" : statusLabel(report.status)}
    </span>
  );
}
