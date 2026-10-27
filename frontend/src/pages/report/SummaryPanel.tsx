import { useEffect, useState } from "react";
import { ApiError, api, unwrap, type Schemas } from "../../api/client";
import { errorMessage, formatDateTime } from "../../lib/format";
import { AIBadge } from "./AIBadge";

type Summary = Schemas["AISummary"];
type Result = Schemas["AISummaryResult"];
type Prompt = Schemas["AISummaryPrompt"];
type Job = Schemas["Job"];

const POLL_MS = 1500;
const ACTIVE_JOB = ["queued", "running"];
const PARTS = [
  { key: "strengths", title: "Strengths" },
  { key: "improvements", title: "Improvements" },
  { key: "conclusion", title: "Conclusion" },
] as const;

function resultOf(summary: Summary | null): Result | null {
  const result = summary?.result;
  return result && "strengths" in result ? (result as Result) : null;
}

function jobOf(summary: Summary | null): Job | null {
  const job = summary?.job;
  return job && "status" in job ? (job as Job) : null;
}

interface Props {
  reportId: number;
  /** Archived reports show the summary but cannot regenerate it. */
  disabled?: boolean;
  /** Change it to load the summary again, e.g. after a hand edit of a summary field. */
  reloadKey?: number;
  /** Called with each summary loaded, so the page can follow the fields' states. */
  onLoad?: (summary: Summary) => void;
}

/**
 * The AI summary (#173): strengths, improvements and conclusion with their AI indicator, a
 * stale banner, an explicit Regenerate, and the prompt that produced it. Nothing here calls the
 * AI unless the user clicks Generate or Regenerate.
 */
export function SummaryPanel({ reportId, disabled, reloadKey, onLoad }: Props) {
  const [summary, setSummary] = useState<Summary | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [job, setJob] = useState<Job | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [confirm, setConfirm] = useState(false);
  const [showPrompt, setShowPrompt] = useState(false);

  useEffect(() => {
    let cancelled = false;
    api
      .GET("/api/v1/reports/{report_id}/ai/summary", { params: { path: { report_id: reportId } } })
      .then(unwrap)
      .then(
        (loaded) => {
          if (cancelled) return;
          setSummary(loaded);
          setLoadError(null);
          const latest = jobOf(loaded);
          if (latest && ACTIVE_JOB.includes(latest.status)) setJob(latest);
          onLoad?.(loaded);
        },
        (failure: unknown) => !cancelled && setLoadError(errorMessage(failure)),
      );
    return () => {
      cancelled = true;
    };
    // onLoad is a callback prop; reloading on its identity would loop.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [reportId, attempt, reloadKey]);

  // Poll the summary job until it ends, then show the new summary.
  const jobId = job?.id ?? null;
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
      if (next.status !== "succeeded") {
        setError(`The summary could not be written. ${next.error ?? ""}`.trim());
      }
      setAttempt((n) => n + 1);
    }, POLL_MS);
    return () => {
      cancelled = true;
      clearInterval(timer);
    };
  }, [jobId]);

  async function regenerate() {
    setConfirm(false);
    setBusy(true);
    setError(null);
    try {
      const started = unwrap(
        await api.POST("/api/v1/reports/{report_id}/ai/summary", {
          params: { path: { report_id: reportId } },
          body: { force: true },
        }),
      );
      setJob(started);
    } catch (failure) {
      const running = failure instanceof ApiError && failure.details?.job_id;
      if (typeof running === "number") setJob({ id: running, status: "queued" } as Job);
      else setError(errorMessage(failure));
    } finally {
      setBusy(false);
    }
  }

  const result = resultOf(summary);
  const edited = result ? PARTS.some((p) => result[p.key].state === "ai-edited-by-human") : false;
  const canRun = summary?.enabled && !disabled && !busy && job === null;

  return (
    <section className="card summary-panel" aria-labelledby="ai-summary-title">
      <div className="card-head">
        <h2 id="ai-summary-title">AI summary</h2>
      </div>
      <div className="card-body stack">
        {loadError && (
          <div className="banner bad" role="alert">
            <span className="i i-error" aria-hidden="true"></span>
            <div className="body">The summary could not be loaded. {loadError}</div>
            <div className="acts">
              <button
                type="button"
                className="btn text sm"
                onClick={() => setAttempt((n) => n + 1)}
              >
                Try again
              </button>
            </div>
          </div>
        )}
        {job && <JobProgress job={job} />}
        {error && (
          <div className="banner bad" role="alert">
            <span className="i i-error" aria-hidden="true"></span>
            <div className="body">{error}</div>
          </div>
        )}
        {result?.stale && (
          <div className="banner warn" role="status">
            <span className="i i-warning" aria-hidden="true"></span>
            <div className="body">
              <b>Out of date.</b> The scores, findings or notes changed since this summary was
              written. It is not updated on its own; regenerate it to update it.
            </div>
          </div>
        )}
        {summary && !result && !job && (
          <p className="muted">
            {summary.enabled
              ? "No summary yet. The first accepted AI edit writes one, or generate it now."
              : "AI is not configured, so there is no summary."}
          </p>
        )}
        {result &&
          PARTS.map(({ key, title }) => (
            <div key={key} className="summary-part">
              <h3>
                {title} <AIBadge state={result[key].state} />
              </h3>
              <p>{result[key].text}</p>
            </div>
          ))}
        {result && (
          <p className="field-help">
            Written {formatDateTime(result.created_at)} for the {result.rating_band} band · prompt{" "}
            {result.prompt_version} · {result.model}
          </p>
        )}
        {summary && (summary.enabled || result) && (
          <div className="summary-acts">
            {summary.enabled && (
              <button
                type="button"
                className="btn sm"
                disabled={!canRun}
                onClick={() => (edited ? setConfirm(true) : regenerate())}
              >
                <span className="i i-sync sm" aria-hidden="true"></span>
                {result ? "Regenerate summary" : "Generate summary"}
              </button>
            )}
            {result && (
              <button type="button" className="btn text sm" onClick={() => setShowPrompt(true)}>
                View prompt
              </button>
            )}
          </div>
        )}
      </div>

      {confirm && (
        <div className="scrim" onClick={() => setConfirm(false)}>
          <div
            className="modal"
            role="dialog"
            aria-modal="true"
            aria-labelledby="summary-confirm-title"
            onClick={(event) => event.stopPropagation()}
            onKeyDown={(event) => event.key === "Escape" && setConfirm(false)}
          >
            <h2 id="summary-confirm-title">Replace the edited summary?</h2>
            <div className="card-body">
              <p>A new summary replaces the text you edited by hand.</p>
            </div>
            <div className="modal-foot">
              <button
                type="button"
                className="btn text"
                autoFocus
                onClick={() => setConfirm(false)}
              >
                Cancel
              </button>
              <button type="button" className="btn primary" onClick={regenerate}>
                Regenerate
              </button>
            </div>
          </div>
        </div>
      )}
      {showPrompt && <PromptDialog reportId={reportId} onClose={() => setShowPrompt(false)} />}
    </section>
  );
}

