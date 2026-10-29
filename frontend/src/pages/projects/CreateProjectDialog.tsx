import { useState } from "react";
import { useNavigate } from "react-router";
import { api, unwrap, type Schemas } from "../../api/client";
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

type Source = "objectids" | "layer";
type Layers = Schemas["ArcgisLayer"][] | "loading" | { error: string };

/** Create a project from a list of objectids or by importing an ArcGIS org layer, then open it.
 * The API infers the profile. */
export function CreateProjectDialog({ onClose }: Props) {
  const navigate = useNavigate();
  const [name, setName] = useState("");
  const [source, setSource] = useState<Source>("objectids");
  const [objectids, setObjectids] = useState("");
  const [layers, setLayers] = useState<Layers | null>(null);
  const [layerUrl, setLayerUrl] = useState("");
  const [template, setTemplate] = useState<Template>("home");
  const [preparedFor, setPreparedFor] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const layerError =
    typeof layers === "object" && layers && "error" in layers ? layers.error : null;

  async function loadLayers() {
    setLayers("loading");
    try {
      const all = unwrap(await api.GET("/api/v1/arcgis/layers")).data;
      const compatible = all.filter((layer) => layer.compatible);
      setLayers(compatible);
      setLayerUrl(compatible[0]?.url ?? "");
    } catch (e) {
      setLayers({ error: errorMessage(e) });
    }
  }

  function chooseSource(next: Source) {
    setSource(next);
    setError(null);
    if (next === "layer" && (layers === null || layerError)) void loadLayers();
  }

  async function submit() {
    if (!name.trim()) {
      setError("Enter a project name.");
      return;
    }
    let selection: { objectids: number[] } | { source: string };
    if (source === "layer") {
      if (!layerUrl) {
        setError("Choose a layer to import.");
        return;
      }
      selection = { source: layerUrl };
    } else {
      const ids = parseObjectids(objectids);
      if (typeof ids === "string") {
        setError(ids);
        return;
      }
      selection = { objectids: ids };
    }
    setBusy(true);
    setError(null);
    try {
      const project = unwrap(
        await api.POST("/api/v1/projects", {
          body: {
            name: name.trim(),
            ...selection,
            template,
            ...(preparedFor.trim() && { prepared_for: preparedFor.trim() }),
          },
        }),
      );
      navigate(`/projects/${project.id}`);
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
        aria-labelledby="create-project-title"
        onClick={(event) => event.stopPropagation()}
        onKeyDown={(event) => event.key === "Escape" && onClose()}
        onSubmit={(event) => {
          event.preventDefault();
          void submit();
        }}
      >
        <h2 id="create-project-title">New project</h2>
        <div className="card-body">
          <div>
            <label className="lbl" htmlFor="project-name">
              Name
            </label>
            <input
              id="project-name"
              className="input"
              autoFocus
              maxLength={200}
              value={name}
              onChange={(event) => setName(event.target.value)}
            />
          </div>
          <fieldset className="source-choice">
            <legend className="lbl">Properties</legend>
            <label className="check">
              <input
                type="radio"
                name="project-source"
                checked={source === "objectids"}
                onChange={() => chooseSource("objectids")}
              />
              Choose properties by objectid
            </label>
            <label className="check">
              <input
                type="radio"
                name="project-source"
                checked={source === "layer"}
                onChange={() => chooseSource("layer")}
              />
              Import an ArcGIS layer
            </label>
          </fieldset>
          {source === "objectids" ? (
            <div>
              <label className="lbl" htmlFor="project-objectids">
                Objectids
              </label>
              <textarea
                id="project-objectids"
                className="input"
                placeholder="101, 102, 103"
                value={objectids}
                onChange={(event) => setObjectids(event.target.value)}
              />
              <p className="field-help">
                Properties must already be synced. Separate with commas or spaces.
              </p>
            </div>
          ) : (
            <div>
              <label className="lbl" htmlFor="project-layer">
                Layer
              </label>
              <select
                id="project-layer"
                className="input"
                disabled={!Array.isArray(layers) || layers.length === 0}
                value={layerUrl}
                onChange={(event) => setLayerUrl(event.target.value)}
              >
                {layers === "loading" && <option value="">Loading layers…</option>}
                {Array.isArray(layers) && layers.length === 0 && (
                  <option value="">No compatible layers</option>
                )}
                {Array.isArray(layers) &&
                  layers.map((layer) => (
                    <option key={layer.url} value={layer.url}>
                      {layer.service} / {layer.name}
                    </option>
                  ))}
              </select>
              {layerError ? (
                <p className="field-error">
                  {layerError}{" "}
                  <button type="button" className="btn text" onClick={() => void loadLayers()}>
                    Retry
                  </button>
                </p>
              ) : (
                <p className="field-help">
                  Point layers in the ArcGIS org with the Eagle Cove HA fields (ParcelID,
                  UTAddPtID). The project imports every feature.
                </p>
              )}
            </div>
          )}
          <div>
            <label className="lbl" htmlFor="project-template">
              Template
            </label>
            <select
              id="project-template"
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
            <label className="lbl" htmlFor="project-prepared-for">
              Prepared for
            </label>
            <input
              id="project-prepared-for"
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
            Create project
          </button>
        </div>
      </form>
    </div>
  );
}
