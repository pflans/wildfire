import { Fragment, useState, type ReactNode } from "react";
import type { Schemas } from "../../api/client";
import {
  componentLevel,
  formatScore,
  itemLevel,
  riskClass,
  totalLevel,
  type ScoreLevel,
} from "../../lib/format";
import { CollapsibleCard } from "./CollapsibleCard";

type Report = Schemas["ReportDetail"];

/** The score components, in the order the report shows them. */
const COMPONENTS = ["score_z1", "score_z2", "score_z3", "score_str", "score_acc"];

function asNumber(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

/** All of the report's scores at a glance. Collapsible; each report remembers its own state,
 * so render it with `key={report.id}`. */
export function ScoreSummary({ report }: { report: Report }) {
  const rating = typeof report.risk_rate === "string" ? report.risk_rate.trim() : "";
  const total = report.total_score ?? null;
  const ratingField = report.fields.risk_rate;
  const components = COMPONENTS.flatMap((name) => {
    const field = report.fields[name];
    if (!field) return [];
    // The PDF's item scores under this component, in report order.
    const items = Object.entries(report.fields)
      .filter(([, item]) => item.group === field.label)
      .map(([itemName, item]) => ({
        name: itemName,
        label: item.label,
        score: asNumber(item.value),
        max: item.max,
        inverted: item.inverted ?? false,
        edited: item.overridden,
      }));
    return [
      {
        name,
        label: field.label,
        score: asNumber(field.value),
        edited: field.overridden,
        // Without its own edit, the score follows its edited items.
        fromItems: !field.overridden && items.some((item) => item.edited),
        items,
      },
    ];
  });
  // Each component's items start collapsed.
  const [open, setOpen] = useState<ReadonlySet<string>>(new Set());
  function toggle(name: string) {
    const next = new Set(open);
    if (!next.delete(name)) next.add(name);
    setOpen(next);
  }
  const risk = rating ? <span className={`risk ${riskClass(rating) ?? ""}`}>{rating}</span> : null;

  return (
    <CollapsibleCard
      storageKey={`report-scores-collapsed:${report.id}`}
      id="scores-title"
      title="Scores"
      brief={
        <>
          {risk}
          <span>
            Total <b>{formatScore(total)}</b>
          </span>
        </>
      }
    >
      <dl className="score-grid">
        <ScoreTile
          label={ratingField?.label ?? "Rating"}
          edited={ratingField?.overridden}
          value={risk ?? "–"}
        />
        <ScoreTile label="Total score" value={formatScore(total)} level={totalLevel(total)} />
        {components.map((c) => (
          <Fragment key={c.name}>
            <ScoreTile
              label={
                c.items.length > 0 ? (
                  <button
                    type="button"
                    className="item-toggle"
                    aria-expanded={open.has(c.name)}
                    aria-label={`${c.label}: ${open.has(c.name) ? "hide" : "show"} ${c.items.length} items`}
                    onClick={() => toggle(c.name)}
                  >
                    <span className="i i-right xs" aria-hidden="true"></span>
                    {c.label}
                  </button>
                ) : (
                  c.label
                )
              }
              value={formatScore(c.score)}
              level={componentLevel(c.score)}
              edited={c.edited}
              tag={c.fromItems ? "Items edited" : undefined}
            />
            {open.has(c.name) &&
              c.items.map((item) => (
                <ScoreTile
                  key={item.name}
                  className="item"
                  label={item.label}
                  value={formatScore(item.score)}
                  level={itemLevel(item.score, item.max, item.inverted)}
                  edited={item.edited}
                />
              ))}
          </Fragment>
        ))}
      </dl>
    </CollapsibleCard>
  );
}

function ScoreTile({
  label,
  value,
  level = null,
  edited = false,
  tag,
  className,
}: {
  className?: string;
  label: ReactNode;
  /** An "Edited"-style tag for a value that changed without its own edit. */
  tag?: string;
  value: ReactNode;
  level?: ScoreLevel | null;
  edited?: boolean;
}) {
  return (
    <div className={`score-tile${className ? ` ${className}` : ""}`}>
      <dt>
        {label}
        {edited && <span className="tag override">Edited</span>}
        {tag && <span className="tag">{tag}</span>}
      </dt>
      <dd>
        <span className="n">{value}</span>
        {/* Always present, so the values line up. */}
        <span className={`score-level ${level?.tone ?? ""}`}>{level?.text}</span>
      </dd>
    </div>
  );
}
