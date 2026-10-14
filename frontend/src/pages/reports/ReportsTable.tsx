import { useEffect, useRef } from "react";
import { Link } from "react-router";
import type { Schemas } from "../../api/client";
import {
  addressOf,
  formatDateTime,
  formatScore,
  isStale,
  riskClass,
  statusLabel,
  textOrDash,
} from "../../lib/format";
import type { Selection } from "./useSelection";

type Report = Schemas["ReportSummary"];
type Counts = Schemas["ReportCounts"];

const COLUMNS: { field: string; label: string; num?: boolean }[] = [
  { field: "address", label: "Address" },
  { field: "parcel_id", label: "ParcelID" },
  { field: "building_id", label: "BuildingID" },
  { field: "risk_rate", label: "Risk rating" },
  { field: "total_score", label: "Score", num: true },
  { field: "status", label: "Status" },
  { field: "generated_at", label: "Last generated" },
];
const SORTABLE = new Set([
  "address",
  "parcel_id",
  "building_id",
  "total_score",
  "status",
  "generated_at",
]);

interface Props {
  rows: Report[] | undefined;
  counts: Counts | undefined;
  sort: string;
  perPage: number;
  selection: Selection;
  onSort: (field: string) => void;
  onRowAction: (report: Report) => void;
}

function RiskCell({ rating }: { rating: unknown }) {
  if (rating == null || rating === "") return <span className="muted">Not rated</span>;
  const cls = riskClass(rating);
  return cls ? <span className={`risk ${cls}`}>{String(rating)}</span> : <>{String(rating)}</>;
}

function SkeletonRows({ count }: { count: number }) {
  return Array.from({ length: Math.min(count, 8) }, (_, i) => (
    <tr key={i} data-testid="skeleton-row">
      <td>
        <input type="checkbox" disabled aria-label="Loading" />
      </td>
      {COLUMNS.map((c) => (
        <td key={c.field}>
          <div className="ph-line" style={{ width: c.field === "address" ? "70%" : "50%" }}></div>
        </td>
      ))}
      <td></td>
    </tr>
  ));
}

export function ReportsTable({
  rows,
  counts,
  sort,
  perPage,
  selection,
  onSort,
  onRowAction,
}: Props) {
  const headRef = useRef<HTMLInputElement>(null);
  const pageIds = rows?.map((r) => r.id) ?? [];
  const selectedOnPage = pageIds.filter((id) => selection.has(id)).length;
  const allOnPage = pageIds.length > 0 && selectedOnPage === pageIds.length;
  const partial = selectedOnPage > 0 && !allOnPage;

  useEffect(() => {
    if (headRef.current) headRef.current.indeterminate = partial;
  }, [partial]);

  const sortField = sort.replace(/^-/, "");
  const descending = sort.startsWith("-");

  return (
    <table className="tbl" aria-busy={rows === undefined}>
      <thead>
        <tr>
          <th style={{ width: 48 }}>
            <input
              ref={headRef}
              type="checkbox"
              aria-label="Select all reports on this page"
              checked={allOnPage}
              disabled={!rows?.length}
              onChange={() => selection.setMany(pageIds, !allOnPage)}
            />
          </th>
          {COLUMNS.map(({ field, label, num }) => {
            const sortable = SORTABLE.has(field);
            const sorted = sortable && sortField === field;
            return (
              <th
                key={field}
                className={`${num ? "num" : ""}${sorted ? ` sorted${descending ? "" : " asc"}` : ""}`.trim()}
                aria-sort={sorted ? (descending ? "descending" : "ascending") : undefined}
              >
                {sortable ? (
                  <button type="button" className="th-sort" onClick={() => onSort(field)}>
                    {label}
                  </button>
                ) : (
                  label
                )}
              </th>
            );
          })}
          <th></th>
        </tr>
      </thead>
      <tbody>
        {rows === undefined && <SkeletonRows count={perPage} />}
        {rows !== undefined && counts && (
          <tr className="totals">
            <td></td>
            <td>
              {counts.total.toLocaleString("en-US")} {counts.total === 1 ? "report" : "reports"}
            </td>
            <td></td>
            <td></td>
            <td></td>
            <td className="num">
              {counts.avg_total_score != null ? `avg ${formatScore(counts.avg_total_score)}` : ""}
            </td>
            <td></td>
            <td></td>
            <td></td>
          </tr>
        )}
        {rows?.map((report) => {
          const selected = selection.has(report.id);
          const address = addressOf(report.address) ?? `Report #${report.id}`;
          return (
            <tr key={report.id} className={selected ? "selected" : undefined}>
              <td>
                <input
                  type="checkbox"
                  aria-label={`Select ${address}`}
                  checked={selected}
                  onChange={() => selection.setMany([report.id], !selected)}
                />
              </td>
              <td>
                <Link className="addr" to={`/reports/${report.id}`}>
                  {address}
                </Link>
                {report.override_count > 0 && (
                  <>
                    {" "}
                    <span
                      className="tag override"
                      title={`${report.override_count} ${report.override_count === 1 ? "field" : "fields"} edited`}
                    >
                      {report.override_count} {report.override_count === 1 ? "edit" : "edits"}
                    </span>
                  </>
                )}
              </td>
              <td className={report.parcel_id == null ? "muted" : "mono"}>
                {textOrDash(report.parcel_id)}
              </td>
              <td className={report.building_id == null ? "muted" : "mono"}>
                {textOrDash(report.building_id)}
              </td>
              <td>
                <RiskCell rating={report.risk_rate} />
              </td>
              <td className={`num${report.total_score == null ? " muted" : ""}`}>
                {formatScore(report.total_score)}
              </td>
              <td>
                {isStale(report) ? (
                  <>
                    <span className="badge stale">Stale</span>
                    <span className="sub">
                      Ready · source changed {formatDateTime(report.source_synced_at)}
                    </span>
                  </>
                ) : (
                  <span className={`badge ${report.status}`}>{statusLabel(report.status)}</span>
                )}
                {report.status === "failed" && report.last_error && (
                  <span className="err" title={report.last_error}>
                    {report.last_error}
                  </span>
                )}
              </td>
              <td>
                {report.generated_at ? (
                  <>
                    {formatDateTime(report.generated_at)}
                    {report.current_version != null && (
                      <span className="sub">v{report.current_version}</span>
                    )}
                  </>
                ) : (
                  <span className="muted">Never</span>
                )}
              </td>
              <td className="actions">
                {(report.status === "failed" || report.status === "draft") && (
                  <button type="button" className="btn text sm" onClick={() => onRowAction(report)}>
                    {report.status === "failed" ? "Retry" : "Generate"}
                  </button>
                )}
              </td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}
