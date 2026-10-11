import type { Schemas } from "../../api/client";
import { orderRiskRates } from "./listParams";

type Counts = Schemas["ReportCounts"];

interface Props {
  counts: Counts | undefined;
  active: string | null;
  onSelect: (rating: string | null) => void;
}

export function RiskBreakdown({ counts, active, onSelect }: Props) {
  const rates = counts ? orderRiskRates(counts.risk_rates) : [];
  const max = Math.max(1, ...rates.map((r) => r.count));
  return (
    <div className="overview-body">
      <div>
        <h3 style={{ marginBottom: "var(--s3)" }}>Risk rating</h3>
        {!counts && <div className="ph-line" style={{ width: "60%" }}></div>}
        {counts && rates.length === 0 && <p className="small muted">No reports to rate.</p>}
        {rates.map(({ risk_rate: rating, count }) => {
          const width = `${Math.max(2, (count / max) * 100)}%`;
          const bar = (
            <>
              <span>{rating ?? "Not rated"}</span>
              <span className="track">
                <span
                  className="fill"
                  style={{ display: "block", width, ...(rating == null ? NOT_RATED_FILL : {}) }}
                ></span>
              </span>
              <span className="v">{count}</span>
            </>
          );
          if (rating == null) {
            return (
              <div key="none" className="hbar muted">
                {bar}
              </div>
            );
          }
          const pressed = active != null && active.toLowerCase() === rating.toLowerCase();
          return (
            <button
              key={rating}
              type="button"
              className={`hbar${pressed ? " on" : ""}`}
              aria-pressed={pressed}
              aria-label={`${rating}: ${count} reports`}
              onClick={() => onSelect(pressed ? null : rating)}
            >
              {bar}
            </button>
          );
        })}
        <div className="small muted" style={{ marginTop: "var(--s2)" }}>
          Click a bar to filter the table.
        </div>
      </div>
    </div>
  );
}

const NOT_RATED_FILL = { background: "var(--line)" };
