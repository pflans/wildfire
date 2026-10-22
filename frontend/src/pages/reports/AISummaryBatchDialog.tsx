import { useEffect, useState } from "react";
import { api, unwrap, type Schemas } from "../../api/client";
import { errorMessage } from "../../lib/format";

type Estimate = Schemas["SummaryEstimate"];
type Job = Schemas["Job"];
type RunReport = Schemas["RunReport"];

const POLL_MS = 2000;
const ACTIVE_JOB = ["queued", "running"];

interface Props {
  /** The selected reports (keep the array stable), or null for every stale summary. */
  reportIds: number[] | null;
  onClose: () => void;
}

const count = (n: number) => n.toLocaleString("en-US");
const plural = (n: number, noun: string) => `${count(n)} ${noun}${n === 1 ? "" : "s"}`;
const usd = (n: number) => `$${n.toFixed(n < 1 ? 3 : 2)}`;

function reasonsText(skipped: Schemas["SkippedReport"][]): string {
  const byReason = new Map<string, number>();
  for (const { reason } of skipped) byReason.set(reason, (byReason.get(reason) ?? 0) + 1);
  return [...byReason].map(([reason, n]) => `${reason.replaceAll("_", " ")}: ${n}`).join(", ");
}

/** Regenerate AI summaries of many reports through the Message Batches API (#175): a token
 * and cost warning the user confirms, then the job's progress and its end-of-run report. */
