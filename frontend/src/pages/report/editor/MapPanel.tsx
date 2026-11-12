import { useState } from "react";
import { api, unwrap, type Schemas } from "../../../api/client";
import { errorMessage } from "../../../lib/format";

type Report = Schemas["ReportDetail"];
type MapSettings = Schemas["MapSettings"];
type Setting = "show_parcels" | "show_footprints" | "zoom";

// The zoom range and built-in default of mapping.py (MIN_ZOOM, MAX_ZOOM, DEFAULT_ZOOM).
const MIN_ZOOM = 15;
const MAX_ZOOM = 19;
const DEFAULT_ZOOM = 18;
const ZOOMS = Array.from({ length: MAX_ZOOM - MIN_ZOOM + 1 }, (_, i) => MIN_ZOOM + i);

const LAYERS: { name: "show_parcels" | "show_footprints"; label: string; layer: string }[] = [
  { name: "show_parcels", label: "Show parcels", layer: "Parcels" },
  { name: "show_footprints", label: "Show building footprints", layer: "Building footprints" },
];

/**
 * Reference map panel (#135): toggles the parcel and building footprint layers and sets the
 * satellite map's zoom. Each setting either overrides the default (the project's, else the
 * built-in one) or uses it. A preview of the map shows the saved settings (without the locations
 * of concern). `onUpdated` gets the new settings, which show in the report from the
 * next regeneration on.
 */
export function MapPanel({
  report,
  disabled,
  onUpdated,
}: {
  report: Report;
  disabled: boolean;
  onUpdated: (map: MapSettings, text: string) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // The settings the preview that failed to load was drawn with.
  const [failedPreview, setFailedPreview] = useState<string | null>(null);
  // The settings of the last preview that loaded. Until the current one loads, it shows as updating.
  const [loadedPreview, setLoadedPreview] = useState<string | null>(null);
  const { map } = report;
  const off = disabled || busy;
  const defaultName = report.project_id != null ? "project default" : "default";
  // Without a zoom override the effective zoom is the default.
  // The settings in the URL make the browser fetch a new preview whenever they change.
  const { show_parcels: parcels, show_footprints: footprints, zoom } = map.effective;
  const preview = `/api/v1/reports/${report.id}/map/image?parcels=${parcels}&footprints=${footprints}&zoom=${zoom}`;
  const failed = failedPreview === preview;
  const loading = !failed && loadedPreview !== preview;
  const defaultZoom = map.zoom === null ? map.effective.zoom : DEFAULT_ZOOM;

  async function update(body: Schemas["UpdateMapSettings"], text: string) {
    setBusy(true);
    setError(null);
    try {
      onUpdated(
        unwrap(
          await api.PUT("/api/v1/reports/{report_id}/map", {
            params: { path: { report_id: report.id } },
            body,
          }),
        ),
        `${text} Regenerate to update the report.`,
      );
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  /** Notes that `name` uses the default, or marks its override with a button that clears it. */
  function source(name: Setting, subject: string) {
    if (map[name] === null) return <div className="small muted">Uses the {defaultName}</div>;
    return (
      <div className="map-source small">
        <span className="tag override">Custom</span>
        <button
          type="button"
          className="btn text sm"
          disabled={off}
          aria-label={`Use ${defaultName} for ${subject.toLowerCase()}`}
          onClick={() => update({ [name]: null }, `${subject}: using the ${defaultName}.`)}
        >
          Use {defaultName}
        </button>
      </div>
    );
  }

  return (
    <section className="card map-panel" aria-labelledby="map-title" aria-busy={busy}>
      <div className="card-head">
        <h2 id="map-title">Reference map</h2>
      </div>
      <div className="card-body stack">
        {failed ? (
          <div className="field-error" role="alert">
            <span className="i xs i-error" aria-hidden="true"></span>
            The map preview could not be loaded.
          </div>
        ) : (
          <div className={`map-preview-frame${loading ? " loading" : ""}`} aria-busy={loading}>
            <img
              className="map-preview"
              src={preview}
              alt="Preview of the reference map"
              onLoad={() => setLoadedPreview(preview)}
              onError={() => setFailedPreview(preview)}
            />
            {loading && (
              <div className="map-preview-loading" aria-hidden="true">
                <span className="i i-sync spin"></span>
                Updating map…
              </div>
            )}
          </div>
        )}
        <div className="visually-hidden" aria-live="polite">
          {loading ? "Updating map" : ""}
        </div>
        {LAYERS.map(({ name, label, layer }) => (
          <div key={name}>
            <label className="check">
              <input
                type="checkbox"
                checked={map.effective[name]}
                disabled={off}
                onChange={(event) =>
                  update(
                    { [name]: event.target.checked },
                    `${layer} ${event.target.checked ? "shown" : "hidden"}.`,
                  )
                }
              />
              <span>{label}</span>
            </label>
            {source(name, layer)}
          </div>
        ))}
        <div>
          <label className="lbl" htmlFor="map-zoom">
            Zoom level
          </label>
          <select
            id="map-zoom"
            className="input"
            value={map.effective.zoom}
            disabled={off}
            onChange={(event) =>
              update({ zoom: Number(event.target.value) }, `Zoom set to ${event.target.value}.`)
            }
          >
            {ZOOMS.map((zoom) => (
              <option key={zoom} value={zoom}>
                {zoom === defaultZoom ? `${zoom} (${defaultName})` : zoom}
              </option>
            ))}
          </select>
          <div className="field-help">Each step up halves the area shown.</div>
          {source("zoom", "Zoom")}
        </div>
        {error && (
          <div className="field-error" role="alert">
            <span className="i xs i-error" aria-hidden="true"></span>
            {error}
          </div>
        )}
      </div>
    </section>
  );
}
