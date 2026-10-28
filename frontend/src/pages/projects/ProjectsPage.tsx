import { useEffect, useState } from "react";
import { Link } from "react-router";
import { api, unwrap, type Schemas } from "../../api/client";
import { errorMessage, formatDateTime } from "../../lib/format";
import { ProjectBar } from "./ProjectBar";
import { CreateProjectDialog } from "./CreateProjectDialog";
import { NEW_PROJECT_ENABLED } from "./flags";

type Project = Schemas["Project"];

const PROFILES: Record<string, string> = { default: "Default", eagle_cove: "Eagle Cove" };

/** Every project, newest first, with its status counts. Each row opens the project progress page. */
export function ProjectsPage() {
  const [projects, setProjects] = useState<Project[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [reload, setReload] = useState(0);
  const [creating, setCreating] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    api
      .GET("/api/v1/projects", {
        params: { query: { per_page: 100, sort: "-created_at" } },
        signal: controller.signal,
      })
      .then(unwrap)
      .then(
        (page) => {
          setProjects(page.data);
          setError(null);
        },
        (e: unknown) => {
          if (!controller.signal.aborted) setError(errorMessage(e));
        },
      );
    return () => controller.abort();
  }, [reload]);

  return (
    <>
      <div className="page-header">
        <h1>Projects</h1>
        <span className="spacer"></span>
        <button
          type="button"
          className="btn primary"
          disabled={!NEW_PROJECT_ENABLED}
          title={NEW_PROJECT_ENABLED ? undefined : "Not available yet"}
          onClick={() => setCreating(true)}
        >
          <span className="i i-add sm" aria-hidden="true"></span>New project
        </button>
      </div>
      {error && (
        <div className="banner bad" role="alert">
          <span className="i i-error" aria-hidden="true"></span>
          <div className="body">
            <b>Could not load projects.</b> {error}
          </div>
          <div className="acts">
            <button type="button" className="btn text" onClick={() => setReload((n) => n + 1)}>
              Try again
            </button>
          </div>
        </div>
      )}
      {projects?.length === 0 && (
        <section className="card">
          <div className="card-body empty">
            <h2>No projects yet</h2>
            <p className="muted">
              {NEW_PROJECT_ENABLED
                ? "Use New project to import the Eagle Cove layer or choose properties."
                : "The Eagle Mountain and Deer Crest projects appear here once the app starts."}
            </p>
          </div>
        </section>
      )}
      {projects == null && !error && (
        <div className="loadbar" role="progressbar" aria-label="Loading" />
      )}
      {projects != null && projects.length > 0 && (
        <section className="card">
          <table className="tbl">
            <thead>
              <tr>
                <th>Project</th>
                <th>Profile</th>
                <th className="num">Reports</th>
                <th>Progress</th>
                <th className="sorted">Created</th>
              </tr>
            </thead>
            <tbody>
              {projects.map((b) => (
                <tr key={b.id}>
                  <td>
                    <Link className="addr" to={`/projects/${b.id}`}>
                      {b.name}
                    </Link>
                  </td>
                  <td>{PROFILES[b.profile] ?? b.profile}</td>
                  <td className="num">{b.report_count}</td>
                  <td style={{ minWidth: 200 }}>
                    <ProjectBar counts={b.counts} total={b.report_count} />
                    <span className="sub" style={{ marginTop: 4 }}>
                      {b.counts.ready ?? 0} ready
                      {(b.counts.failed ?? 0) > 0 && <>, {b.counts.failed} failed</>}
                      {(b.counts.queued ?? 0) + (b.counts.generating ?? 0) > 0 && (
                        <>, {(b.counts.queued ?? 0) + (b.counts.generating ?? 0)} in progress</>
                      )}
                    </span>
                  </td>
                  <td>{formatDateTime(b.created_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      )}
      {creating && <CreateProjectDialog onClose={() => setCreating(false)} />}
    </>
  );
}
