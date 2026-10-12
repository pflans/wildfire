import { Link, useParams, useSearchParams } from "react-router";
import { ApiStatus } from "./ApiStatus";
import { Placeholder } from "./Placeholder";

export function ReportsPage() {
  const [params] = useSearchParams();
  const q = params.get("q");
  return (
    <Placeholder title="Reports" aside={<ApiStatus />}>
      The reports list and dashboard go here: status scorecards, generations per day, and the
      reports table.
      {q && <> Search for “{q}” will work once the list is built.</>}
    </Placeholder>
  );
}

export function ReportEditPage() {
  const { id } = useParams();
  return (
    <Placeholder title="Edit report">
      The editor for report {id} goes here: editable fields, source values, and overrides.{" "}
      <Link to={`/reports/${id}`}>Back to the report</Link>
    </Placeholder>
  );
}

export function BatchesPage() {
  return (
    <Placeholder title="Batches">
      Batches and their progress go here: counts by status, failures, retry, and the summary sheet.
    </Placeholder>
  );
}

export function JobsPage() {
  return (
    <Placeholder title="Jobs">Queued, running, and recent background jobs go here.</Placeholder>
  );
}

export function NotFoundPage() {
  return (
    <>
      <div className="page-header">
        <h1>Page not found</h1>
      </div>
      <p>
        <Link to="/reports">Go to reports</Link>
      </p>
    </>
  );
}
