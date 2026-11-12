import { useEffect, useRef, useState } from "react";
import { Link, useBlocker, useNavigate, useParams } from "react-router";
import { ApiError, api, unwrap, type Schemas } from "../../../api/client";
import { ReportTabs } from "../ReportTabs";
import { SummaryPanel } from "../SummaryPanel";
import { addressOf, errorMessage, formatDateTime } from "../../../lib/format";
import { AIEditPanel } from "../ai/AIEditPanel";
import { CoverPanel } from "./CoverPanel";
import { MapPanel } from "./MapPanel";
import { FieldRow } from "./FieldRow";
import { groupFields, isChange, parseField, type Field } from "./fields";

type Report = Schemas["ReportDetail"];

type Load =
  | { kind: "loading" }
  | { kind: "not-found"; message: string }
  | { kind: "error"; message: string }
  | { kind: "ok"; report: Report };

type Snack = { text: string; regenerate: boolean };

function without<T>(record: Record<string, T>, key: string): Record<string, T> {
  const rest = { ...record };
  delete rest[key];
  return rest;
}

function plural(n: number, word: string) {
  return `${n} ${word}${n === 1 ? "" : "s"}`;
}

/** The 422 messages per field from `details.json.overrides` (api/reports.py, update_report). */
function serverErrors(error: unknown): Record<string, string> | null {
  if (!(error instanceof ApiError) || error.status !== 422) return null;
  const json = error.details?.json as { overrides?: Record<string, unknown> } | undefined;
  if (!json?.overrides || typeof json.overrides !== "object") return null;
  return Object.fromEntries(
    Object.entries(json.overrides).map(([name, messages]) => [
      name,
      Array.isArray(messages) ? messages.join(" ") : String(messages),
    ]),
  );
}

/** The AI state of each summary field (report_fields.SUMMARY_FIELDS), from the latest summary.
 * Empty when there is no summary; those fields then show no badge. */
function summaryStates({ result }: Schemas["AISummary"]): Record<string, string> {
  if (!result || !("strengths" in result)) return {};
  return {
    summary_strengths: result.strengths.state,
    summary_improvements: result.improvements.state,
    summary_conclusion: result.conclusion.state,
  };
}

/** The AI state of each section Recommendations field (#214), from the latest AI edit. Empty
 * without a result; those fields then show no badge. */
function sectionStates({ result }: Schemas["AIEdit"]): Record<string, string> {
  if (!result || !("sections" in result)) return {};
  return Object.fromEntries(
    result.sections.map((s) => [s.recommendations.field, s.recommendations.state]),
  );
}

