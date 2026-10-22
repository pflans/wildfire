import { useEffect, useState } from "react";
import { ApiError, api, unwrap, type Schemas } from "../../api/client";
import { errorMessage } from "../../lib/format";

type Estimate = Schemas["SummaryEstimate"];

interface Props {
  /** The selected reports, or null for every report whose summary is stale. */
  reportIds: number[] | null;
  onClose: () => void;
  /** The batch job was queued, or one was already running. */
  onStarted: (jobId: number) => void;
}

const count = (n: number) => n.toLocaleString("en-US");

function usd(value: number): string {
  return `$${value.toFixed(value < 1 ? 3 : 2)}`;
}

function costText(estimate: Estimate): string {
  const cost = estimate.cost_usd;
  if (!cost || !("low" in cost)) return `Unknown for ${estimate.model}`;
  return `${usd(cost.low)} to ${usd(cost.high)}`;
}

/** Warning before a batch AI summary run: what it sends, what it skips, its tokens and cost
 * (#175). Submit is enabled only once the user ticks the confirmation. */
export function AISummaryBatchDialog({ reportIds, onClose, onStarted }: Props) {
  const allStale = reportIds === null;
  const [force, setForce] = useState(false);
  const [confirmed, setConfirmed] = useState(false);
  const [estimate, setEstimate] = useState<Estimate | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const selection = { ...(allStale ? {} : { report_ids: reportIds }), all_stale: allStale, force };

  const selectionKey = JSON.stringify(reportIds);
  useEffect(() => {
    const controller = new AbortController();
    api
      .POST("/api/v1/ai/summary/estimate", {
        body: selection,
        signal: controller.signal,
      })
      .then(unwrap)
      .then(setEstimate, (e: unknown) => {
        if (!controller.signal.aborted) setError(errorMessage(e));
      });
    return () => controller.abort();
    // selection is rebuilt each render; selectionKey stands for it.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectionKey, allStale, force]);

  // A new estimate replaces the old one and needs a new confirmation.
  function changeForce(next: boolean) {
    setForce(next);
    setEstimate(null);
    setError(null);
    setConfirmed(false);
  }

  async function submit() {
    setBusy(true);
    setError(null);
    try {
      const job = unwrap(
        await api.POST("/api/v1/ai/summary/batch", {
          body: { ...selection, confirmed: true },
        }),
      );
      onStarted(job.id);
    } catch (e) {
      const running = e instanceof ApiError ? e.details?.job_id : undefined;
      if (typeof running === "number") onStarted(running);
      else setError(errorMessage(e));
      setBusy(false);
    }
  }

  const current = estimate?.skipped.filter((s) => s.reason === "current").length ?? 0;
  const otherSkips = (estimate?.skipped.length ?? 0) - current;
  const sending = estimate?.report_count ?? 0;
  const title = allStale
    ? "Regenerate stale AI summaries?"
    : `Regenerate AI summaries of ${count(reportIds.length)} ${reportIds.length === 1 ? "report" : "reports"}?`;

  return (
    <div className="scrim" onClick={onClose}>
      <form
        className="modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby="ai-batch-title"
        onClick={(event) => event.stopPropagation()}
        onKeyDown={(event) => event.key === "Escape" && onClose()}
        onSubmit={(event) => {
          event.preventDefault();
          void submit();
        }}
      >
        <h2 id="ai-batch-title">{title}</h2>
        <div className="card-body">
          {estimate ? (
            <dl className="meta" aria-label="Estimate">
              <dt>Reports to send</dt>
              <dd>{count(sending)}</dd>
              <dt>Skipped as current</dt>
              <dd>{count(current)}</dd>
              {otherSkips > 0 && (
                <>
                  <dt>Skipped, no summary possible</dt>
                  <dd>{count(otherSkips)}</dd>
                </>
              )}
              <dt>Estimated input tokens</dt>
              <dd>{count(estimate.input_tokens)}</dd>
              <dt>Estimated cost</dt>
              <dd>{costText(estimate)}</dd>
            </dl>
          ) : (
            !error && <div className="loadbar" role="progressbar" aria-label="Estimating" />
          )}
          {estimate && <div className="field-help">{estimate.note}</div>}
          {!allStale && (
            <label className="check">
              <input
                type="checkbox"
                checked={force}
                onChange={(event) => changeForce(event.target.checked)}
              />
              <span>
                Force (include current)
                <span className="field-help" style={{ display: "block" }}>
                  Also send reports whose summary already matches their data.
                </span>
              </span>
            </label>
          )}
          <label className="check">
            <input
              type="checkbox"
              checked={confirmed}
              disabled={!estimate || sending === 0}
              onChange={(event) => setConfirmed(event.target.checked)}
            />
            <span>
              I understand this sends {count(sending)} {sending === 1 ? "report" : "reports"} to the
              AI and uses paid tokens.
            </span>
          </label>
          {estimate && sending === 0 && <div className="muted">No report needs a new summary.</div>}
          {error && (
            <div className="banner bad" role="alert">
              <span className="i i-error" aria-hidden="true"></span>
              <div className="body">{error}</div>
            </div>
          )}
        </div>
        <div className="modal-foot">
          <button type="button" className="btn text" onClick={onClose}>
            Cancel
          </button>
          <button
            type="submit"
            className="btn primary"
            disabled={!estimate || sending === 0 || !confirmed || busy}
          >
            Submit
          </button>
        </div>
      </form>
    </div>
  );
}
