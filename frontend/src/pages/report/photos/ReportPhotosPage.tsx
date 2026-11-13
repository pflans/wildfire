import { useEffect, useRef, useState } from "react";
import { Link, useParams } from "react-router";
import { ApiError, api, unwrap, type Schemas } from "../../../api/client";
import { addressOf, errorMessage } from "../../../lib/format";
import { ReportTabs } from "../ReportTabs";

type Report = Schemas["ReportDetail"];
type Photo = Schemas["Photo"];

type Load =
  | { kind: "loading" }
  | { kind: "not-found"; message: string }
  | { kind: "error"; message: string }
  // photos is null while they load: the report shows first, since fetching the photos from
  // ArcGIS before the first version takes a while.
  | { kind: "ok"; report: Report; photos: Photo[] | null };

// The layers the photos come from, in the order the API lists them (locations_of_concern.PHOTO_LAYERS).
const LAYERS = [
  { layer: "general_notes", title: "General notes" },
  { layer: "recommendations", title: "Recommendations" },
  { layer: "observations", title: "Observations" },
];

/** "Marker 3, photo 2": the photo's feature label and its number there (the key's last part). */
function photoName(photo: Photo): string {
  return `${photo.label}, photo ${photo.key.split("/").pop()}`;
}

/** What the report's cover is now, for the line above the photos. */
function coverText(report: Report, photos: Photo[] | null): string {
  const { source, photo } = report.cover;
  if (source !== "upload") return "Google Street View";
  if (!photo) return "An uploaded image";
  if (!photos) return "A photo";
  const match = photos.find((p) => p.key === photo);
  return match ? photoName(match) : "A photo from an earlier version";
}

/**
 * Report photos (#241): every photo the field crew took on the property, from the General
 * notes, Recommendations and Observations layers. One of them can be picked as the cover, the
 * only photo on the report's front page; it shows from the next regeneration on. Before the
 * first generation, they come from ArcGIS, stored on the first visit; Refresh fetches them again.
 */
