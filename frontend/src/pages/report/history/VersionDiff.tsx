import { useEffect, useState } from "react";
import { api, unwrap, type Schemas } from "../../../api/client";
import { errorMessage } from "../../../lib/format";
import { display } from "../editor/fields";

type Diff = Schemas["VersionDiff"];

/** The last answer, for the `key` pair of versions it was asked for. */
type Result = { key: string } & ({ kind: "error"; message: string } | { kind: "ok"; diff: Diff });

function VersionSelect(props: {
  label: string;
  value: number;
  versions: number[];
  onChange: (version: number) => void;
}) {
  return (
    <label className="diff-pick">
      <span className="small muted">{props.label}</span>
      <select
        className="input"
        value={props.value}
        onChange={(event) => props.onChange(Number(event.target.value))}
      >
        {props.versions.map((v) => (
          <option key={v} value={v}>
            Version {v}
          </option>
        ))}
      </select>
    </label>
  );
}

/** Pick two versions and show the fields and scores that differ (#71). `versions` is newest
 * first and has at least two entries. */
export function VersionDiff({ id, versions }: { id: number; versions: number[] }) {
  const [from, setFrom] = useState(versions[1]!);
  const [to, setTo] = useState(versions[0]!);
  const [result, setResult] = useState<Result | null>(null);
  const key = `${from}-${to}`;
  const load = result?.key === key ? result : { kind: "loading" as const };

  useEffect(() => {
    let cancelled = false;
    api
      .GET("/api/v1/reports/{report_id}/versions/diff", {
        params: { path: { report_id: id }, query: { from, to } },
      })
      .then(unwrap)
      .then(
        (diff) => !cancelled && setResult({ key, kind: "ok", diff }),
        (error: unknown) =>
          !cancelled && setResult({ key, kind: "error", message: errorMessage(error) }),
      );
    return () => {
      cancelled = true;
    };
  }, [id, from, to, key]);

  return (
    <section className="version-diff" aria-labelledby="diff-title">
      <div className="card-body diff-head">
        <h3 id="diff-title">Compare versions</h3>
        <VersionSelect label="From" value={from} versions={versions} onChange={setFrom} />
        <VersionSelect label="To" value={to} versions={versions} onChange={setTo} />
      </div>
      {load.kind === "loading" && (
        <div className="loadbar" role="progressbar" aria-label="Loading comparison" />
      )}
      {load.kind === "error" && (
        <div className="card-body">
          <p className="small" role="alert">
            The comparison could not be loaded. {load.message}
          </p>
        </div>
      )}
      {load.kind === "ok" && load.diff.changes.length === 0 && (
        <div className="card-body">
          <p className="muted">
            {from === to
              ? "Pick two different versions."
              : `No fields or scores changed between version ${from} and version ${to}.`}
          </p>
        </div>
      )}
      {load.kind === "ok" && load.diff.changes.length > 0 && (
        <table className="tbl" aria-label={`Changes from version ${from} to version ${to}`}>
          <thead>
            <tr>
              <th>Field</th>
              <th>Version {from}</th>
              <th>Version {to}</th>
            </tr>
          </thead>
          <tbody>
            {load.diff.changes.map((c) => (
              <tr key={c.field}>
                <td>{c.label}</td>
                <td>{display(c.before)}</td>
                <td>{display(c.after)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}
