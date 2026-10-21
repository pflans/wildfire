import { useId } from "react";

/** A field's provenance state, as the AI endpoints return it (db.FIELD_STATES). */
export type AIState = "ai" | "ai-edited-by-human" | "stale" | "human";

const BADGES: Record<Exclude<AIState, "human">, { label: string; tone: string; tip: string }> = {
  ai: { label: "AI", tone: "blue", tip: "Written by AI. No one has changed it." },
  "ai-edited-by-human": {
    label: "AI, edited",
    tone: "override",
    tip: "Written by AI, then edited by a person.",
  },
  stale: {
    label: "AI, stale",
    tone: "warn",
    tip: "Written by AI from older findings or scores. Run the AI again to update it.",
  },
};

/**
 * The AI indicator for an AI-written field: a tag with a tooltip on hover and focus. A field in
 * the `human` state (or an unknown one) has no badge.
 */
export function AIBadge({ state }: { state: string | null | undefined }) {
  const tipId = useId();
  const badge = state && state in BADGES ? BADGES[state as keyof typeof BADGES] : null;
  if (!badge) return null;
  return (
    <span className="ai-badge" tabIndex={0} aria-describedby={tipId}>
      <span className={`tag ${badge.tone}`}>{badge.label}</span>
      <span className="tooltip" role="tooltip" id={tipId}>
        {badge.tip}
      </span>
    </span>
  );
}
