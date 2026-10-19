import { useState } from "react";
import { api, unwrap, type Schemas } from "../../api/client";
import { errorMessage } from "../../lib/format";
import { TEMPLATES, type Template } from "./templates";

type Batch = Schemas["Batch"];

interface Props {
  batch: Batch;
  onSaved: (batch: Batch) => void;
}

/** The batch's report template and Prepared for. Reports render on read, so a change shows in
 * the next preview or export without regenerating. */
export function BatchSettings({ batch, onSaved }: Props) {
  const [template, setTemplate] = useState(batch.template as Template);
  const [preparedFor, setPreparedFor] = useState(batch.prepared_for ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const changes = {
    ...(template !== batch.template && { template }),
    ...(preparedFor.trim() !== (batch.prepared_for ?? "") && {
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
          await api.PATCH("/api/v1/batches/{batch_id}", {
            params: { path: { batch_id: batch.id } },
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
            <label className="lbl" htmlFor="batch-settings-template">
              Template
            </label>
            <select
              id="batch-settings-template"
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
            <label className="lbl" htmlFor="batch-settings-prepared-for">
              Prepared for
            </label>
            <input
              id="batch-settings-prepared-for"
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
