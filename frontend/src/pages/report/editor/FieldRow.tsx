import { limitsText, originText, toInput, type Field } from "./fields";

/** One editable field: label, where its value comes from, the input, and its message. */
export function FieldRow({
  field,
  input,
  unsaved,
  error,
  disabled,
  onChange,
  onBlur,
}: {
  field: Field;
  /** The user's text, or undefined when the field is untouched. */
  input: string | undefined;
  unsaved: boolean;
  error: string | undefined;
  disabled: boolean;
  onChange: (input: string) => void;
  onBlur: () => void;
}) {
  const id = `field-${field.name}`;
  const value = input ?? toInput(field.value);
  const help = limitsText(field);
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
  if (field.kind === "boolean") {
    control = (
      <select {...common} onChange={(event) => onChange(event.target.value)}>
        {value === "" && <option value="">—</option>}
        <option value="true">Yes</option>
        <option value="false">No</option>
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

  return (
    <div className={field.kind === "text" ? "field-row full" : "field-row"}>
      <div>
        <label className="lbl" htmlFor={id}>
          {field.label}
          {unsaved && <span className="tag warn">Unsaved</span>}
        </label>
        <div className="source">{originText(field)}</div>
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
