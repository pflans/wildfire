import { useEffect, useState } from "react";
import { Link, useParams } from "react-router";
import { ApiError, api, unwrap, type Schemas } from "../../../api/client";
import { ReportTabs } from "../ReportTabs";
import { addressOf, errorMessage } from "../format";
import { FieldRow } from "./FieldRow";
import { groupFields } from "./fields";

type Report = Schemas["ReportDetail"];

type Load =
  | { kind: "loading" }
  | { kind: "not-found"; message: string }
  | { kind: "error"; message: string }
  | { kind: "ok"; report: Report };

/** Report editor (wireframe 03): the editable fields, saved as overrides through the API. */
export function ReportEditPage() {
  const id = Number(useParams().id);
  const [load, setLoad] = useState<Load>({ kind: "loading" });
  const [attempt, setAttempt] = useState(0);
  const [drafts, setDrafts] = useState<Record<string, string>>({});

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
        <section className="card" aria-labelledby="fields-title">
          <div className="card-head">
            <h2 id="fields-title">Report fields</h2>
          </div>
          {groupFields(load.report.fields).map((group) => (
            <div key={group.title} role="group" aria-label={group.title}>
              <div className="group-head">{group.title}</div>
              {group.fields.map((field) => (
                <FieldRow
                  key={field.name}
                  field={field}
                  input={drafts[field.name]}
                  disabled={archived}
                  onChange={(input) => setDrafts((prev) => ({ ...prev, [field.name]: input }))}
                />
              ))}
            </div>
          ))}
        </section>

        <aside className="stack">
          {archived && (
            <div className="banner quiet">
              <span className="i i-archive" aria-hidden="true"></span>
              <div className="body">
                <b>This report is archived.</b> Restore it to edit its fields.
              </div>
            </div>
          )}
          <div className="banner info">
            <span className="i i-info" aria-hidden="true"></span>
            <div className="body small-body">
              Edited values replace the source data and are kept on every regeneration. The preview
              and export do not show edited values yet.
            </div>
          </div>
        </aside>
      </div>
    </>
  );
}
