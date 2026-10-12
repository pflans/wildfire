import { useState } from "react";
import { useNavigate } from "react-router";
import { api, unwrap, type Schemas } from "../../api/client";
import { errorMessage } from "../../lib/format";

type Source = "eagle_cove" | "objectids";
type Profile = NonNullable<Schemas["CreateBatch"]["profile"]>;

interface Props {
  onClose: () => void;
}

/** Parse "101, 102 103" into objectids, or return an error message. */
function parseObjectids(text: string): number[] | string {
  const parts = text.split(/[\s,]+/).filter(Boolean);
  if (parts.length === 0) return "Enter at least one objectid.";
  const bad = parts.filter((p) => !/^-?\d+$/.test(p));
  if (bad.length > 0) return `Not an objectid: ${bad.slice(0, 3).join(", ")}`;
  const ids = parts.map(Number);
  if (new Set(ids).size !== ids.length) return "Objectids must be unique.";
  return ids;
}

/** Create a batch from an Eagle Cove import or a list of objectids, then open it. */
export function CreateBatchDialog({ onClose }: Props) {
  const navigate = useNavigate();
  const [name, setName] = useState("");
  const [source, setSource] = useState<Source>("eagle_cove");
  const [objectids, setObjectids] = useState("");
  const [profile, setProfile] = useState<Profile>("default");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit() {
    if (!name.trim()) {
      setError("Enter a batch name.");
      return;
    }
    let body: Schemas["CreateBatch"];
    if (source === "eagle_cove") {
      body = { name: name.trim(), profile: "eagle_cove", source: "eagle_cove_ha" };
    } else {
      const ids = parseObjectids(objectids);
      if (typeof ids === "string") {
        setError(ids);
        return;
      }
      body = { name: name.trim(), profile, objectids: ids };
    }
    setBusy(true);
    setError(null);
    try {
      const batch = unwrap(await api.POST("/api/v1/batches", { body }));
      navigate(`/batches/${batch.id}`);
    } catch (e) {
      setError(errorMessage(e));
      setBusy(false);
    }
  }

  return (
    <div className="scrim" onClick={onClose}>
      <form
        className="modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby="create-batch-title"
        onClick={(event) => event.stopPropagation()}
        onKeyDown={(event) => event.key === "Escape" && onClose()}
        onSubmit={(event) => {
          event.preventDefault();
          void submit();
        }}
      >
        <h2 id="create-batch-title">New batch</h2>
        <div className="card-body">
          <div>
            <label className="lbl" htmlFor="batch-name">
              Name
            </label>
            <input
              id="batch-name"
              className="input"
              autoFocus
              maxLength={200}
              value={name}
              onChange={(event) => setName(event.target.value)}
            />
          </div>
          <div>
            <label className="check">
              <input
                type="radio"
                name="batch-source"
                checked={source === "eagle_cove"}
                onChange={() => setSource("eagle_cove")}
              />
              Import the Eagle Cove HA layer
            </label>
            <p className="field-help">
              Queues a sync job that adds every Eagle Cove property to the batch.
            </p>
          </div>
          <div>
            <label className="check">
              <input
                type="radio"
                name="batch-source"
                checked={source === "objectids"}
                onChange={() => setSource("objectids")}
              />
              Choose properties by objectid
            </label>
          </div>
          {source === "objectids" && (
            <>
              <div>
                <label className="lbl" htmlFor="batch-objectids">
                  Objectids
                </label>
                <textarea
                  id="batch-objectids"
                  className="input"
                  placeholder="101, 102, 103"
                  value={objectids}
                  onChange={(event) => setObjectids(event.target.value)}
                />
                <p className="field-help">
                  Properties must already be synced. Separate with commas or spaces.
                </p>
              </div>
              <div>
                <label className="lbl" htmlFor="batch-profile">
                  Profile
                </label>
                <select
                  id="batch-profile"
                  className="input"
                  value={profile}
                  onChange={(event) => setProfile(event.target.value as Profile)}
                >
                  <option value="default">Default</option>
                  <option value="eagle_cove">Eagle Cove</option>
                </select>
              </div>
            </>
          )}
          {error && (
            <p className="field-error" role="alert">
              <span className="i xs i-error" aria-hidden="true"></span>
              {error}
            </p>
          )}
        </div>
        <div className="modal-foot">
          <button type="button" className="btn text" onClick={onClose}>
            Cancel
          </button>
          <button type="submit" className="btn primary" disabled={busy}>
            Create batch
          </button>
        </div>
      </form>
    </div>
  );
}
