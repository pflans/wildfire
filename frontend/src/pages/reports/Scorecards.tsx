import type { Schemas } from "../../api/client";
import type { ListState, Status } from "./listParams";

type Counts = Schemas["ReportCounts"];

interface Card {
  key: string;
  label: string;
  icon?: string;
  iconColor?: string;
  statuses: Status[];
}

const CARDS: Card[] = [
  { key: "all", label: "All reports", statuses: [] },
  { key: "ready", label: "Ready", icon: "i-check", iconColor: "var(--ok)", statuses: ["ready"] },
  {
    key: "failed",
    label: "Failed",
    icon: "i-error",
    iconColor: "var(--bad)",
    statuses: ["failed"],
  },
  {
    key: "progress",
    label: "In progress",
    icon: "i-sync",
    iconColor: "var(--info)",
    statuses: ["queued", "generating"],
  },
];

function sameStatuses(a: readonly string[], b: readonly string[]): boolean {
  return a.length === b.length && a.every((s) => b.includes(s));
}

function count(counts: Counts, statuses: Status[]): number {
  return statuses.reduce((sum, s) => sum + (counts.statuses[s] ?? 0), 0);
}

interface Props {
  counts: Counts | undefined;
  state: ListState;
  projectName: string | null;
  onSelect: (statuses: Status[]) => void;
}

/** Status scorecards. Each one is a filter button; the active one is pressed. */
export function Scorecards({ counts, state, projectName, onSelect }: Props) {
  // The all card counts what the table would show without a status filter.
  const all = counts
    ? state.statuses.length === 0
      ? counts.total
      : count(counts, ["draft", "queued", "generating", "ready", "failed"])
    : 0;

  return (
    <div className="scorecards" role="group" aria-label="Filter by status">
      {CARDS.map((card) => {
        const pressed = sameStatuses(card.statuses, state.statuses);
        const n = !counts ? null : card.key === "all" ? all : count(counts, card.statuses);
        const sub =
          card.key === "all"
            ? projectName
              ? `in ${projectName}`
              : "across all projects"
            : card.key === "ready"
              ? counts && all > 0
                ? `${Math.round(((n ?? 0) / all) * 100)}% of reports`
                : "of reports"
              : card.key === "failed"
                ? "last job failed"
                : "queued or generating";
        return (
          <button
            key={card.key}
            type="button"
            className={`scorecard${pressed ? " on" : ""}`}
            aria-pressed={pressed}
            onClick={() => onSelect(pressed ? [] : card.statuses)}
          >
            <span className="k">
              {card.icon && (
                <span
                  className={`i ${card.icon}`}
                  style={{ color: card.iconColor }}
                  aria-hidden="true"
                ></span>
              )}
              {card.label}
            </span>
            <span className="n">
              {n == null ? (
                <span className="ph-line" style={{ display: "block", width: 48 }}></span>
              ) : (
                n.toLocaleString("en-US")
              )}
            </span>
            <span className="d">{sub}</span>
          </button>
        );
      })}
    </div>
  );
}
