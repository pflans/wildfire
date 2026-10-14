import { useEffect, useState } from "react";
import { Link } from "react-router";
import { api, unwrap, type Schemas } from "../../../api/client";
import { errorMessage, formatDateTime } from "../../../lib/format";
import { actorText } from "./events";
import { VersionDiff } from "./VersionDiff";

type Version = Schemas["ReportVersionSummary"];

const PER_PAGE = 100;

type Load =
  | { kind: "loading" }
  | { kind: "error"; message: string }
  | { kind: "ok"; versions: Version[]; total: number };

function Status({ version, current }: { version: Version; current: number | null }) {
  if (version.version === current) return <span className="tag blue">Current</span>;
  if (version.storage_path == null) return <span className="tag warn">No stored files</span>;
  return <span className="muted">Superseded</span>;
}

/** Every version of the report, newest first, each linking to its preview (#70). */
export function VersionsCard({ id, current }: { id: number; current: number | null }) {
  const [load, setLoad] = useState<Load>({ kind: "loading" });
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let cancelled = false;
    api
      .GET("/api/v1/reports/{report_id}/versions", {
        params: { path: { report_id: id }, query: { per_page: PER_PAGE, sort: "-version" } },
      })
      .then(unwrap)
      .then(
        (page) =>
          !cancelled && setLoad({ kind: "ok", versions: page.data, total: page.meta.total }),
        (error: unknown) => !cancelled && setLoad({ kind: "error", message: errorMessage(error) }),
      );
    return () => {
      cancelled = true;
    };
  }, [id, attempt]);

  return (
    <section className="card history" aria-labelledby="versions-title">
      <div className="card-head">
        <h2 id="versions-title">Versions</h2>
      </div>
      {load.kind === "loading" && (
        <div className="loadbar" role="progressbar" aria-label="Loading versions" />
      )}
      {load.kind === "error" && (
        <div className="card-body">
          <p className="small" role="alert">
            The versions could not be loaded. {load.message}{" "}
            <button type="button" className="btn text" onClick={() => setAttempt((n) => n + 1)}>
              Try again
            </button>
          </p>
        </div>
      )}
      {load.kind === "ok" && load.versions.length === 0 && (
        <div className="card-body">
          <p className="muted">No versions yet. Regenerate the report to create the first one.</p>
        </div>
      )}
      {load.kind === "ok" && load.versions.length > 0 && (
        <>
          <table className="tbl" aria-labelledby="versions-title">
            <thead>
              <tr>
                <th>Version</th>
                <th>Generated</th>
                <th>Requested by</th>
                <th>Status</th>
              </tr>
            </thead>
            <tbody>
              {load.versions.map((v) => (
                <tr key={v.version}>
                  <td>
                    <Link
                      className="addr"
                      to={
                        v.version === current
                          ? `/reports/${id}`
                          : `/reports/${id}?version=${v.version}`
                      }
                    >
                      Version {v.version}
                    </Link>
                  </td>
                  <td>{formatDateTime(v.generated_at ?? v.created_at)}</td>
                  <td>{actorText({ actor: v.requested_by })}</td>
                  <td>
                    <Status version={v} current={current} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {load.total > load.versions.length && (
            <div className="card-body">
              <p className="small muted">
                Showing the newest {load.versions.length} of {load.total} versions.
              </p>
            </div>
          )}
          {load.versions.length > 1 && (
            <VersionDiff id={id} versions={load.versions.map((v) => v.version)} />
          )}
        </>
      )}
    </section>
  );
}
