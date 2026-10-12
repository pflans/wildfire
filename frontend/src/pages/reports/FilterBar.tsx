import { useEffect, useRef, useState, type ReactNode } from "react";
import type { Schemas } from "../../api/client";
import { statusLabel } from "../../lib/format";
import { ALL_STATUSES, type ListState, type Status } from "./listParams";

type Counts = Schemas["ReportCounts"];

const MENU_STATUSES = ALL_STATUSES.filter((s) => s !== "archived");
const DEFAULT_RATINGS = ["Low", "Moderate", "High", "Extreme"];

/** Close on Escape (focus returns to the trigger) and on a press outside `ref`. */
function useDismiss(open: boolean, onClose: () => void, ref: React.RefObject<HTMLElement | null>) {
  useEffect(() => {
    if (!open) return;
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") {
        onClose();
        ref.current?.querySelector<HTMLElement>("[data-trigger]")?.focus();
      }
    }
    function onPointerDown(event: MouseEvent) {
      if (ref.current && !ref.current.contains(event.target as Node)) onClose();
    }
    document.addEventListener("keydown", onKeyDown);
    document.addEventListener("mousedown", onPointerDown);
    return () => {
      document.removeEventListener("keydown", onKeyDown);
      document.removeEventListener("mousedown", onPointerDown);
    };
  }, [open, onClose, ref]);
}

interface ChipProps {
  label: ReactNode;
  icon?: string;
  active: boolean;
  clearLabel: string;
  onClear: () => void;
  /** Rendered under the chip while it is open. */
  children: (close: () => void) => ReactNode;
}

/** A filter chip that opens a menu or popover; with a value it shows a clear button. */
function MenuChip({ label, icon, active, clearLabel, onClear, children }: ChipProps) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  const close = () => setOpen(false);
  useDismiss(open, close, ref);
  return (
    <div className="menu-wrap" ref={ref}>
      <span className={`chip${active ? " on" : ""}`}>
        <button
          type="button"
          className="chip-btn"
          data-trigger
          aria-haspopup="true"
          aria-expanded={open}
          onClick={() => setOpen((o) => !o)}
        >
          {icon && <span className={`i ${icon}`} aria-hidden="true"></span>}
          {label}
          {!active && <span className="i i-drop" aria-hidden="true"></span>}
        </button>
        {active && (
          <button
            type="button"
            className="chip-btn chip-x"
            aria-label={clearLabel}
            onClick={onClear}
          >
            <span className="i i-close" aria-hidden="true"></span>
          </button>
        )}
      </span>
      {open && children(close)}
    </div>
  );
}

function ScorePopover({
  state,
  onApply,
  close,
}: {
  state: ListState;
  onApply: (min: number | null, max: number | null) => void;
  close: () => void;
}) {
  const [min, setMin] = useState(state.scoreMin == null ? "" : String(state.scoreMin));
  const [max, setMax] = useState(state.scoreMax == null ? "" : String(state.scoreMax));
  const toNumber = (v: string) =>
    v.trim() !== "" && Number.isFinite(Number(v)) ? Number(v) : null;
  return (
    <form
      className="popover"
      aria-label="Score range"
      onSubmit={(event) => {
        event.preventDefault();
        onApply(toNumber(min), toNumber(max));
        close();
      }}
    >
      <div className="row">
        <div>
          <label className="lbl" htmlFor="score-min">
            Min score
          </label>
          <input
            id="score-min"
            className="input"
            type="number"
            value={min}
            onChange={(e) => setMin(e.target.value)}
            style={{ width: 96 }}
          />
        </div>
        <div>
          <label className="lbl" htmlFor="score-max">
            Max score
          </label>
          <input
            id="score-max"
            className="input"
            type="number"
            value={max}
            onChange={(e) => setMax(e.target.value)}
            style={{ width: 96 }}
          />
        </div>
      </div>
      <div className="popover-foot">
        <button
          type="button"
          className="btn text sm"
          onClick={() => {
            onApply(null, null);
            close();
          }}
        >
          Clear
        </button>
        <button type="submit" className="btn primary sm">
          Apply
        </button>
      </div>
    </form>
  );
}

interface Props {
  state: ListState;
  counts: Counts | undefined;
  hasFilters: boolean;
  onStatuses: (statuses: Status[]) => void;
  onRisk: (risk: string | null) => void;
  onScore: (min: number | null, max: number | null) => void;
  onArchived: (archived: boolean) => void;
  onClear: () => void;
}

export function FilterBar({
  state,
  counts,
  hasFilters,
  onStatuses,
  onRisk,
  onScore,
  onArchived,
  onClear,
}: Props) {
  const ratings = counts
    ? counts.risk_rates.flatMap((r) => (r.risk_rate ? [r.risk_rate] : []))
    : DEFAULT_RATINGS;
  const scoreText =
    state.scoreMin != null && state.scoreMax != null
      ? `${state.scoreMin}–${state.scoreMax}`
      : state.scoreMin != null
        ? `≥ ${state.scoreMin}`
        : state.scoreMax != null
          ? `≤ ${state.scoreMax}`
          : null;

  return (
    <div className="toolbar" role="group" aria-label="Filters">
      <MenuChip
        label={
          state.statuses.length ? `Status: ${state.statuses.map(statusLabel).join(", ")}` : "Status"
        }
        active={state.statuses.length > 0}
        clearLabel="Clear status filter"
        onClear={() => onStatuses([])}
      >
        {(close) => (
          <div className="menu" role="menu" aria-label="Status">
            {MENU_STATUSES.map((status) => (
              <button
                key={status}
                type="button"
                role="menuitem"
                onClick={() => {
                  onStatuses([status]);
                  close();
                }}
              >
                {statusLabel(status)}
              </button>
            ))}
          </div>
        )}
      </MenuChip>
      <MenuChip
        label={state.risk ? `Risk rating: ${state.risk}` : "Risk rating"}
        active={state.risk != null}
        clearLabel="Clear risk rating filter"
        onClear={() => onRisk(null)}
      >
        {(close) => (
          <div className="menu" role="menu" aria-label="Risk rating">
            {ratings.map((rating) => (
              <button
                key={rating}
                type="button"
                role="menuitem"
                onClick={() => {
                  onRisk(rating);
                  close();
                }}
              >
                {rating}
              </button>
            ))}
          </div>
        )}
      </MenuChip>
      <MenuChip
        label={scoreText ? `Score: ${scoreText}` : "Score"}
        active={scoreText != null}
        clearLabel="Clear score filter"
        onClear={() => onScore(null, null)}
      >
        {(close) => <ScorePopover state={state} onApply={onScore} close={close} />}
      </MenuChip>
      <button
        type="button"
        className={`chip${state.archived ? " on" : ""}`}
        aria-pressed={state.archived}
        onClick={() => onArchived(!state.archived)}
      >
        Show archived
      </button>
      {hasFilters && (
        <button type="button" className="btn text sm" onClick={onClear}>
          Clear filters
        </button>
      )}
    </div>
  );
}
