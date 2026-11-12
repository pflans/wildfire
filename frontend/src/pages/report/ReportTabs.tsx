import { NavLink } from "react-router";

/** The report pages' tabs (wireframes 02, 03 and 06). */
export function ReportTabs({ id, edits }: { id: number; edits: number }) {
  const tab = ({ isActive }: { isActive: boolean }) => (isActive ? "active" : undefined);
  return (
    <nav className="tabs" aria-label="Report">
      <NavLink to={`/reports/${id}`} end className={tab}>
        Preview
      </NavLink>
      <NavLink to={`/reports/${id}/edit`} className={tab}>
        Edit fields
        {edits > 0 && <span className="tag override">{edits}</span>}
      </NavLink>
      <NavLink to={`/reports/${id}/photos`} className={tab}>
        Photos
      </NavLink>
      <NavLink to={`/reports/${id}/history`} className={tab}>
        History
      </NavLink>
    </nav>
  );
}
