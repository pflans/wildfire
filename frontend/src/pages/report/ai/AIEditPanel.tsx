import { useEffect, useState, type ReactNode } from "react";
import { ApiError, api, unwrap, type Schemas } from "../../../api/client";
import { errorMessage, formatDateTime } from "../../../lib/format";
import { AIBadge } from "../AIBadge";

type View = Schemas["AIEdit"];
type Result = Schemas["AIEditResult"];
type AIField = Schemas["AIField"];
type Job = Schemas["Job"];

const POLL_MS = 1500;
const ACTIVE_JOB = ["queued", "running"];

/** The AI text changes the field and the report does not show it. */
const differs = (f: AIField) => f.polished !== f.original && f.text !== f.polished;
/** The report shows something other than the assessor's text, so it can be reverted. */
const canRevert = (f: AIField) => f.text !== f.original;
/** Accepted and not reverted: the report text is this result's, so it is edited in place. */
const editable = (f: AIField) => f.accepted && !(f.text === f.original && differs(f));
/** The AI text can be accepted; a hand edit of accepted text is never overwritten. */
const canAccept = (f: AIField) => differs(f) && !editable(f);

/** The view's result, or null before the first run (the API sends null or {}). */
function resultOf(view: View | null): Result | null {
  return view?.result && "result_id" in view.result ? (view.result as Result) : null;
}

function itemLabel(item: { type: string; number: number }) {
  return `${item.type === "polygon" ? "Polygon" : "Marker"} ${item.number}`;
}

/** The report's section names by the API's section ids. */
const SECTION_NAMES: Record<string, string> = {
  site_access: "Site and Access",
  structural: "Structural Hardening and Ember Resistance",
  zone_1: "Zone 1",
  zone_2: "Zone 2",
  zone_3: "Zone 3",
};

function sectionLabel(id: string) {
  return `${SECTION_NAMES[id] ?? id} recommendations`;
}

/** One labelled block of text: the AI's version, the assessor's original, or the report's. */
function TextBox({ label, text, ai }: { label: string; text: string; ai?: boolean }) {
  return (
    <div className={`ai-text${ai ? " polished" : ""}`}>
      <div className="lbl">{label}</div>
      <p>{text || "No text"}</p>
    </div>
  );
}

function FieldEdit({
  label,
  field,
  draft,
  disabled,
  onAccept,
  onRevert,
  onDraft,
}: {
  label: string;
  field: AIField;
  /** Unsaved text typed into an accepted field. */
  draft: string | undefined;
  disabled: boolean;
  onAccept: () => void;
  onRevert: () => void;
  onDraft: (text: string | null) => void;
}) {
  const id = `ai-text-${field.field}`;
  const inPlace = editable(field);
  return (
    <div className="ai-field" role="group" aria-label={label}>
      <div className="ai-field-head">
        {inPlace ? (
          <label className="lbl" htmlFor={id}>
            {label}
          </label>
        ) : (
          <span className="lbl">{label}</span>
        )}
        <AIBadge state={field.state} />
        {draft !== undefined && <span className="tag warn">Unsaved</span>}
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
      {inPlace ? (
        <textarea
          id={id}
          className="input"
          rows={3}
          value={draft ?? field.text}
          disabled={disabled}
          onChange={(event) =>
            onDraft(event.target.value === field.text ? null : event.target.value)
          }
        />
      ) : canAccept(field) ? (
        <>
          <TextBox label="AI text" text={field.polished} ai />
          <TextBox label="Original" text={field.original} />
        </>
      ) : (
        <TextBox label="No change" text={field.original} />
      )}
    </div>
  );
}

/** Review of the AI edit of findings, recommendations, notes and section Recommendations
 * boxes (#172, #214): flags first, then the AI text above the original with Accept and Revert
 * per field, and a re-run button.
 * Accepted text is edited in place; the page saves the drafts. The narrative fields follow,
 * each replaced by its AI note while the note is pending or accepted. */
