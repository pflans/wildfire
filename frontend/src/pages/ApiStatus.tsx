import { useEffect, useState } from "react";
import { ApiError, api, unwrap, type Schemas } from "../api/client";

type State =
  | { kind: "loading" }
  | { kind: "ok"; health: Schemas["Health"] }
  | { kind: "error"; title: string; message: string };

function describe(error: unknown): { title: string; message: string } {
  if (error instanceof ApiError) {
    return {
      title: "The API returned an error.",
      message: `${error.message} (HTTP ${error.status}).`,
    };
  }
  const reason = error instanceof Error ? error.message : String(error);
  return {
    title: "Cannot reach the API.",
    message: `${reason}. Check that the Flask server is running.`,
  };
}

/** Calls GET /api/v1/health, to show that the app reaches the backend through the typed client. */
export function ApiStatus() {
  const [state, setState] = useState<State>({ kind: "loading" });
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let cancelled = false;
    api
      .GET("/api/v1/health")
      .then(unwrap)
      .then(
        (health) => !cancelled && setState({ kind: "ok", health }),
        (error: unknown) => !cancelled && setState({ kind: "error", ...describe(error) }),
      );
    return () => {
      cancelled = true;
    };
  }, [attempt]);

  function retry() {
    setState({ kind: "loading" });
    setAttempt((n) => n + 1);
  }

  return (
    <section className="card" aria-labelledby="api-status-title">
      <div className="card-head">
        <h2 id="api-status-title">Backend</h2>
      </div>
      <div className="card-body" aria-live="polite">
        {state.kind === "loading" && <p className="muted">Checking the API…</p>}
        {state.kind === "ok" && (
          <div className="row">
            <span className="i i-check" style={{ color: "var(--ok)" }} aria-hidden="true"></span>
            <span>
              API connected
              {state.health.checks.database?.schema_version != null && (
                <span className="muted">
                  {" "}
                  · database schema v{state.health.checks.database.schema_version}
                </span>
              )}
            </span>
          </div>
        )}
        {state.kind === "error" && (
          <div className="banner bad" role="alert">
            <span className="i i-error" aria-hidden="true"></span>
            <div className="body">
              <b>{state.title}</b> {state.message}
            </div>
            <div className="acts">
              <button type="button" className="btn text" onClick={retry}>
                Try again
              </button>
            </div>
          </div>
        )}
      </div>
    </section>
  );
}
