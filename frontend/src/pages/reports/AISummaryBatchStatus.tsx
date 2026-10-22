import { useEffect, useState } from "react";
import { api, unwrap, type Schemas } from "../../api/client";
import { errorMessage } from "../../lib/format";

type Job = Schemas["Job"];
type RunReport = Schemas["RunReport"];

const POLL_MS = 3000;
const ACTIVE = ["queued", "running"];

const STAGES: Record<string, string> = {
  select: "Choosing the reports",
  batch: "The AI is writing the summaries",
  store: "Checking and storing the summaries",
};

const count = (n: number) => n.toLocaleString("en-US");

function runReportOf(job: Job): RunReport | null {
  const result = job.result;
  return result && "run_report" in result ? (result.run_report ?? null) : null;
}

/** Progress of a batch AI summary job, then its end-of-run report (#175). */
export function AISummaryBatchStatus({
  jobId,
  onDismiss,
}: {
  jobId: number;
  onDismiss: () => void;
}) {
  const [job, setJob] = useState<Job | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [tick, setTick] = useState(0);
  const active = !job || ACTIVE.includes(job.status);

  useEffect(() => {
    const controller = new AbortController();
    api
      .GET("/api/v1/jobs/{job_id}", {
        params: { path: { job_id: jobId } },
        signal: controller.signal,
      })
      .then(unwrap)
      .then(
        (next) => {
          setJob(next);
          setError(null);
        },
        (e: unknown) => {
          if (!controller.signal.aborted) setError(errorMessage(e));
        },
      );
    return () => controller.abort();
  }, [jobId, tick]);

  // Poll while the job is queued or running; not while the tab is hidden.
  useEffect(() => {
    if (!active) return;
    const timer = setInterval(() => {
      if (!document.hidden) setTick((t) => t + 1);
    }, POLL_MS);
    return () => clearInterval(timer);
  }, [active]);

  const progress = job?.progress && "stage" in job.progress ? job.progress : null;
  const report = job && runReportOf(job);
  const pct = progress && progress.total > 0 ? (progress.completed / progress.total) * 100 : 0;

  return (
    <section
      className="card stack"
      style={{ padding: "var(--s4) var(--s5)", marginBottom: "var(--s5)" }}
      aria-label="AI summary batch"
    >
      <div className="row">
        <b>AI summaries</b>
        {job && (
          <span
            className={`badge ${active ? "generating" : job.status === "succeeded" ? "ready" : "failed"}`}
          >
            {job.status === "queued"
              ? "Queued"
              : job.status === "running"
                ? "Running"
                : job.status === "succeeded"
                  ? "Done"
                  : job.status === "cancelled"
                    ? "Cancelled"
                    : "Failed"}
          </span>
        )}
        <span className="spacer"></span>
        <span className="small muted">Job #{jobId}</span>
        {!active && (
          <button type="button" className="btn text sm" onClick={onDismiss}>
            Dismiss
          </button>
        )}
      </div>
      {error && <div className="small muted">Could not load the job: {error}</div>}
      {job && active && (
        <>
          <div className="progress lg" aria-hidden="true">
            <span
              className={job.status === "queued" ? "q" : "run"}
              style={{ width: `${pct}%` }}
            ></span>
          </div>
          <div className="small muted">
            {job.status === "queued"
              ? "Waiting for the worker"
              : `${STAGES[progress?.stage ?? ""] ?? "Working"}${progress?.total ? ` · ${count(progress.completed)} of ${count(progress.total)}` : ""}`}
            . You can leave this page; summaries show in each report as they are stored.
          </div>
        </>
      )}
      {job && !active && job.status !== "succeeded" && (
        <div className="small">{job.error ?? "The job ended without a result."}</div>
      )}
      {report && (
        <>
          <dl className="meta" aria-label="Run report">
            <dt>Processed</dt>
            <dd>{count(report.processed)}</dd>
            <dt>Skipped</dt>
            <dd>{count(report.skipped)}</dd>
            <dt>Failed</dt>
            <dd>{count(report.failed)}</dd>
            <dt>Tokens</dt>
            <dd>
              {count(report.total_tokens)} (
              {count(report.input_tokens + report.cache_read_tokens + report.cache_write_tokens)}{" "}
              in, {count(report.output_tokens)} out)
            </dd>
            <dt>Cache hit rate</dt>
            <dd>
              {report.cache_hit_rate == null ? "–" : `${Math.round(report.cache_hit_rate * 100)}%`}
            </dd>
          </dl>
          {report.failures.length > 0 && (
            <ul className="small">
              {report.failures.map((f) => (
                <li key={f.report_id}>
                  Report #{f.report_id}: {f.error}
                </li>
              ))}
            </ul>
          )}
        </>
      )}
    </section>
  );
}
