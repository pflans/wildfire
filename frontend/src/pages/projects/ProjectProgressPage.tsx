import { useEffect, useState } from "react";
import { Link, useParams } from "react-router";
import { api, unwrap, type Schemas } from "../../api/client";
import { addressOf, errorMessage, formatDateTime, textOrDash } from "../../lib/format";
import { ProjectBar } from "./ProjectBar";
import { ProjectSettings } from "./ProjectSettings";

type Project = Schemas["Project"];
type Progress = Schemas["ProjectProgress"];
type JobRef = Schemas["ProjectJobRef"];

const POLL_MS = 3000;

const CARDS = [
  { status: "ready", label: "Ready", icon: "i-check", color: "var(--ok)" },
  { status: "failed", label: "Failed", icon: "i-error", color: "var(--bad)" },
  { status: "generating", label: "Generating", icon: "i-sync", color: "var(--info)" },
  { status: "queued", label: "Queued", icon: "i-schedule", color: "var(--ink-soft)" },
  { status: "draft", label: "Draft", icon: "i-report", color: "var(--ink-soft)" },
];

function jobRef(progress: Progress | undefined, type: string): JobRef | null {
  const job = progress?.project_jobs[type];
  return job && "id" in job ? (job as JobRef) : null;
}

const isActive = (job: JobRef | null) => job?.status === "queued" || job?.status === "running";

