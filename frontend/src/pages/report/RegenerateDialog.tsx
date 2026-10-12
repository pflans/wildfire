import { useState, type ReactNode } from "react";

interface Props {
  title: string;
  /** Extra lines under the title, e.g. which reports or how many edits are kept. */
  children?: ReactNode;
  /** Why re-sync is unavailable; the checkbox is disabled when set. */
  resyncUnavailable?: string;
  /** Shown under the re-sync checkbox, e.g. when the source was last synced. */
  resyncHint?: string;
  busy: boolean;
  onCancel: () => void;
  onConfirm: (resync: boolean) => void;
}

/** Regenerate confirmation with the re-sync option (wireframe 04). */
export function RegenerateDialog({
  title,
  children,
  resyncUnavailable,
  resyncHint,
  busy,
  onCancel,
  onConfirm,
}: Props) {
  const [resync, setResync] = useState(false);
  const hint = resyncUnavailable ?? resyncHint;

  return (
    <div className="scrim" onClick={onCancel}>
      <div
        className="modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby="regenerate-title"
        onClick={(event) => event.stopPropagation()}
        onKeyDown={(event) => event.key === "Escape" && onCancel()}
      >
        <h2 id="regenerate-title">{title}</h2>
        <div className="card-body">
          {children}
          <label className="check">
            <input
              type="checkbox"
              checked={resync && !resyncUnavailable}
              disabled={resyncUnavailable !== undefined}
              onChange={(event) => setResync(event.target.checked)}
            />
            <span>
              Sync source data from ArcGIS first
              {hint && (
                <>
                  <br />
                  <span className="small muted">{hint}</span>
                </>
              )}
            </span>
          </label>
          <p className="small muted">
            Uses paid map and imagery services, about 1 minute per report. You can leave this page
            while it runs.
          </p>
        </div>
        <div className="modal-foot">
          <button type="button" className="btn text" autoFocus onClick={onCancel}>
            Cancel
          </button>
          <button
            type="button"
            className="btn primary"
            disabled={busy}
            onClick={() => onConfirm(resync && !resyncUnavailable)}
          >
            Regenerate
          </button>
        </div>
      </div>
    </div>
  );
}
