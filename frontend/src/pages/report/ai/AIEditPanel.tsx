import { useEffect, useState } from "react";
import { ApiError, api, unwrap, type Schemas } from "../../../api/client";
import { errorMessage, formatDateTime } from "../../../lib/format";
import { AIBadge } from "../AIBadge";
import { diffWords } from "./diff";

type View = Schemas["AIEdit"];
type Result = Schemas["AIEditResult"];
type AIField = Schemas["AIField"];
type Job = Schemas["Job"];

const POLL_MS = 1500;
const ACTIVE_JOB = ["queued", "running"];

/** A field's AI text can be accepted: it changes the text and the report does not show it. */
const canAccept = (f: AIField) => f.polished !== f.original && f.text !== f.polished;
/** The report shows something other than the assessor's text, so it can be reverted. */
const canRevert = (f: AIField) => f.text !== f.original;

/** The view's result, or null before the first run (the API sends null or {}). */
function resultOf(view: View | null): Result | null {
  return view?.result && "result_id" in view.result ? (view.result as Result) : null;
}

function itemLabel(item: { type: string; number: number }) {
  return `${item.type === "polygon" ? "Polygon" : "Marker"} ${item.number}`;
}

/** Original vs polished text: removed words struck through, added words highlighted. */
function Diff({ before, after }: { before: string; after: string }) {
  return (
    <p className="ai-diff">
      {diffWords(before, after).map((s, i) =>
        s.kind === "same" ? (
          s.text
        ) : s.kind === "del" ? (
          <del key={i}>{s.text}</del>
        ) : (
          <ins key={i}>{s.text}</ins>
        ),
      )}
    </p>
  );
}

function FieldEdit({
  label,
  field,
  disabled,
  onAccept,
  onRevert,
}: {
  label: string;
  field: AIField;
  disabled: boolean;
  onAccept: () => void;
  onRevert: () => void;
}) {
  const unchanged = field.polished === field.original;
  return (
    <div className="ai-field" role="group" aria-label={label}>
      <div className="ai-field-head">
        <span className="lbl">{label}</span>
        <AIBadge state={field.state} />
        {field.accepted && field.text === field.polished && (
          <span className="small muted">Accepted</span>
        )}
        <span className="spacer"></span>
        {canAccept(field) && (
          <button type="button" className="btn text sm" disabled={disabled} onClick={onAccept}>
            Accept
          </button>
        )}
        {canRevert(field) && (
          <button type="button" className="btn text sm" disabled={disabled} onClick={onRevert}>
            Revert
          </button>
        )}
      </div>
      {unchanged ? (
        <p className="ai-diff muted">{field.original || "No text"} · No change</p>
      ) : (
        <Diff before={field.original} after={field.polished} />
      )}
      {field.text !== field.polished && field.text !== field.original && (
        <p className="small muted">Report shows: {field.text}</p>
      )}
    </div>
  );
}

/** Review of the AI edit of findings, recommendations and notes (#172): flags first, then
 * original vs polished text with Accept and Revert per field, and a re-run button. */
