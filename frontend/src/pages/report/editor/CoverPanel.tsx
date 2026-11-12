import { useState, type ChangeEvent } from "react";
import { Link } from "react-router";
import { ApiError, api, unwrap, type Schemas } from "../../../api/client";
import { errorMessage } from "../../../lib/format";

type Report = Schemas["ReportDetail"];

// The upload checks of api/reports.py (COVER_FORMATS, COVER_MAX_BYTES), so most bad files fail early.
const COVER_TYPES = ["image/jpeg", "image/png"];
const COVER_MAX_MB = 10;

/** The 422 messages for the upload from `details.files.image` (api/reports.py, _read_cover). */
function uploadError(error: unknown): string {
  if (error instanceof ApiError && error.status === 422) {
    const files = error.details?.files as { image?: unknown } | undefined;
    if (Array.isArray(files?.image)) return files.image.join(" ");
  }
  return errorMessage(error);
}

/** The current version's Street View photo, or null when Street View had no imagery. */
function streetViewUrl(report: Report): string | null {
  const version = report.version && "version" in report.version ? report.version : null;
  if (version?.streetview_status !== "OK") return null;
  return version.assets.streetview_image ?? null;
}

/**
 * Cover image panel (#115): shows the selected cover and switches it between an uploaded photo
 * and Google Street View. `onUpdated` gets the report after a change, which shows in the report
 * from the next regeneration on.
 */
export function CoverPanel({
  report,
  disabled,
  onUpdated,
}: {
  report: Report;
  disabled: boolean;
  onUpdated: (report: Report, text: string) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const { source, upload_url: uploadUrl, photo } = report.cover;
  const streetView = streetViewUrl(report);
  const shown = source === "upload" ? uploadUrl : streetView;
  const off = disabled || busy;

  async function send(request: () => Promise<Report>, text: string, describe = errorMessage) {
    setBusy(true);
    setError(null);
    try {
      onUpdated(await request(), text);
    } catch (err) {
      setError(describe(err));
    } finally {
      setBusy(false);
    }
  }

  function upload(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;
    if (!COVER_TYPES.includes(file.type)) {
      setError("The image must be a JPEG or PNG file.");
      return;
    }
    if (file.size > COVER_MAX_MB * 1024 * 1024) {
      setError(`The image is larger than ${COVER_MAX_MB} MB.`);
      return;
    }
    void send(
      async () =>
        unwrap(
          await api.PUT("/api/v1/reports/{report_id}/cover/image", {
            params: { path: { report_id: report.id } },
            body: { image: "" },
            bodySerializer: () => {
              const form = new FormData();
              form.append("image", file);
              return form;
            },
          }),
        ),
      "Cover uploaded. Regenerate to update the report.",
      uploadError,
    );
  }

  function select(next: "streetview" | "upload") {
    void send(
      async () =>
        unwrap(
          await api.PUT("/api/v1/reports/{report_id}/cover", {
            params: { path: { report_id: report.id } },
            body: { source: next },
          }),
        ),
      next === "streetview"
        ? "Cover set to Google Street View. Regenerate to update the report."
        : "Cover set to the uploaded image. Regenerate to update the report.",
    );
  }

  return (
    <section className="card cover-panel" aria-labelledby="cover-title" aria-busy={busy}>
      <div className="card-head">
        <h2 id="cover-title">Cover image</h2>
      </div>
      <div className="card-body stack">
        {shown ? (
          <img className="cover-img" src={shown} alt="Selected cover image" />
        ) : (
          <div className="cover-img cover-empty muted small">No Street View imagery</div>
        )}
        <div className="small muted">
          {source === "streetview"
            ? "Google Street View"
            : photo
              ? "Photo from the property"
              : "Uploaded image"}
        </div>
        <div className="cover-acts">
          <label className={`btn sm${off ? " disabled" : ""}`}>
            <span className="i sm i-add" aria-hidden="true"></span>
            {uploadUrl && !photo ? "Replace image" : "Upload image"}
            <input
              type="file"
              className="visually-hidden"
              accept={COVER_TYPES.join(",")}
              disabled={off}
              onChange={upload}
            />
          </label>
          <button
            type="button"
            className="btn sm"
            disabled={off || source === "streetview" || !streetView}
            onClick={() => select("streetview")}
          >
            Use Google Street View
          </button>
          {source === "streetview" && uploadUrl && (
            <button
              type="button"
              className="btn sm"
              disabled={off}
              onClick={() => select("upload")}
            >
              {photo ? "Use the property photo" : "Use uploaded image"}
            </button>
          )}
          <Link className="btn sm" to={`/reports/${report.id}/photos`}>
            Choose from photos
          </Link>
        </div>
        {!streetView && (
          <div className="small muted">
            Google Street View has no imagery for this property. Upload an image for the cover.
          </div>
        )}
        {error && (
          <div className="field-error" role="alert">
            <span className="i xs i-error" aria-hidden="true"></span>
            {error}
          </div>
        )}
        <div className="small muted">JPEG or PNG, up to {COVER_MAX_MB} MB.</div>
      </div>
    </section>
  );
}