export function ReportPhotosPage() {
  const id = Number(useParams().id);
  const [load, setLoad] = useState<Load>({ kind: "loading" });
  const [attempt, setAttempt] = useState(0);
  const [busy, setBusy] = useState<string | null>(null);
  const [notice, setNotice] = useState<{ text: string; error?: boolean } | null>(null);
  // Set by Refresh: the next load fetches the photos from ArcGIS again.
  const refreshNext = useRef(false);

  useEffect(() => {
    let cancelled = false;
    const path = { params: { path: { report_id: id } } };
    const refresh = refreshNext.current;
    refreshNext.current = false;
    const report = api.GET("/api/v1/reports/{report_id}", path).then(unwrap);
    // Show the page while the photos load, unless they are already in.
    report.then(
      (report) =>
        !cancelled &&
        setLoad((prev) =>
          prev.kind === "ok" && prev.photos ? prev : { kind: "ok", report, photos: null },
        ),
      () => {},
    );
    Promise.all([
      report,
      api
        .GET("/api/v1/reports/{report_id}/photos", {
          params: { path: { report_id: id }, query: refresh ? { refresh } : {} },
        })
        .then(unwrap),
    ]).then(
      ([report, list]) => !cancelled && setLoad({ kind: "ok", report, photos: list.photos }),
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
      <div aria-busy="true" aria-label="Loading photos">
        <div className="page-header">
          <div className="ph-line" style={{ width: 320, height: 20 }}></div>
        </div>
        <section className="card">
          <div className="card-body stack editor-loading">
            <div className="ph-line"></div>
            <div className="ph-line" style={{ width: "70%" }}></div>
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
          <b>The photos could not be loaded.</b> {load.message}
        </div>
        <div className="acts">
          <button type="button" className="btn text" onClick={() => setAttempt((n) => n + 1)}>
            Try again
          </button>
        </div>
      </div>
    );
  }

  const { report, photos } = load;
  const title = addressOf(report.address) ?? `Report ${report.id}`;
  const archived = report.status === "archived";
  const current = report.cover.source === "upload" ? report.cover.photo : null;

  async function choose(photo: Photo) {
    setBusy(photo.key);
    setNotice(null);
    try {
      const updated = unwrap(
        await api.PUT("/api/v1/reports/{report_id}/cover/photo", {
          params: { path: { report_id: id } },
          body: { photo: photo.key },
        }),
      );
      setLoad({ kind: "ok", report: updated, photos: photos ?? [] });
      setNotice({ text: `Cover set to ${photoName(photo)}. Regenerate to update the report.` });
    } catch (error) {
      setNotice({ text: errorMessage(error), error: true });
    } finally {
      setBusy(null);
    }
  }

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
      <ReportTabs id={id} edits={report.override_count} />

      <div className="photos-intro">
        <p>
          Pick the photo for the front page of the report. The cover changes from the next
          regeneration on.
        </p>
        <p className="small muted">Current cover: {coverText(report, photos)}</p>
        {report.current_version == null && photos !== null && (
          <p className="small muted">
            Not generated yet: these photos were fetched from ArcGIS and are kept until you refresh.{" "}
            <button
              type="button"
              className="btn text sm"
              onClick={() => {
                refreshNext.current = true;
                setNotice(null);
                setLoad({ kind: "ok", report, photos: null });
                setAttempt((n) => n + 1);
              }}
            >
              Refresh from ArcGIS
            </button>
          </p>
        )}
        {notice && (
          <div
            className={notice.error ? "field-error" : "small"}
            role={notice.error ? "alert" : "status"}
          >
            {notice.error && <span className="i xs i-error" aria-hidden="true"></span>}
            {notice.text}
          </div>
        )}
      </div>

      {photos === null ? (
        <section className="card photos-loading" aria-busy="true">
          <div className="loadbar" aria-hidden="true"></div>
          <div className="card-body" role="status">
            <span className="i i-sync spin" aria-hidden="true"></span>
            {report.current_version == null ? (
              <span>
                <b>Fetching the photos from ArcGIS…</b>
                <br />
                <span className="small muted">
                  The report has not been generated yet, so this can take up to a minute.
                </span>
              </span>
            ) : (
              <b>Loading photos…</b>
            )}
          </div>
        </section>
      ) : photos.length === 0 ? (
        <section className="card empty">
          <h2>No photos</h2>
          <p className="muted">
            {report.current_version == null ? "ArcGIS has" : "The current version has"} no photos in
            the General notes, Recommendations or Observations layers.
          </p>
        </section>
      ) : (
        LAYERS.map(({ layer, title: heading }) => {
          const shown = photos.filter((p) => p.layer === layer);
          return (
            <section key={layer} className="card photos" aria-labelledby={`photos-${layer}`}>
              <div className="card-head">
                <h2 id={`photos-${layer}`}>{heading}</h2>
                <span className="small muted">{shown.length}</span>
              </div>
              <div className="card-body">
                {shown.length === 0 ? (
                  <p className="small muted">No photos in this layer.</p>
                ) : (
                  <ul className="photo-grid">
                    {shown.map((photo) => (
                      <li
                        key={photo.key}
                        className={photo.key === current ? "photo selected" : "photo"}
                      >
                        {photo.url && (
                          <a href={photo.url} target="_blank" rel="noreferrer">
                            <img src={photo.url} alt={photoName(photo)} loading="lazy" />
                          </a>
                        )}
                        <div className="photo-label">
                          <b>{photoName(photo)}</b>
                          {photo.key === current && <span className="tag blue">Cover</span>}
                        </div>
                        {photo.caption && (
                          <p className="small muted photo-caption" title={photo.caption}>
                            {photo.caption}
                          </p>
                        )}
                        {photo.key !== current && (
                          <button
                            type="button"
                            className="btn sm"
                            disabled={archived || busy !== null}
                            aria-label={`Use ${photoName(photo)} as the cover`}
                            onClick={() => void choose(photo)}
                          >
                            Use as cover
                          </button>
                        )}
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            </section>
          );
        })
      )}
    </>
  );
}
