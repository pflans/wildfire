import { useState } from "react";
import { api, unwrap, type Schemas } from "../../api/client";
import { errorMessage } from "../../lib/format";
import { TEMPLATES, type Template } from "./templates";

type Project = Schemas["Project"];

interface Props {
  project: Project;
  onSaved: (project: Project) => void;
}

/** The project's report template and Prepared for. Reports render on read, so a change shows in
 * the next preview or export without regenerating. */
export function ProjectSettings({ project, onSaved }: Props) {
  const [template, setTemplate] = useState(project.template as Template);
  const [preparedFor, setPreparedFor] = useState(project.prepared_for ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const changes = {
    ...(template !== project.template && { template }),
    ...(preparedFor.trim() !== (project.prepared_for ?? "") && {
      prepared_for: preparedFor.trim() || null,
    }),
  };
  const dirty = Object.keys(changes).length > 0;

  async function save() {
    setBusy(true);
    setError(null);
    try {
      onSaved(
        unwrap(
          await api.PATCH("/api/v1/projects/{project_id}", {
            params: { path: { project_id: project.id } },
            body: changes,
          }),
        ),
      );
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <form
      className="card"
      style={{ marginBottom: "var(--s5)" }}
      aria-label="Report settings"
      onSubmit={(event) => {
        event.preventDefault();
        void save();
      }}
    >
      <div className="card-head">
        <h2>Report settings</h2>
      </div>
      <div className="card-body">
        <div className="row" style={{ alignItems: "flex-start" }}>
          <div style={{ flex: 1 }}>
            <label className="lbl" htmlFor="project-settings-template">
              Template
            </label>
            <select
              id="project-settings-template"
              className="input"
              value={template}
              onChange={(event) => setTemplate(event.target.value as Template)}
            >
              {TEMPLATES.map((t) => (
                <option key={t.value} value={t.value}>
                  {t.label}
                </option>
              ))}
            </select>
          </div>
          <div style={{ flex: 2 }}>
            <label className="lbl" htmlFor="project-settings-prepared-for">
              Prepared for
            </label>
            <input
              id="project-settings-prepared-for"
              className="input"
              maxLength={200}
              placeholder="Deer Crest Master Association"
              value={preparedFor}
              onChange={(event) => setPreparedFor(event.target.value)}
            />
          </div>
        </div>
        <p className="field-help">
          Previews, exports and existing versions use the new settings right away. Prepared for
          shows on the vacant land cover.
        </p>
        {error && (
          <p className="field-error" role="alert">
            <span className="i xs i-error" aria-hidden="true"></span>
            {error}
          </p>
        )}
      </div>
      <div className="card-foot">
        <button type="submit" className="btn primary" disabled={busy || !dirty}>
          Save
        </button>
      </div>
    </form>
  );
}
