import { useState } from "react";
import { RegenerateDialog } from "../report/RegenerateDialog";

export const BULK_LIMIT = 1000;

interface Props {
  selected: number;
  /** Reports matching the filters. */
  matching: number;
  selectingAll: boolean;
  busy: boolean;
  onSelectAll: () => void;
  onRegenerate: (resync: boolean) => void;
  onClear: () => void;
}

export function SelectionBar({
  selected,
  matching,
  selectingAll,
  busy,
  onSelectAll,
  onRegenerate,
  onClear,
}: Props) {
  const [confirming, setConfirming] = useState(false);
  const tooMany = matching > BULK_LIMIT;
  const allSelected = selected >= matching;
  const noun = selected === 1 ? "report" : "reports";

  return (
    <>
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
        <button
          type="button"
          className="btn sm"
          disabled={busy}
          onClick={() => setConfirming(true)}
        >
          <span className="i i-sync sm" aria-hidden="true"></span>Regenerate
        </button>
        <button type="button" className="iconbtn" aria-label="Clear selection" onClick={onClear}>
          <span className="i i-close" aria-hidden="true"></span>
        </button>
      </div>
      {confirming && (
        <RegenerateDialog
          title={`Regenerate ${selected.toLocaleString("en-US")} ${noun}?`}
          resyncHint="Eagle Cove and other non-default reports cannot be re-synced here and are skipped."
          busy={busy}
          onCancel={() => setConfirming(false)}
          onConfirm={(resync) => {
            setConfirming(false);
            onRegenerate(resync);
          }}
        />
      )}
    </>
  );
}