/** Report editor (wireframe 03): the editable fields, saved as overrides through the API. */
export function ReportEditPage() {
  const id = Number(useParams().id);
  const navigate = useNavigate();
  const [load, setLoad] = useState<Load>({ kind: "loading" });
  const [attempt, setAttempt] = useState(0);
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [snack, setSnack] = useState<Snack | null>(null);
  const [aiStates, setAIStates] = useState<Record<string, string>>({});
  // Thumbnail URL of each general note photo field, from the report's photos.
  const [photoUrls, setPhotoUrls] = useState<Record<string, string>>({});
  // The AI state of each section Recommendations field, from the latest AI edit.
  const [sectionAIStates, setSectionAIStates] = useState<Record<string, string>>({});
  // Unsaved text of accepted AI edit fields, saved with the overrides.
  const [aiDrafts, setAIDrafts] = useState<Record<string, string>>({});
  // Bumped to load the AI edit again after its drafts are saved.
  const [aiEditKey, setAIEditKey] = useState(0);
  // Bumped to load the summary panel again, which also refreshes aiStates.
  const [summaryKey, setSummaryKey] = useState(0);
  // The summary result the fields were loaded with; a new one changes their text.
  const summaryResult = useRef<number | null | undefined>(undefined);
  // Set before this page navigates on purpose, so the unsaved-changes guard lets it through.
  const leaving = useRef(false);

  useEffect(() => {
    let cancelled = false;
    api
      .GET("/api/v1/reports/{report_id}", { params: { path: { report_id: id } } })
      .then(unwrap)
      .then(
        (report) => !cancelled && setLoad({ kind: "ok", report }),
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

  const report = load.kind === "ok" ? load.report : null;
  const fieldsByName: Record<string, Field> = Object.fromEntries(
    Object.entries(report?.fields ?? {}).map(([name, f]) => [name, { ...f, name }]),
  );
  const hasPhotos = Object.values(fieldsByName).some((f) => f.origin === "photo");

  useEffect(() => {
    if (!hasPhotos) return;
    let cancelled = false;
    api
      .GET("/api/v1/reports/{report_id}/photos", { params: { path: { report_id: id } } })
      .then(unwrap)
      .then(
        ({ photos }) =>
          !cancelled &&
          setPhotoUrls(
            Object.fromEntries(photos.flatMap((p) => (p.url ? [[`photo:${p.key}`, p.url]] : []))),
          ),
        // Without thumbnails the checkboxes still work.
        () => {},
      );
    return () => {
      cancelled = true;
    };
  }, [id, hasPhotos]);

  // The drafts that change a field, with that field.
  const changes = Object.entries(drafts).flatMap(([name, input]) => {
    const field = fieldsByName[name];
    return field && isChange(field, input) ? [{ field, input }] : [];
  });
  const changed = [...changes.map((c) => c.field.name), ...Object.keys(aiDrafts)];
  const errorCount = changed.filter((name) => errors[name]).length;
  const dirty = changed.length > 0;

  const blocker = useBlocker(
    ({ currentLocation, nextLocation }) =>
      dirty && !leaving.current && currentLocation.pathname !== nextLocation.pathname,
  );

  useEffect(() => {
    if (!dirty) return;
    const warn = (event: BeforeUnloadEvent) => event.preventDefault();
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);

  function edit(name: string, input: string) {
    setDrafts((prev) => ({ ...prev, [name]: input }));
    setSnack(null);
    // Clear a stale message while typing; blur and save check again.
    setErrors((prev) => without(prev, name));
  }

  function check(name: string) {
    const field = fieldsByName[name];
    const input = drafts[name];
    if (!field || input === undefined || !isChange(field, input)) return;
    const parsed = parseField(field, input);
    if (!parsed.ok) setErrors((prev) => ({ ...prev, [name]: parsed.error }));
  }

  /** PATCH the overrides; returns the updated report, or null after showing the errors. */
  async function patch(overrides: Record<string, unknown>): Promise<Report | null> {
    setBusy(true);
    setNotice(null);
    setSnack(null);
    try {
      const updated = unwrap(
        await api.PATCH("/api/v1/reports/{report_id}", {
          params: { path: { report_id: id } },
          body: { overrides },
        }),
      );
      setLoad({ kind: "ok", report: updated });
      // A hand edit of an AI field changes its badge.
      if (Object.keys(overrides).some((name) => fieldsByName[name]?.origin === "ai")) {
        setSummaryKey((n) => n + 1);
      }
      return updated;
    } catch (error) {
      const byField = serverErrors(error);
      if (byField) setErrors((prev) => ({ ...prev, ...byField }));
      else setNotice(errorMessage(error));
      return null;
    } finally {
      setBusy(false);
    }
  }

  /** Save the text typed into accepted AI edit fields; false after showing the error. */
  async function saveAITexts() {
    setBusy(true);
    setNotice(null);
    try {
      unwrap(
        await api.POST("/api/v1/reports/{report_id}/ai/edit/text", {
          params: { path: { report_id: id } },
          body: { texts: aiDrafts },
        }),
      );
      setAIDrafts({});
      setAIEditKey((n) => n + 1);
      return true;
    } catch (error) {
      setNotice(errorMessage(error));
      return false;
    } finally {
      setBusy(false);
    }
  }

  async function regenerate() {
    setBusy(true);
    try {
      unwrap(
        await api.POST("/api/v1/reports/{report_id}/regenerate", {
          params: { path: { report_id: id } },
          body: { resync: false },
        }),
      );
      leaving.current = true;
      navigate(`/reports/${id}`);
    } catch (error) {
      setNotice(`Saved, but the report could not be regenerated. ${errorMessage(error)}`);
    } finally {
      setBusy(false);
    }
  }

  /** Whether saving these fields changes the report (internal notes are not shown in it). */
  const affectsReport = (names: string[]) =>
    names.some((name) => fieldsByName[name]?.origin !== "annotation");

  async function save(andRegenerate: boolean) {
    const found: Record<string, string> = {};
    const overrides: Record<string, unknown> = {};
    for (const { field, input } of changes) {
      const parsed = parseField(field, input);
      if (parsed.ok) overrides[field.name] = parsed.value;
      else found[field.name] = parsed.error;
    }
    if (Object.keys(found).length > 0) {
      setErrors((prev) => ({ ...prev, ...found }));
      return;
    }
    if (Object.keys(overrides).length > 0 && !(await patch(overrides))) return;
    if (Object.keys(aiDrafts).length > 0 && !(await saveAITexts())) return;
    setDrafts({});
    setErrors({});
    if (andRegenerate) await regenerate();
    else if (affectsReport(changed)) {
      setSnack({ text: "Saved. Regenerate to update the report.", regenerate: true });
    } else setSnack({ text: "Saved.", regenerate: false });
  }

  async function reset(name: string) {
    if (!(await patch({ [name]: null }))) return;
    setDrafts((prev) => without(prev, name));
    setErrors((prev) => without(prev, name));
    setSnack(
      affectsReport([name])
        ? { text: "Reset to source. Regenerate to update the report.", regenerate: true }
        : { text: "Reset to source.", regenerate: false },
    );
  }

  function cancel() {
    leaving.current = true;
    navigate(`/reports/${id}`);
  }

  if (load.kind === "loading") {
    return (
      <div aria-busy="true" aria-label="Loading report">
        <div className="page-header">
          <div className="ph-line" style={{ width: 320, height: 20 }}></div>
        </div>
        <section className="card">
          <div className="card-body stack editor-loading">
            <div className="ph-line"></div>
            <div className="ph-line" style={{ width: "70%" }}></div>
            <div className="ph-line" style={{ width: "85%" }}></div>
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
          <b>The report could not be loaded.</b> {load.message}
        </div>
        <div className="acts">
          <button type="button" className="btn text" onClick={() => setAttempt((n) => n + 1)}>
            Try again
          </button>
        </div>
      </div>
    );
  }

  const title = addressOf(load.report.address) ?? `Report ${load.report.id}`;
  const archived = load.report.status === "archived";
  const editedBy = Object.fromEntries(load.report.overrides.map((o) => [o.field, o]));
  const groups = groupFields(load.report.fields);
  const narrative = groups.find((g) => g.title === "Narrative")?.fields ?? [];
  const summaryFields = narrative.filter((f) => f.origin === "ai");
  const otherNarrative = narrative.filter((f) => f.origin !== "ai");

  const fieldRow = (field: Field) => {
    const override = editedBy[field.name];
    return (
      <FieldRow
        key={field.name}
        field={field}
        input={drafts[field.name]}
        unsaved={changed.includes(field.name)}
        error={errors[field.name]}
        editedBy={
          override &&
          `${override.created_by ? `edited by ${override.created_by} ` : "edited "}on ${formatDateTime(override.updated_at)}`
        }
        aiState={
          field.origin === "ai"
            ? aiStates[field.name]
            : field.origin === "section"
              ? sectionAIStates[field.name]
              : undefined
        }
        photoUrl={photoUrls[field.name]}
        disabled={archived || busy}
        onChange={(input) => edit(field.name, input)}
        onBlur={() => check(field.name)}
        onReset={() => reset(field.name)}
      />
    );
  };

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
      <ReportTabs id={id} edits={load.report.override_count} />

      <div className="editor">
        <div className="stack">
          <section className="card report-text" aria-labelledby="report-text-title">
            <div className="card-head">
              <h2 id="report-text-title">Report text</h2>
            </div>
            <div className="card-body">
              {load.report.template === "home" && (
                <SummaryPanel
                  key={id}
                  reportId={id}
                  disabled={archived}
                  reloadKey={summaryKey}
                  onLoad={(summary) => {
                    setAIStates(summaryStates(summary));
                    const resultId =
                      summary.result && "result_id" in summary.result
                        ? summary.result.result_id
                        : null;
                    if (summaryResult.current !== undefined && summaryResult.current !== resultId) {
                      setAttempt((n) => n + 1);
                    }
                    summaryResult.current = resultId;
                  }}
                >
                  {summaryFields.map(fieldRow)}
                </SummaryPanel>
              )}
              <AIEditPanel
                reportId={id}
                disabled={archived || busy}
                reloadKey={aiEditKey}
                drafts={aiDrafts}
                narrative={otherNarrative}
                renderField={(name) => fieldRow(fieldsByName[name]!)}
                onLoad={(view) => setSectionAIStates(sectionStates(view))}
                onChanged={(text) => {
                  setNotice(null);
                  setSnack({ text, regenerate: true });
                }}
                onDraft={(field, text) => {
                  setSnack(null);
                  setAIDrafts((prev) =>
                    text === null ? without(prev, field) : { ...prev, [field]: text },
                  );
                }}
              />
            </div>
          </section>
          <section className="card" aria-labelledby="fields-title">
            <div className="card-head">
              <h2 id="fields-title">Report fields</h2>
            </div>
            {groups
              .filter((group) => group.title !== "Narrative")
              .map((group) => (
                <div key={group.title} role="group" aria-label={group.title}>
                  <div className="group-head">{group.title}</div>
                  {group.fields.map(fieldRow)}
                </div>
              ))}
          </section>
        </div>

        <aside className="stack">
          {archived && (
            <div className="banner quiet">
              <span className="i i-archive" aria-hidden="true"></span>
              <div className="body">
                <b>This report is archived.</b> Restore it to edit its fields.
              </div>
            </div>
          )}
          {notice && (
            <div className="banner bad" role="alert">
              <span className="i i-error" aria-hidden="true"></span>
              <div className="body">{notice}</div>
            </div>
          )}
          <CoverPanel
            report={load.report}
            disabled={archived || busy}
            onUpdated={(updated, text) => {
              setLoad({ kind: "ok", report: updated });
              setNotice(null);
              setSnack({ text, regenerate: true });
            }}
          />
          <MapPanel
            report={load.report}
            disabled={archived || busy}
            onUpdated={(map, text) => {
              setLoad((prev) =>
                prev.kind === "ok" ? { ...prev, report: { ...prev.report, map } } : prev,
              );
              setNotice(null);
              setSnack({ text, regenerate: true });
            }}
          />
        </aside>
      </div>

      {!archived && (
        <div className="stickybar editor-bar">
          <span className="small">
            {dirty ? (
              <>
                <b>{plural(changed.length, "unsaved change")}</b>
                {errorCount > 0 && <> · {plural(errorCount, "error")}</>}
              </>
            ) : (
              "No unsaved changes"
            )}
          </span>
          <span className="spacer"></span>
          <button type="button" className="btn text" onClick={cancel}>
            Cancel
          </button>
          <button
            type="button"
            className="btn"
            disabled={!dirty || busy}
            onClick={() => save(false)}
          >
            Save
          </button>
          <button
            type="button"
            className="btn primary"
            disabled={!dirty || busy}
            onClick={() => save(true)}
          >
            Save and regenerate
          </button>
        </div>
      )}

      {snack && (
        <div className="snackbar editor-snackbar" role="status">
          {snack.text}
          {snack.regenerate && (
            <button type="button" className="btn text sm" disabled={busy} onClick={regenerate}>
              Regenerate
            </button>
          )}
          <button
            type="button"
            className="iconbtn"
            aria-label="Dismiss"
            onClick={() => setSnack(null)}
          >
            <span className="i sm i-close" aria-hidden="true"></span>
          </button>
        </div>
      )}

      {blocker.state === "blocked" && (
        <div className="scrim" onClick={() => blocker.reset()}>
          <div
            className="modal"
            role="dialog"
            aria-modal="true"
            aria-labelledby="discard-title"
            onClick={(event) => event.stopPropagation()}
            onKeyDown={(event) => event.key === "Escape" && blocker.reset()}
          >
            <h2 id="discard-title">Discard {plural(changed.length, "unsaved change")}?</h2>
            <div className="card-body">
              <p>Your edits to {title} are not saved. Leaving this page discards them.</p>
            </div>
            <div className="modal-foot">
              <button type="button" className="btn text" autoFocus onClick={() => blocker.reset()}>
                Keep editing
              </button>
              <button type="button" className="btn primary" onClick={() => blocker.proceed()}>
                Discard
              </button>
            </div>
          </div>
        </div>
      )}
    </>
  );
}
