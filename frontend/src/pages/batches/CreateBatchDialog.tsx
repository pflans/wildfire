import { useState } from "react";
import { useNavigate } from "react-router";
import { api, unwrap } from "../../api/client";
import { errorMessage } from "../../lib/format";
import { TEMPLATES, type Template } from "./templates";

interface Props {
  onClose: () => void;
}

/** Parse "101, 102 103" into objectids, or return an error message. */
function parseObjectids(text: string): number[] | string {
  const parts = text.split(/[\s,]+/).filter(Boolean);
  if (parts.length === 0) return "Enter at least one objectid.";
  const bad = parts.filter((p) => !/^-?\d+$/.test(p));
  if (bad.length > 0) return `Not an objectid: ${bad.slice(0, 3).join(", ")}`;
  const ids = parts.map(Number);
  if (new Set(ids).size !== ids.length) return "Objectids must be unique.";
  return ids;
}

/** Create a batch from a list of objectids, then open it. The API infers the profile. */
export function CreateBatchDialog({ onClose }: Props) {
  const navigate = useNavigate();
  const [name, setName] = useState("");
  const [objectids, setObjectids] = useState("");
  const [template, setTemplate] = useState<Template>("home");
  const [preparedFor, setPreparedFor] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit() {
    if (!name.trim()) {
      setError("Enter a batch name.");
      return;
    }
    const ids = parseObjectids(objectids);
    if (typeof ids === "string") {
      setError(ids);
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const batch = unwrap(
        await api.POST("/api/v1/batches", {
          body: {
            name: name.trim(),
            objectids: ids,
            template,
            ...(preparedFor.trim() && { prepared_for: preparedFor.trim() }),
          },
        }),
      );
      navigate(`/batches/${batch.id}`);
    } catch (e) {
      setError(errorMessage(e));
      setBusy(false);
    }
  }

  return (
    <div className="scrim" onClick={onClose}>
      <form
        className="modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby="create-batch-title"
        onClick={(event) => event.stopPropagation()}
        onKeyDown={(event) => event.key === "Escape" && onClose()}
        onSubmit={(event) => {
          event.preventDefault();
          void submit();
        }}
      >
        <h2 id="create-batch-title">New batch</h2>
        <div className="card-body">
          <div>
            <label className="lbl" htmlFor="batch-name">
              Name
            </label>
            <input
              id="batch-name"
              className="input"
              autoFocus
              maxLength={200}
              value={name}
              onChange={(event) => setName(event.target.value)}
            />
          </div>
          <div>
            <label className="lbl" htmlFor="batch-objectids">
              Objectids
            </label>
            <textarea
              id="batch-objectids"
              className="input"
              placeholder="101, 102, 103"
              value={objectids}
              onChange={(event) => setObjectids(event.target.value)}
            />
            <p className="field-help">
              Properties must already be synced. Separate with commas or spaces.
            </p>
          </div>
          <div>
            <label className="lbl" htmlFor="batch-template">
              Template
            </label>
            <select
              id="batch-template"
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
            <p className="field-help">Vacant land is a short report for lots without buildings.</p>
          </div>
          <div>
            <label className="lbl" htmlFor="batch-prepared-for">
              Prepared for
            </label>
            <input
              id="batch-prepared-for"
              className="input"
              maxLength={200}
              placeholder="Deer Crest Master Association"
              value={preparedFor}
              onChange={(event) => setPreparedFor(event.target.value)}
            />
            <p className="field-help">Optional. Shown on the vacant land cover.</p>
          </div>
          {error && (
            <p className="field-error" role="alert">
              <span className="i xs i-error" aria-hidden="true"></span>
              {error}
            </p>
          )}
        </div>
        <div className="modal-foot">
          <button type="button" className="btn text" onClick={onClose}>
            Cancel
          </button>
          <button type="submit" className="btn primary" disabled={busy}>
            Create batch
          </button>
        </div>
      </form>
    </div>
  );
}