export function AISummaryBatchDialog({ reportIds, onClose }: Props) {
  const [force, setForce] = useState(false);
  const [estimate, setEstimate] = useState<Estimate | null>(null);
  const [confirmed, setConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [job, setJob] = useState<Job | null>(null);
  const selection = { report_ids: reportIds ?? undefined, all_stale: reportIds === null };

  // Estimate again whenever force changes (see changeForce).
  useEffect(() => {
    let cancelled = false;
    api
      .POST("/api/v1/ai/summary/estimate", {
        body: { report_ids: reportIds ?? undefined, all_stale: reportIds === null, force },
      })
      .then(unwrap)
      .then(
        (loaded) => !cancelled && setEstimate(loaded),
        (failure: unknown) => !cancelled && setError(errorMessage(failure)),
      );
    return () => {
      cancelled = true;
    };
  }, [reportIds, force]);

  // Poll the batch job until it ends.
  const jobId = job && ACTIVE_JOB.includes(job.status) ? job.id : null;
  useEffect(() => {
    if (jobId === null) return;
    const timer = setInterval(async () => {
      try {
        setJob(
          unwrap(await api.GET("/api/v1/jobs/{job_id}", { params: { path: { job_id: jobId } } })),
        );
      } catch {
        // A blip; the next tick tries again.
      }
    }, POLL_MS);
    return () => clearInterval(timer);
  }, [jobId]);

  // A new estimate needs a new confirmation.
  function changeForce(next: boolean) {
    setForce(next);
    setEstimate(null);
    setConfirmed(false);
    setError(null);
  }

  async function submit() {
    setBusy(true);
    setError(null);
    try {
      setJob(
        unwrap(
          await api.POST("/api/v1/ai/summary/batch", {
            body: { ...selection, force, confirmed: true },
          }),
        ),
      );
    } catch (failure) {
      setError(errorMessage(failure));
    } finally {
      setBusy(false);
    }
  }

  const current = estimate?.skipped.filter((s) => s.reason === "current").length ?? 0;
  const otherSkips = estimate?.skipped.filter((s) => s.reason !== "current") ?? [];
  const cost = estimate?.cost_usd && "low" in estimate.cost_usd ? estimate.cost_usd : null;
  const canSubmit = !!estimate && estimate.report_count > 0 && confirmed && !busy;
  const title = job
    ? ACTIVE_JOB.includes(job.status)
      ? "Regenerating AI summaries"
      : "AI summary batch finished"
    : reportIds
      ? `Regenerate AI summaries of ${plural(reportIds.length, "report")}?`
      : "Regenerate all stale AI summaries?";

  return (
    <div className="scrim" onClick={onClose}>
      <div
        className="modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby="ai-batch-title"
        onClick={(event) => event.stopPropagation()}
        onKeyDown={(event) => event.key === "Escape" && onClose()}
      >
        <h2 id="ai-batch-title">{title}</h2>
        <div className="card-body">
          {job ? (
            <JobView job={job} />
          ) : !estimate ? (
            !error && <div className="loadbar" role="progressbar" aria-label="Estimating" />
          ) : (
            <>
              <dl className="meta" aria-label="Estimate">
                <dt>Reports to send</dt>
                <dd>{count(estimate.report_count)}</dd>
                <dt>Skipped as current</dt>
                <dd>{count(current)}</dd>
                {otherSkips.length > 0 && (
                  <>
                    <dt>Skipped, other</dt>
                    <dd>{reasonsText(otherSkips)}</dd>
                  </>
                )}
                <dt>Input tokens</dt>
                <dd>{count(estimate.input_tokens)}</dd>
                <dt>Estimated cost</dt>
                <dd>{cost ? `${usd(cost.low)} – ${usd(cost.high)}` : "Unknown for this model"}</dd>
                <dt>Model</dt>
                <dd className="mono">{estimate.model}</dd>
              </dl>
              <div className="muted small">{estimate.note}</div>
              {reportIds && (
                <label className="check">
                  <input
                    type="checkbox"
                    checked={force}
                    onChange={(event) => changeForce(event.target.checked)}
                  />
                  Force (include current)
                </label>
              )}
              {estimate.report_count === 0 ? (
                <div className="muted">No report needs a new summary.</div>
              ) : (
                <label className="check">
                  <input
                    type="checkbox"
                    checked={confirmed}
                    onChange={(event) => setConfirmed(event.target.checked)}
                  />
                  I understand this sends {plural(estimate.report_count, "report")} to the AI and
                  uses paid tokens.
                </label>
              )}
            </>
          )}
          {error && (
            <div className="banner bad" role="alert">
              <span className="i i-error" aria-hidden="true"></span>
              <div className="body">{error}</div>
            </div>
          )}
        </div>
        <div className="modal-foot">
          {job ? (
            <button type="button" className="btn primary" onClick={onClose}>
              {ACTIVE_JOB.includes(job.status) ? "Close" : "Done"}
            </button>
          ) : (
            <>
              <button type="button" className="btn text" onClick={onClose}>
                Cancel
              </button>
              <button type="button" className="btn primary" disabled={!canSubmit} onClick={submit}>
                Submit
              </button>
            </>
          )}
        </div>
      </div>
    </div>
  );
}

function JobView({ job }: { job: Job }) {
  const progress = job.progress && "stage" in job.progress ? job.progress : null;
  const report =
    job.result && "run_report" in job.result ? (job.result.run_report as RunReport) : null;
  if (ACTIVE_JOB.includes(job.status)) {
    const step =
      progress?.stage === "batch"
        ? `The AI is writing the summaries: ${count(progress.completed)} of ${count(progress.total)} done.`
        : progress?.stage === "store"
          ? `Storing the summaries: ${count(progress.completed)} of ${count(progress.total)}.`
          : job.status === "queued"
            ? "Queued."
            : "Selecting the reports.";
    return (
      <div role="status">
        <div>{step}</div>
        <div className="progress job-progress">
          <span
            className="run"
            style={{
              width: progress?.total ? `${(100 * progress.completed) / progress.total}%` : "5%",
            }}
          />
        </div>
        <div className="muted small" style={{ marginTop: "var(--s3)" }}>
          Batches can take minutes to hours. You can close this; each summary shows in its report
          once it is stored.
        </div>
      </div>
    );
  }
  if (job.status !== "succeeded" || !report) {
    return (
      <div className="banner bad" role="alert">
        <span className="i i-error" aria-hidden="true"></span>
        <div className="body">
          <b>The batch {job.status === "cancelled" ? "was cancelled" : "failed"}.</b>{" "}
          {job.error ?? ""}
        </div>
      </div>
    );
  }
  return (
    <>
      <dl className="meta" aria-label="Run report">
        <dt>Processed</dt>
        <dd>{count(report.processed)}</dd>
        <dt>Skipped</dt>
        <dd>
          {count(report.skipped)}
          {report.skipped > 0 && ` (${reasonsText(report.skipped_reports)})`}
        </dd>
        <dt>Failed</dt>
        <dd>{count(report.failed)}</dd>
        <dt>Tokens</dt>
        <dd>
          {count(report.total_tokens)} ({count(report.input_tokens)} input,{" "}
          {count(report.cache_read_tokens)} cache read, {count(report.cache_write_tokens)} cache
          write, {count(report.output_tokens)} output)
        </dd>
        <dt>Cache hit rate</dt>
        <dd>
          {report.cache_hit_rate == null ? "–" : `${Math.round(report.cache_hit_rate * 100)}%`}
        </dd>
      </dl>
      {report.failures.length > 0 && (
        <ul className="small" aria-label="Failures">
          {report.failures.map((f) => (
            <li key={f.report_id}>
              <a href={`/reports/${f.report_id}`}>Report #{f.report_id}</a>: {f.error}
            </li>
          ))}
        </ul>
      )}
    </>
  );
}