export function AIEditPanel({
  reportId,
  disabled,
  reloadKey,
  drafts,
  narrative,
  renderField,
  onChanged,
  onDraft,
  onLoad,
}: {
  reportId: number;
  disabled: boolean;
  /** Change it to load the edit again, e.g. after the page saved drafts. */
  reloadKey: number;
  drafts: Record<string, string>;
  /** The report's narrative fields, in order; AI notes match them by name. */
  narrative: { name: string; label: string }[];
  renderField: (name: string) => ReactNode;
  /** Called after the report's text changed (accept or revert). */
  onChanged: (text: string) => void;
  /** Called with the unsaved text of an accepted field, or null when it matches the report. */
  onDraft: (field: string, text: string | null) => void;
  /** Called with each loaded edit. */
  onLoad?: (view: View) => void;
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
          onLoad?.(next);
        },
        (error: unknown) => !cancelled && setFailed(errorMessage(error)),
      );
    return () => {
      cancelled = true;
    };
    // onLoad is a callback prop; reloading on its identity would loop.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [reportId, attempt, reloadKey]);

  const job = view?.job && "id" in view.job ? view.job : null;
  const activeJobId = job && ACTIVE_JOB.includes(job.status) ? job.id : null;
  const result = resultOf(view);
  const locked = disabled || busy || activeJobId !== null || result?.status === "rejected";
  const noteLabel = (id: string) =>
    narrative.find((f) => f.name === id)?.label ??
    `Note ${(result?.notes.findIndex((n) => n.id === id) ?? 0) + 1}`;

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
      const next = await run();
      setView(next);
      onLoad?.(next);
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
  const accept = (result: Result, fields: string[]) =>
    call(
      async () =>
        unwrap(
          await api.POST("/api/v1/reports/{report_id}/ai/edit/accept", {
            ...path,
            body: { result_id: result.result_id, fields },
          }),
        ),
      fields.length === 1
        ? "AI edit accepted. Regenerate to update the report."
        : "AI edits accepted. Regenerate to update the report.",
    );
  const revert = (field: string) => {
    onDraft(field, null);
    return call(
      async () =>
        unwrap(
          await api.POST("/api/v1/reports/{report_id}/ai/edit/revert", {
            ...path,
            body: { fields: [field] },
          }),
        ),
      "Original text put back. Regenerate to update the report.",
    );
  };

  const anchor = (id: string) => `ai-edit-${id}`;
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
    const target = (id: string) => {
      const item = result?.items.find((i) => i.id === id);
      if (item) return itemLabel(item);
      if (result?.sections.some((s) => s.id === id)) return sectionLabel(id);
      return noteLabel(id);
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
        {job && activeJobId !== null && (
          <div className="banner info" role="status">
            <span className="i i-sync spin" aria-hidden="true"></span>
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
                  The findings, notes or section recommendations changed after this edit was made.
                  Run the AI edit again to edit the current text.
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
              </div>
            )}
            {result.items.map((item) => (
              <section
                key={item.id}
                id={anchor(item.id)}
                className="ai-target"
                aria-label={itemLabel(item)}
              >
                <h4>{itemLabel(item)}</h4>
                {(["finding", "recommendation"] as const).map((key) => (
                  <FieldEdit
                    key={key}
                    label={key === "finding" ? "Finding" : "Recommendation"}
                    field={item[key]}
                    draft={drafts[item[key].field]}
                    disabled={locked}
                    onDraft={(text) => onDraft(item[key].field, text)}
                    onAccept={() => accept(result, [item[key].field])}
                    onRevert={() => revert(item[key].field)}
                  />
                ))}
              </section>
            ))}
            {result.sections.map((section) => (
              <section
                key={section.id}
                id={anchor(section.id)}
                className="ai-target"
                aria-label={sectionLabel(section.id)}
              >
                <h4>{SECTION_NAMES[section.id] ?? section.id}</h4>
                <FieldEdit
                  label="Recommendations"
                  field={section.recommendations}
                  draft={drafts[section.recommendations.field]}
                  disabled={locked}
                  onDraft={(text) => onDraft(section.recommendations.field, text)}
                  onAccept={() => accept(result, [section.recommendations.field])}
                  onRevert={() => revert(section.recommendations.field)}
                />
              </section>
            ))}
          </>
        )}
      </>
    );
  }

  // Accept all takes only the pending fields, so hand edits of accepted text stay.
  const pending =
    result === null
      ? []
      : [
          ...result.items.flatMap((i) => [i.finding, i.recommendation]),
          ...result.sections.map((s) => s.recommendations),
          ...result.notes,
        ]
          .filter(canAccept)
          .map((f) => f.field);

  const noteSection = (note: AIField & { id: string }) => (
    <section
      key={note.id}
      id={anchor(note.id)}
      className="ai-target"
      aria-label={noteLabel(note.id)}
    >
      <FieldEdit
        label={noteLabel(note.id)}
        field={note}
        draft={drafts[note.field]}
        disabled={locked}
        onAccept={() => result && accept(result, [note.field])}
        onRevert={() => revert(note.field)}
        onDraft={(text) => onDraft(note.field, text)}
      />
    </section>
  );
  // A note takes its field's place while there is AI text to accept or edit.
  const noteOf = (name: string) =>
    result?.notes.find((n) => n.id === name && (editable(n) || canAccept(n)));
  const unmatched = result?.notes.filter((n) => !narrative.some((f) => f.name === n.id)) ?? [];

  return (
    <>
      <div className="report-text-part ai-edit" role="group" aria-labelledby="ai-edit-title">
        <div className="part-head">
          <h3 id="ai-edit-title">Findings and recommendations</h3>
          <span className="spacer"></span>
          {result && pending.length > 0 && (
            <button
              type="button"
              className="btn sm"
              disabled={locked}
              onClick={() => accept(result, pending)}
            >
              Accept all
            </button>
          )}
          {view?.enabled && (
            <button
              type="button"
              className="btn sm"
              disabled={disabled || busy || activeJobId !== null}
              onClick={runEdit}
            >
              Run AI edit
            </button>
          )}
        </div>
        <div className="stack">{body}</div>
      </div>
      <div className="report-text-part" role="group" aria-labelledby="narrative-title">
        <div className="part-head">
          <h3 id="narrative-title">Narrative</h3>
        </div>
        {narrative.map((f) => {
          const note = noteOf(f.name);
          return note ? noteSection(note) : <div key={f.name}>{renderField(f.name)}</div>;
        })}
        {unmatched.map(noteSection)}
      </div>
    </>
  );
}
