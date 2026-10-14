import { useEffect, useState } from "react";
import { api, unwrap, type Schemas } from "../../../api/client";
import { errorMessage, formatDateTime } from "../../../lib/format";
import { delta, reasonText, valueText } from "./compare";

type Comparison = Schemas["VersionComparison"];

/** Field-by-field comparison of two versions (wireframe 06). Key it by the pair, so a new pair
 * starts from loading. */
export function CompareCard({ id, from, to }: { id: number; from: number; to: number }) {
  const [state, setState] = useState<
    { kind: "loading" } | { kind: "error"; message: string } | { kind: "ok"; data: Comparison }
  >({ kind: "loading" });
  const [all, setAll] = useState(false);

  useEffect(() => {
    let cancelled = false;
    api
      .GET("/api/v1/reports/{report_id}/versions/compare", {
        params: { path: { report_id: id }, query: { from, to } },
      })
      .then(unwrap)
      .then(
        (data) => !cancelled && setState({ kind: "ok", data }),
        (error: unknown) => !cancelled && setState({ kind: "error", message: errorMessage(error) }),
      );
    return () => {
      cancelled = true;
    };
  }, [id, from, to]);

  const heading = (v: Comparison["from"] | undefined, n: number) =>
    `Version ${n}${v ? ` · ${formatDateTime(v.generated_at ?? v.created_at)}` : ""}`;
  const data = state.kind === "ok" ? state.data : undefined;
  const rows = data?.fields.filter((f) => all || f.changed) ?? [];

  return (
    <section className="card" aria-labelledby="compare-title">
      <div className="card-head">
        <h2 id="compare-title">
          Compare version {from} and version {to}
        </h2>
        <span className="spacer"></span>
        <div className="toggle" role="group" aria-label="Fields to show">
          <button
            type="button"
            className={all ? undefined : "on"}
            aria-pressed={!all}
            onClick={() => setAll(false)}
          >
            Changed fields
          </button>
          <button
            type="button"
            className={all ? "on" : undefined}
            aria-pressed={all}
            onClick={() => setAll(true)}
          >
            All fields
          </button>
        </div>
      </div>
      {state.kind === "loading" && (
        <div className="card-body" aria-busy="true">
          <div className="ph-line"></div>
        </div>
      )}
      {state.kind === "error" && (
        <div className="card-body">
          <p role="alert">The comparison could not be loaded. {state.message}</p>
        </div>
      )}
      {data && rows.length === 0 && (
        <div className="card-body">
          <p className="muted">No fields changed between these versions.</p>
        </div>
      )}
      {data && rows.length > 0 && (
        <table className="tbl diff">
          <thead>
            <tr>
              <th>Field</th>
              <th className="num">{heading(data.from, from)}</th>
              <th className="num">{heading(data.to, to)}</th>
              <th>Reason</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((change) => {
              const d = delta(change);
              return (
                <tr key={change.field}>
                  <td>{change.label}</td>
                  <td className={`num${change.changed ? " old" : ""}`}>{valueText(change.from)}</td>
                  <td className={`num${change.changed ? " new" : ""}`}>
                    {valueText(change.to)}
                    {d && <span className={`delta ${d.tone}`.trim()}>{d.text}</span>}
                  </td>
                  <td>
                    {change.reason === "edit" ? (
                      <span className="tag override">Edit</span>
                    ) : (
                      <span className="muted">{reasonText(change.reason)}</span>
                    )}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}
    </section>
  );
}