export function AIEditPanel({
  reportId,
  disabled,
  onChanged,
}: {
  reportId: number;
  disabled: boolean;
  /** Called after the report's text changed (accept or revert). */
  onChanged: (text: string) => void;
}) {
  const [view, setView] = useState<View | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let cancelled = false;
    api
      .GET("/api/v1/reports/{report_id}/ai/edit", { params: { path: { report_id: reportId } } })
      .then(unwrap)
      .then(
        (next) => {
          if (cancelled) return;
          setView(next);
          setFailed(null);
        },
        (error: unknown) => !cancelled && setFailed(errorMessage(error)),
      );
    return () => {
      cancelled = true;
    };
  }, [reportId, attempt]);

  const job = view?.job && "id" in view.job ? view.job : null;
  const activeJobId = job && ACTIVE_JOB.includes(job.status) ? job.id : null;
  const result = resultOf(view);
  const locked = disabled || busy || activeJobId !== null || result?.status === "rejected";

  // Poll the edit job until it ends, then load the new result.
  useEffect(() => {
    if (activeJobId === null) return;
    let cancelled = false;
    const timer = setInterval(async () => {
      let next: Job;
      try {
        next = unwrap(
          await api.GET("/api/v1/jobs/{job_id}", { params: { path: { job_id: activeJobId } } }),
        );
      } catch {
        return; // A blip; the next tick tries again.
      }
      if (cancelled) return;
      if (ACTIVE_JOB.includes(next.status)) {
        setView((prev) => prev && { ...prev, job: next });
      } else {
        setAttempt((n) => n + 1);
      }
    }, POLL_MS);
    return () => {
      cancelled = true;
      clearInterval(timer);
    };
  }, [activeJobId]);

  async function call(run: () => Promise<View>, done?: string) {
    setBusy(true);
    setNotice(null);
    try {
      setView(await run());
      if (done) onChanged(done);
    } catch (error) {
      setNotice(errorMessage(error));
    } finally {
      setBusy(false);
    }
  }

  async function runEdit() {
    setBusy(true);
    setNotice(null);
    try {
      const queued = unwrap(
        await api.POST("/api/v1/reports/{report_id}/ai/edit", {
          params: { path: { report_id: reportId } },
          // A click asks for a new edit, even when the findings have not changed.
          body: { force: true },
        }),
      );
      setView((prev) => prev && { ...prev, job: queued });
    } catch (error) {
      if (error instanceof ApiError && error.status === 409 && error.details?.job_id) {
        setAttempt((n) => n + 1); // Another job is running; show and poll it.
      } else {
        setNotice(errorMessage(error));
      }
    } finally {
      setBusy(false);
    }
  }

  const path = { params: { path: { report_id: reportId } } };
  const accept = (result: Result, fields?: string[]) =>
    call(
      async () =>
        unwrap(
          await api.POST("/api/v1/reports/{report_id}/ai/edit/accept", {
            ...path,
            body: { result_id: result.result_id, ...(fields && { fields }) },
          }),
        ),
      fields
        ? "AI edit accepted. Regenerate to update the report."
        : "AI edits accepted. Regenerate to update the report.",
    );
  const revert = (field: string) =>
    call(
      async () =>
        unwrap(
          await api.POST("/api/v1/reports/{report_id}/ai/edit/revert", {
            ...path,
            body: { fields: [field] },
          }),
        ),
      "Original text put back. Regenerate to update the report.",
    );

  let body;
  if (failed) {
    body = (
      <div className="banner bad">
        <span className="i i-error" aria-hidden="true"></span>
        <div className="body">AI edits could not be loaded. {failed}</div>
        <div className="acts">
          <button type="button" className="btn text" onClick={() => setAttempt((n) => n + 1)}>
            Try again
          </button>
        </div>
      </div>
    );
  } else if (!view) {
    body = <div className="ph-line" aria-label="Loading AI edits"></div>;
  } else {
    const anchor = (id: string) => `ai-edit-${id}`;
    const target = (id: string) => {
      const item = result?.items.find((i) => i.id === id);
      if (item) return itemLabel(item);
      const note = result?.notes.findIndex((n) => n.id === id) ?? -1;
      return note >= 0 ? `Note ${note + 1}` : id;
    };
    body = (
      <>
        {!view.enabled && (
          <div className="banner quiet">
            <span className="i i-info" aria-hidden="true"></span>
            <div className="body">
              {result
                ? "AI is turned off, so the edit cannot be run again. You can still review this one."
                : "AI is turned off for this app, so findings and notes are not edited by AI."}
            </div>
          </div>
        )}
        <div role="status" aria-live="polite">
          {job && activeJobId !== null && (
            <div className="banner info">
              <span className="i i-sync" aria-hidden="true"></span>
              <div className="body">
                <b>{job.status === "queued" ? "AI edit queued" : "AI edit running"}</b>. The edits
                below are from the last run.
              </div>
            </div>
          )}
          {job?.status === "failed" && (
            <div className="banner bad">
              <span className="i i-error" aria-hidden="true"></span>
              <div className="body">
                <b>The last AI edit failed.</b> {job.error}
              </div>
            </div>
          )}
        </div>
        {notice && (
          <div className="banner bad" role="alert">
            <span className="i i-error" aria-hidden="true"></span>
            <div className="body">{notice}</div>
          </div>
        )}
        {view.enabled && !result && activeJobId === null && (
          <p className="muted">No AI edit yet. Run one to polish the findings and notes.</p>
        )}
        {result && (
          <>
            <p className="small muted">
              Prompt {result.prompt_version} · {result.model} · {formatDateTime(result.created_at)}
              {result.status === "rejected" && " · Rejected"}
            </p>
            {result.stale && (
              <div className="banner warn">
                <span className="i i-warning" aria-hidden="true"></span>
                <div className="body">
                  The findings or notes changed after this edit was made. Run the AI edit again to
                  edit the current text.
                </div>
              </div>
            )}
            {result.flags.length > 0 && (
              <div className="ai-flags" role="group" aria-label="Flags">
                <div className="lbl">
                  {result.flags.length === 1 ? "1 flag" : `${result.flags.length} flags`} to check
                </div>
                <ul>
                  {result.flags.map((flag, i) => (
                    <li key={i}>
                      <span className="i i-warning xs" aria-hidden="true"></span>
                      <a
                        href={`#${anchor(flag.id)}`}
                        onClick={(event) => {
                          event.preventDefault();
                          document
                            .getElementById(anchor(flag.id))
                            ?.scrollIntoView({ block: "center" });
                        }}
                      >
                        {target(flag.id)}
                      </a>
                      : {flag.issue}
                    </li>
                  ))}
                </ul>
                <div className="small muted">Flags are advisory and never block accepting.</div>
              </div>
            )}
            {result.items.map((item) => (
              <section
                key={item.id}
                id={anchor(item.id)}
                className="ai-target"
                aria-label={itemLabel(item)}
              >
                <h3>{itemLabel(item)}</h3>
                {(["finding", "recommendation"] as const).map((key) => (
                  <FieldEdit
                    key={key}
                    label={key === "finding" ? "Finding" : "Recommendation"}
                    field={item[key]}
                    disabled={locked}
                    onAccept={() => accept(result, [item[key].field])}
                    onRevert={() => revert(item[key].field)}
                  />
                ))}
              </section>
            ))}
            {result.notes.map((note, i) => (
              <section
                key={note.id}
                id={anchor(note.id)}
                className="ai-target"
                aria-label={`Note ${i + 1}`}
              >
                <FieldEdit
                  label={`Note ${i + 1}`}
                  field={note}
                  disabled={locked}
                  onAccept={() => accept(result, [note.field])}
                  onRevert={() => revert(note.field)}
                />
              </section>
            ))}
          </>
        )}
      </>
    );
  }

  const pending =
    result !== null &&
    [...result.items.flatMap((i) => [i.finding, i.recommendation]), ...result.notes].some(
      canAccept,
    );

  return (
    <section className="card ai-edit" aria-labelledby="ai-edit-title">
      <div className="card-head">
        <h2 id="ai-edit-title">AI edits</h2>
        <span className="spacer"></span>
        {result && pending && (
          <button type="button" className="btn" disabled={locked} onClick={() => accept(result)}>
            Accept all
          </button>
        )}
        {view?.enabled && (
          <button
            type="button"
            className="btn"
            disabled={disabled || busy || activeJobId !== null}
            onClick={runEdit}
          >
            Run AI edit
          </button>
        )}
      </div>
      <div className="card-body stack">{body}</div>
    </section>
  );
}
