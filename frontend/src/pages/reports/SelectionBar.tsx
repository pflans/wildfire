import { useState } from "react";

export const BULK_LIMIT = 1000;

interface Props {
  selected: number;
  /** Reports matching the filters. */
  matching: number;
  selectingAll: boolean;
  busy: boolean;
  onSelectAll: () => void;
  onRegenerate: (resync: boolean) => void;
  /** Open the batch AI summary dialog for the selection. */
  onAISummaries: () => void;
  onClear: () => void;
}

export function SelectionBar({
  selected,
  matching,
  selectingAll,
  busy,
  onSelectAll,
  onRegenerate,
  onAISummaries,
  onClear,
}: Props) {
  const [confirming, setConfirming] = useState(false);
  const [resync, setResync] = useState(false);
  const tooMany = matching > BULK_LIMIT;
  const allSelected = selected >= matching;
  const noun = selected === 1 ? "report" : "reports";

  return (
    <div className="selbar" role="region" aria-label="Selection">
      <span>{selected.toLocaleString("en-US")} selected</span>
      {!allSelected && (
        <>
          <button
            type="button"
            className="btn sm"
            disabled={tooMany || selectingAll}
            onClick={onSelectAll}
          >
            Select all {matching.toLocaleString("en-US")} matching
          </button>
          {tooMany && <span className="small">Narrow the filter to 1,000 reports or fewer</span>}
        </>
      )}
      <span className="spacer"></span>
      {confirming ? (
        <>
          <span>
            Regenerate {selected.toLocaleString("en-US")} {noun}?
          </span>
          <label className="check">
            <input
              type="checkbox"
              checked={resync}
              onChange={(event) => setResync(event.target.checked)}
            />
            Sync source data first
          </label>
          <button
            type="button"
            className="btn primary sm"
            disabled={busy}
            onClick={() => {
              setConfirming(false);
              onRegenerate(resync);
            }}
          >
            Confirm
          </button>
          <button type="button" className="btn sm" onClick={() => setConfirming(false)}>
            Cancel
          </button>
        </>
      ) : (
        <button
          type="button"
          className="btn sm"
          disabled={busy}
          onClick={() => {
            setResync(false);
            setConfirming(true);
          }}
        >
          <span className="i i-sync sm" aria-hidden="true"></span>Regenerate
        </button>
      )}
      {!confirming && (
        <button type="button" className="btn sm" disabled={busy} onClick={onAISummaries}>
          Regenerate AI summaries
        </button>
      )}
      <button type="button" className="iconbtn" aria-label="Clear selection" onClick={onClear}>
        <span className="i i-close" aria-hidden="true"></span>
      </button>
    </div>
  );
}
