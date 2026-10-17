import { useState, type ReactNode } from "react";

function readCollapsed(key: string): boolean {
  try {
    return localStorage.getItem(key) === "1";
  } catch {
    return false; // Storage is blocked; start expanded.
  }
}

function writeCollapsed(key: string, collapsed: boolean) {
  try {
    if (collapsed) localStorage.setItem(key, "1");
    else localStorage.removeItem(key);
  } catch {
    // Storage is blocked; the state lasts until the page closes.
  }
}

interface Props {
  /** Where the collapsed state is kept, e.g. "report-scores-collapsed:4". Render the card with
   * the same value as its `key`, so another report reads its own state. */
  storageKey: string;
  /** Id of the title, for aria-labelledby. */
  id: string;
  title: string;
  /** Shown in the header while collapsed. */
  brief?: ReactNode;
  className?: string;
  children: ReactNode;
}

/** A card whose body collapses under its title. The state is remembered in localStorage. */
export function CollapsibleCard({ storageKey, id, title, brief, className, children }: Props) {
  const [collapsed, setCollapsed] = useState(() => readCollapsed(storageKey));

  function toggle() {
    writeCollapsed(storageKey, !collapsed);
    setCollapsed(!collapsed);
  }

  return (
    <section className={`card${className ? ` ${className}` : ""}`} aria-labelledby={id}>
      <div className="card-head">
        <h2 id={id}>
          <button
            type="button"
            className="card-toggle"
            aria-expanded={!collapsed}
            aria-controls={`${id}-body`}
            onClick={toggle}
          >
            <span className="i i-right sm" aria-hidden="true"></span>
            {title}
          </button>
        </h2>
        {collapsed && brief && <span className="card-brief">{brief}</span>}
      </div>
      {!collapsed && (
        <div className="card-body" id={`${id}-body`}>
          {children}
        </div>
      )}
    </section>
  );
}