/** One project: counts by status, failures with retry, the summary sheet and the project zip. */
export function ProjectProgressPage() {
  const id = Number(useParams().id);
  const [data, setData] = useState<{ project: Project; progress: Progress } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [tick, setTick] = useState(0);
  const [busy, setBusy] = useState(false);
  const [snack, setSnack] = useState<string | null>(null);
  const [generateDialog, setGenerateDialog] = useState<{ draftsOnly: boolean } | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    const path = { project_id: id };
    Promise.all([
      api.GET("/api/v1/projects/{project_id}", { params: { path }, signal }).then(unwrap),
      api.GET("/api/v1/projects/{project_id}/progress", { params: { path }, signal }).then(unwrap),
    ]).then(
      ([project, progress]) => {
        setData({ project, progress });
        setError(null);
      },
      (e: unknown) => {
        if (!signal.aborted) setError(errorMessage(e));
      },
    );
    return () => controller.abort();
  }, [id, tick]);

  const progress = data?.progress;
  const summaryJob = jobRef(progress, "project_summary");
  const syncJob = jobRef(progress, "sync_project_source");
  const running = !!progress && (!progress.done || isActive(summaryJob) || isActive(syncJob));

  // Poll while reports or project jobs are running; not while the tab is hidden.
  useEffect(() => {
    if (!running) return;
    const timer = setInterval(() => {
      if (!document.hidden) setTick((t) => t + 1);
    }, POLL_MS);
    return () => clearInterval(timer);
  }, [running]);

  useEffect(() => {
    if (!snack) return;
    const timer = setTimeout(() => setSnack(null), 8000);
    return () => clearTimeout(timer);
  }, [snack]);

  async function act(request: () => Promise<string>) {
    setBusy(true);
    try {
      setSnack(await request());
    } catch (e) {
      setSnack(errorMessage(e));
    } finally {
      setBusy(false);
      setTick((t) => t + 1);
    }
  }

  const path = { project_id: id };
  const retryAll = () =>
    act(async () => {
      const r = unwrap(
        await api.POST("/api/v1/projects/{project_id}/retry-failed", { params: { path } }),
      );
      return `Queued ${r.enqueued.length} of ${r.enqueued.length + r.skipped.length} failed reports.`;
    });
  const retryOne = (reportId: number) =>
    act(async () => {
      unwrap(
        await api.POST("/api/v1/reports/{report_id}/regenerate", {
          params: { path: { report_id: reportId } },
        }),
      );
      return `Queued report #${reportId} again.`;
    });
  const generateAll = (draftsOnly: boolean) =>
    act(async () => {
      const r = unwrap(
        await api.POST("/api/v1/projects/{project_id}/regenerate", {
          params: { path },
          body: draftsOnly ? { statuses: ["draft"], resync: false } : { resync: false },
        }),
      );
      return `Queued ${r.enqueued.length} of ${r.enqueued.length + r.skipped.length} reports.`;
    });
  const syncSource = () =>
    act(async () => {
      unwrap(await api.POST("/api/v1/projects/{project_id}/sync", { params: { path } }));
      return "Syncing from ArcGIS. Generate the reports again once it finishes to use the new data.";
    });
  const makeSummary = () =>
    act(async () => {
      unwrap(await api.POST("/api/v1/projects/{project_id}/summary", { params: { path } }));
      return "Generating the summary sheet.";
    });

  if (!data) {
    return (
      <>
        <div className="crumbs">
          <Link to="/projects">Projects</Link>
        </div>
        {error ? (
          <div className="banner bad" role="alert">
            <span className="i i-error" aria-hidden="true"></span>
            <div className="body">
              <b>Could not load project {id}.</b> {error}
            </div>
            <div className="acts">
              <button type="button" className="btn text" onClick={() => setTick((t) => t + 1)}>
                Try again
              </button>
            </div>
          </div>
        ) : (
          <div className="loadbar" role="progressbar" aria-label="Loading" />
        )}
      </>
    );
  }

  const { project } = data;
  const { counts, total, failures } = data.progress;
  const finished = (counts.ready ?? 0) + (counts.failed ?? 0);
  const eagleCove = project.profile === "eagle_cove";
  const drafts = counts.draft ?? 0;
  const reportJobs = data.progress.active_jobs > 0;

  return (
    <>
      <div className="crumbs">
        <Link to="/projects">Projects</Link>
        <span className="i xs i-right" aria-hidden="true"></span>
        <span>{project.name}</span>
      </div>
      <div className="page-header">
        <div>
          <div className="row">
            <h1>{project.name}</h1>
            {running && <span className="badge generating">Running</span>}
          </div>
          {eagleCove && (
            <div
              className="row small muted"
              style={{ marginTop: "var(--s2)" }}
              role="group"
              aria-label="Source layer"
            >
              <button
                type="button"
                className="btn sm"
                disabled={busy || isActive(syncJob) || isActive(summaryJob) || reportJobs}
                title={reportJobs ? "Wait for the report jobs to finish" : undefined}
                onClick={syncSource}
              >
                <span className="i i-sync sm" aria-hidden="true"></span>Sync from ArcGIS
              </button>
              <span>
                {isActive(syncJob)
                  ? "Syncing…"
                  : syncJob?.status === "failed"
                    ? `Last sync failed: ${syncJob.error ?? "unknown error"}`
                    : syncJob?.finished_at
                      ? `Synced ${formatDateTime(syncJob.finished_at)}`
                      : "Not synced yet"}
              </span>
            </div>
          )}
        </div>
        <span className="spacer"></span>
        <Link className="btn" to={`/reports?project=${project.id}`}>
          View reports
        </Link>
        <button
          type="button"
          className="btn"
          disabled={busy || project.report_count === 0 || isActive(syncJob)}
          title={isActive(syncJob) ? "Wait for the source sync to finish" : undefined}
          onClick={() => setGenerateDialog({ draftsOnly: drafts > 0 })}
        >
          <span className="i i-sync sm" aria-hidden="true"></span>Generate all reports
        </button>
        <a className="btn primary" href={`/api/v1/projects/${project.id}/export`} download>
          Download project zip
        </a>
      </div>

      {error && (
        <div className="banner bad" role="alert" style={{ marginBottom: "var(--s4)" }}>
          <span className="i i-error" aria-hidden="true"></span>
          <div className="body">
            <b>Could not refresh.</b> {error}
          </div>
        </div>
      )}

      <section className="card" style={{ marginBottom: "var(--s5)" }} aria-label="Progress">
        <div className="scorecards static">
          {CARDS.map((c) => (
            <div key={c.status} className="scorecard">
              <span className="k">
                <span
                  className={`i ${c.icon}`}
                  style={{ color: c.color }}
                  aria-hidden="true"
                ></span>
                {c.label}
              </span>
              <span className="n">{(counts[c.status] ?? 0).toLocaleString("en-US")}</span>
            </div>
          ))}
        </div>
        <div style={{ padding: "var(--s4) var(--s5) var(--s5)" }}>
          <ProjectBar counts={counts} total={total} large />
          <div className="row small muted" style={{ marginTop: "var(--s3)" }}>
            <span>
              {finished} of {total} reports finished
              {data.progress.active_jobs > 0 && ` · ${data.progress.active_jobs} jobs active`}
            </span>
            <span className="spacer"></span>
            Created {formatDateTime(project.created_at)}
          </div>
        </div>
      </section>

      <ProjectSettings
        // A new key resets the form when the saved settings change.
        key={`${project.template}|${project.prepared_for ?? ""}`}
        project={project}
        onSaved={(saved) => {
          setData({ ...data, project: saved });
          setSnack("Saved the report settings.");
        }}
      />

      {eagleCove && (
        <section className="card" style={{ marginBottom: "var(--s5)" }} aria-label="Summary sheet">
          <div className="toolbar">
            <h2>Summary sheet</h2>
            <span className="small muted">
              {isActive(summaryJob)
                ? "Generating…"
                : summaryJob?.status === "failed"
                  ? `Last attempt failed: ${summaryJob.error ?? "unknown error"}`
                  : project.summary_url
                    ? `Generated ${formatDateTime(summaryJob?.finished_at)}`
                    : "Not generated yet"}
            </span>
            <span className="spacer"></span>
            {project.summary_url && (
              <>
                <a
                  className="btn text sm"
                  href={project.summary_url}
                  target="_blank"
                  rel="noreferrer"
                >
                  Open
                </a>
                <a
                  className="btn text sm"
                  href={`/api/v1/projects/${project.id}/summary?format=pdf&disposition=inline`}
                  target="_blank"
                  rel="noreferrer"
                >
                  View PDF
                </a>
                <a
                  className="btn text sm"
                  href={`/api/v1/projects/${project.id}/summary?format=pdf`}
                  download
                >
                  Download PDF
                </a>
              </>
            )}
            <button
              type="button"
              className="btn sm"
              disabled={busy || isActive(summaryJob) || isActive(syncJob)}
              onClick={makeSummary}
            >
              {project.summary_url ? "Regenerate summary sheet" : "Generate summary sheet"}
            </button>
          </div>
        </section>
      )}

      {failures.length > 0 && (
        <section className="card" style={{ marginBottom: "var(--s5)" }} aria-label="Failures">
          <div className="toolbar">
            <span className="chip on">
              <span className="i i-error" aria-hidden="true"></span>Failed
            </span>
            <span className="small muted">
              The rest of the project keeps running. Retry now or after it finishes.
            </span>
            <span className="spacer"></span>
            <button type="button" className="btn sm" disabled={busy} onClick={retryAll}>
              Retry {failures.length} failed
            </button>
          </div>
          <table className="tbl">
            <thead>
              <tr>
                <th>Address</th>
                <th>BuildingID</th>
                <th>Job</th>
                <th>Error</th>
                <th>Finished</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {failures.map((f) => (
                <tr key={f.report_id}>
                  <td>
                    <Link className="addr" to={`/reports/${f.report_id}`}>
                      {addressOf(f.address) ?? `Report #${f.report_id}`}
                    </Link>
                  </td>
                  <td className="mono">{textOrDash(f.building_id)}</td>
                  <td className="mono">{f.job_id != null ? `#${f.job_id}` : "–"}</td>
                  <td>
                    <span className="err">{f.error ?? "No error recorded"}</span>
                  </td>
                  <td>{formatDateTime(f.finished_at)}</td>
                  <td className="actions">
                    <button
                      type="button"
                      className="btn text sm"
                      disabled={busy}
                      onClick={() => retryOne(f.report_id)}
                    >
                      Retry
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      )}

      {generateDialog && (
        <div className="scrim" onClick={() => setGenerateDialog(null)}>
          <div
            className="modal"
            role="dialog"
            aria-modal="true"
            aria-labelledby="generate-title"
            onClick={(event) => event.stopPropagation()}
            onKeyDown={(event) => event.key === "Escape" && setGenerateDialog(null)}
          >
            <h2 id="generate-title">
              Generate{" "}
              {(generateDialog.draftsOnly ? drafts : project.report_count).toLocaleString("en-US")}{" "}
              {(generateDialog.draftsOnly ? drafts : project.report_count) === 1
                ? "report"
                : "reports"}
              ?
            </h2>
            <div className="card-body stack">
              <div>
                <label className="check">
                  <input
                    type="checkbox"
                    checked={generateDialog.draftsOnly}
                    disabled={drafts === 0}
                    onChange={(event) => setGenerateDialog({ draftsOnly: event.target.checked })}
                  />
                  Only draft reports
                </label>
                <p className="field-help">
                  {drafts === 0
                    ? "No drafts left. Every report in the project will be generated again."
                    : "Skips reports that were already generated. Clear to regenerate them too."}
                </p>
              </div>
              <p className="field-help">
                Reports that already have a job running are skipped. Saved edits are kept.
              </p>
            </div>
            <div className="modal-foot">
              <button
                type="button"
                className="btn text"
                autoFocus
                onClick={() => setGenerateDialog(null)}
              >
                Cancel
              </button>
              <button
                type="button"
                className="btn primary"
                disabled={busy}
                onClick={() => {
                  const { draftsOnly } = generateDialog;
                  setGenerateDialog(null);
                  generateAll(draftsOnly);
                }}
              >
                Generate
              </button>
            </div>
          </div>
        </div>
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
