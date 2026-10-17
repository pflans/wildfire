import type { ReactNode } from "react";
import type { Schemas } from "../../api/client";
import {
  componentLevel,
  formatScore,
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
    return [{ name, label: field.label, score: asNumber(field.value), edited: field.overridden }];
  });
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
          <ScoreTile
            key={c.name}
            label={c.label}
            value={formatScore(c.score)}
            level={componentLevel(c.score)}
            edited={c.edited}
          />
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
}: {
  label: string;
  value: ReactNode;
  level?: ScoreLevel | null;
  edited?: boolean;
}) {
  return (
    <div className="score-tile">
      <dt>
        {label}
        {edited && <span className="tag override">Edited</span>}
      </dt>
      <dd>
        <span className="n">{value}</span>
        {/* Always present, so the values line up. */}
        <span className={`score-level ${level?.tone ?? ""}`}>{level?.text}</span>
      </dd>
    </div>
  );
}