function JobProgress({ job }: { job: Job }) {
  const progress = job.progress && "stage" in job.progress ? job.progress : null;
  return (
    <div className="banner info" role="status">
      <span className="i i-sync spin" aria-hidden="true"></span>
      <div className="body">
        <b>{job.status === "queued" ? "Queued" : "Writing the summary"}</b>
        {progress && `: ${progress.stage}`}. The current summary stays until the new one is done.
        <div className="progress job-progress">
          <span
            className="run"
            style={{
              width: progress?.total ? `${(100 * progress.completed) / progress.total}%` : "30%",
            }}
          />
        </div>
      </div>
    </div>
  );
}

/** The prompt that produced the summary, as stored with it: read-only, with copy buttons. */
function PromptDialog({ reportId, onClose }: { reportId: number; onClose: () => void }) {
  const [prompt, setPrompt] = useState<Prompt | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    api
      .GET("/api/v1/reports/{report_id}/ai/summary/prompt", {
        params: { path: { report_id: reportId } },
      })
      .then(unwrap)
      .then(
        (loaded) => !cancelled && setPrompt(loaded),
        (failure: unknown) => !cancelled && setError(errorMessage(failure)),
      );
    return () => {
      cancelled = true;
    };
  }, [reportId]);

  return (
    <div className="scrim" onClick={onClose}>
      <div
        className="modal prompt-modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby="prompt-title"
        onClick={(event) => event.stopPropagation()}
        onKeyDown={(event) => event.key === "Escape" && onClose()}
      >
        <h2 id="prompt-title">Summary prompt</h2>
        <div className="card-body">
          {error && (
            <p className="field-error" role="alert">
              {error}
            </p>
          )}
          {!prompt && !error && <p className="muted">Loading…</p>}
          {prompt && (
            <>
              <p className="field-help">
                Prompt version {prompt.prompt_version} · {prompt.model} · result {prompt.result_id}
              </p>
              <PromptText label="System prompt" text={prompt.system_prompt} />
              <PromptText label="User message" text={prompt.user_message} />
            </>
          )}
        </div>
        <div className="modal-foot">
          <button type="button" className="btn text" autoFocus onClick={onClose}>
            Close
          </button>
        </div>
      </div>
    </div>
  );
}

function PromptText({ label, text }: { label: string; text: string }) {
  const [copied, setCopied] = useState(false);
  async function copy() {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
    } catch {
      setCopied(false);
    }
  }
  return (
    <div className="prompt-text">
      <div className="prompt-text-head">
        <h3>{label}</h3>
        <button type="button" className="btn text sm" onClick={copy} aria-label={`Copy ${label}`}>
          {copied ? "Copied" : "Copy"}
        </button>
      </div>
      <pre className="mono" tabIndex={0} aria-label={label}>
        {text}
      </pre>
    </div>
  );
}
