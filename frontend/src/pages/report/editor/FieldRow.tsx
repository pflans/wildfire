import { itemScale } from "../../../lib/format";
import { AIBadge } from "../AIBadge";
import { display, limitsText, originText, toInput, type Field } from "./fields";

/** One editable field: label, where its value comes from, the input, and its message. */
export function FieldRow({
  field,
  input,
  unsaved,
  error,
  editedBy,
  aiState,
  photoUrl,
  disabled,
  onChange,
  onBlur,
  onReset,
}: {
  field: Field;
  /** The user's text, or undefined when the field is untouched. */
  input: string | undefined;
  unsaved: boolean;
  error: string | undefined;
  /** "edited by P. Murray on Oct 10, 9:03 AM" for an overridden field. */
  editedBy: string | undefined;
  /** The provenance state of an AI-written field; its badge replaces the "Edited" tag. */
  aiState?: string;
  /** The thumbnail of a general note photo's field (origin "photo"). */
  photoUrl?: string;
  disabled: boolean;
  onChange: (input: string) => void;
  onBlur: () => void;
  onReset: () => void;
}) {
  const id = `field-${field.name}`;
  const value = input ?? toInput(field.value);
  // Item scores pick from their scale.
  const scale = field.group ? itemScale(field.max) : null;
  const help = scale ? null : limitsText(field);
  const describedBy = error ? `${id}-error` : help ? `${id}-help` : undefined;
  const common = {
    id,
    className: `input${error ? " invalid" : ""}`,
    value,
    disabled,
    "aria-invalid": error ? true : undefined,
    "aria-describedby": describedBy,
    onBlur,
  };

  let control;
  if (field.origin === "photo") {
    // Whether the vacant land report shows the photo: a checkbox under its thumbnail.
    control = (
      <>
        {photoUrl && <img className="field-photo" src={photoUrl} alt={field.label} />}
        <label className="check">
          <input
            type="checkbox"
            id={id}
            checked={value !== "false"}
            disabled={disabled}
            onChange={(event) => onChange(String(event.target.checked))}
            onBlur={onBlur}
          />
          Show in report
        </label>
      </>
    );
  } else if (field.kind === "boolean") {
    control = (
      <select {...common} onChange={(event) => onChange(event.target.value)}>
        {value === "" && <option value="">—</option>}
        <option value="true">Yes</option>
        <option value="false">No</option>
      </select>
    );
  } else if (scale) {
    const onScale = value === "" || scale.some((_, score) => String(score) === value);
    control = (
      <select {...common} onChange={(event) => onChange(event.target.value)}>
        {value === "" && <option value="">—</option>}
        {/* A source value off the scale stays visible until it is changed. */}
        {!onScale && <option value={value}>{value}</option>}
        {scale.map((word, score) => (
          <option key={score} value={String(score)}>
            {score} – {word}
          </option>
        ))}
      </select>
    );
  } else if (field.kind === "text") {
    control = <textarea {...common} rows={3} onChange={(event) => onChange(event.target.value)} />;
  } else {
    control = (
      <input
        {...common}
        type="text"
        inputMode={field.kind === "string" ? undefined : "decimal"}
        onChange={(event) => onChange(event.target.value)}
      />
    );
  }

  const rowClass = [
    "field-row",
    field.kind === "text" && "full",
    field.overridden && "overridden",
  ].filter(Boolean);

  return (
    <div className={rowClass.join(" ")}>
      <div>
        <label className="lbl" htmlFor={id}>
          {field.label}
          {field.overridden && !aiState && <span className="tag override">Edited</span>}
          {unsaved && <span className="tag warn">Unsaved</span>}
        </label>
        {/* Outside the label, so the tooltip is not part of the input's name. */}
        <AIBadge state={aiState} />
        {field.overridden ? (
          <>
            <div className="source">
              {field.origin === "annotation" ||
              (field.origin === "report" && field.source == null) ? (
                originText(field)
              ) : (
                <>
                  Source value <s>{display(field.source)}</s>
                </>
              )}
              {editedBy && <> · {editedBy}</>}
            </div>
            <button
              type="button"
              className="btn text sm reset"
              disabled={disabled}
              onClick={onReset}
              aria-label={`Reset ${field.label} to source`}
            >
              Reset to source
            </button>
          </>
        ) : (
          <div className="source">
            {field.value !== field.source ? (
              // A section score that follows its edited item scores.
              <>Follows the edited items · ArcGIS value {display(field.source)}</>
            ) : (
              originText(field)
            )}
          </div>
        )}
      </div>
      <div>
        {control}
        {error ? (
          <div className="field-error" id={`${id}-error`}>
            <span className="i i-error xs" aria-hidden="true"></span>
            {error}
          </div>
        ) : (
          help && (
            <div className="field-help" id={`${id}-help`}>
              {help}
            </div>
          )
        )}
      </div>
    </div>
  );
}
